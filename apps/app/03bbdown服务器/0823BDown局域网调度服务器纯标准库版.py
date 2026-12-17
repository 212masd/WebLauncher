"""
MultiDown 本地调度服务器 v2.0（多站点并行调度版 + 配置热重载 + 双通道并发控制）
日期：2026-12-16
用途：接收浏览器油猴脚本通过 HTTP 推送的视频链接，按"站点"路由到对应的 BAT + urls.txt 执行下载。
v2.0 变更：
  1. 【并行调度】同一站点最多同时跑 1 个任务（避免抢同一 urls.txt），不同站点可并行下载
     - _state["is_downloading"] 单槽位 → _state["running"] 按站点字典
     - 全局 lock_file → 按站点 lock_file（siteA 并发时不再阻塞 siteB）
     - 调度器从"取队首"改为"扫描队列找所有可启动站点"
  2. 【配置热重载】新增 POST /api/reload 与控制台 reload 命令，改完 下载调度_站点配置.json 不用重启
  3. 【并发开关】可禁用指定站点（运行中任务不受影响，新任务只排队不启动）
     - 本地控制台：输入编号/名称控制（如 "off 2"、"on bilibili"、"all"）
     - HTTP API：POST /api/concurrency（油猴脚本可远程控制）
     - 开关持久化到 下载调度_并发开关.json，重启自动恢复
  4. 【任务终止】POST /api/task/stop + 控制台 stop 命令，可中止正在运行的 BAT
  5. 【投递逻辑统一】所有任务先入队列再调度，崩溃也不丢正在投递的任务
API 一览：
  GET  /api/status        状态（running 列表 / 队列 / 并发开关）
  GET  /api/sites         已配置站点
  GET  /api/queue         队列明细
  GET  /api/concurrency   查看并发开关
  POST /api/download      投递链接（Token）
  POST /api/concurrency   设置并发开关 {"sites": ["a","b"]} 或 {"sites": "all"}（Token）
  POST /api/reload        热重载站点配置（Token）
  POST /api/task/stop     终止某站点运行中任务 {"site": "a"}（Token）
  POST /api/queue/clear   清空队列（Token）
注意：/api/status 返回结构有变更（is_downloading/current_task → running/enabled_sites），
     油猴脚本如需兼容请同步更新。
"""

import http.server
import socketserver
import json
import os
import re
import sys
import threading
import time
import uuid
import urllib.parse
import subprocess

# ==================== 配置加载（支持热重载） ====================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "下载调度_站点配置.json")
ENABLED_PATH = os.path.join(BASE_DIR, "下载调度_并发开关.json")

def load_config():
    if not os.path.exists(CONFIG_PATH):
        raise SystemExit(f"[错误] 配置文件不存在: {CONFIG_PATH}\n"
                         f"       请创建该文件并参照 bilibili 示例填写站点配置。")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    if not cfg.get("sites"):
        raise SystemExit("[错误] 配置文件中 sites 为空，至少配置一个站点。")
    for name, site in cfg["sites"].items():
        for key in ("bat", "urls_txt", "download_dir"):
            if key not in site:
                raise SystemExit(f"[错误] 站点 {name} 缺少配置项: {key}")
        for key in ("bat", "urls_txt"):
            d = os.path.dirname(site[key])
            if d:
                os.makedirs(d, exist_ok=True)
        os.makedirs(site["download_dir"], exist_ok=True)
    qd = os.path.dirname(cfg["queue_file"])
    if qd:
        os.makedirs(qd, exist_ok=True)
    return cfg

CFG = load_config()

_state = {
    "lock": threading.Lock(),
    "running": {},   # site -> {"task_id": str, "count": int, "started_at": float, "process": Popen|None}
    "enabled": None, # set(站点名)：允许参与调度的站点；初始化见下
}

def load_enabled():
    """从 sidecar 文件恢复并发开关；文件缺失时默认全开。"""
    if os.path.exists(ENABLED_PATH):
        try:
            with open(ENABLED_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {s for s in data.get("enabled", []) if s in CFG["sites"]}
        except Exception as e:
            print(f"[警告] 读取并发开关文件失败，默认全开: {e}")
    return set(CFG["sites"].keys())

def save_enabled():
    try:
        with open(ENABLED_PATH, "w", encoding="utf-8") as f:
            json.dump({"enabled": sorted(_state["enabled"])}, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[警告] 保存并发开关失败: {e}")

_state["enabled"] = load_enabled()

def site_enabled(name):
    return name in _state["enabled"]

def reload_config():
    """热重载站点配置：整体替换 CFG；并发开关剔除已删除站点、默认放开新增站点。"""
    global CFG
    new_cfg = load_config()
    with _state["lock"]:
        old_sites = set(CFG["sites"].keys())
        CFG = new_cfg
        new_sites = set(CFG["sites"].keys())
        _state["enabled"] = (_state["enabled"] & new_sites) | (new_sites - old_sites)
    save_enabled()
    print(f"[重载] 配置热重载完成，当前站点: {', '.join(CFG['sites'].keys())}")
    return new_cfg

# ==================== 工具函数 ====================

def load_queue():
    if os.path.exists(CFG["queue_file"]):
        try:
            with open(CFG["queue_file"], "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[警告] 加载队列文件失败: {e}")
            return []
    return []

def save_queue(queue):
    try:
        tmp = CFG["queue_file"] + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(queue, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CFG["queue_file"])
    except Exception as e:
        print(f"[错误] 保存队列失败: {e}")

def match_site(url):
    """按配置顺序匹配站点。match 支持两种写法：
       "bilibili.com"  → 子串匹配（不区分大小写）
       "re:^https?://[^/]*youtube\\.com" → 正则匹配"""
    for name, site in CFG["sites"].items():
        for pat in site.get("match", []):
            if pat.startswith("re:"):
                if re.search(pat[3:], url):
                    return name
            elif pat.lower() in url.lower():
                return name
    return CFG.get("fallback_site")

def group_by_site(urls):
    groups, unknown = {}, []
    for u in urls:
        s = match_site(u)
        if s:
            groups.setdefault(s, []).append(u)
        else:
            unknown.append(u)
    return groups, unknown

def write_urls_txt(site_name, urls):
    site = CFG["sites"][site_name]
    tmp_path = site["urls_txt"] + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            for url in urls:
                f.write(url.strip() + "\n")
        os.replace(tmp_path, site["urls_txt"])
        print(f"[写入] [{site_name}] urls.txt 已更新，共 {len(urls)} 个链接")
        return True
    except Exception as e:
        print(f"[错误] 写入 urls.txt 失败: {e}")
        return False

def lock_path_for(site_name):
    """按站点区分锁文件，允许不同站点并行跑 BAT。"""
    return CFG["lock_file"] + "." + site_name

def create_lock(site_name):
    try:
        with open(lock_path_for(site_name), "w", encoding="utf-8") as f:
            f.write(f"site={site_name}\npid={os.getpid()}\nstarted={time.time()}\n")
        return True
    except Exception as e:
        print(f"[错误] 创建锁文件失败: {e}")
        return False

def remove_lock(site_name):
    try:
        p = lock_path_for(site_name)
        if os.path.exists(p):
            os.remove(p)
    except Exception as e:
        print(f"[警告] 删除锁文件失败: {e}")

def rename_downloaded_files(site_name):
    """按文件创建时间（=下载完成时刻）给视频加 [YYYY.MM.DD_HH.MM] 前缀，幂等。"""
    folder = CFG["sites"][site_name]["download_dir"]
    if not os.path.isdir(folder):
        print(f"[警告] [{site_name}] 下载目录不存在，跳过改名: {folder}")
        return
    renamed = 0
    for name in os.listdir(folder):
        if not name.lower().endswith((".mp4", ".flv", ".mkv", ".webm")):
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        try:
            ctime = os.path.getctime(path)
            tag = time.strftime("[%Y.%m.%d_%H.%M]", time.localtime(ctime))
            new_name = re.sub(r"^\[\d{4}\.\d{2}\.\d{2}_\d{2}\.\d{2}\]", "", name)
            new_path = os.path.join(folder, tag + new_name)
            if new_path != path:
                os.rename(path, new_path)
                print(f"[改名] [{site_name}] {name}\n    -> {tag + new_name}")
                renamed += 1
        except Exception as e:
            print(f"[警告] 改名失败 {name}: {e}")
    if renamed:
        print(f"[改名] [{site_name}] 共处理 {renamed} 个文件")

# ==================== 调度核心（并行版） ====================

def schedule():
    """扫描队列，启动所有满足条件的站点任务（该站点未在运行 且 未被禁用）。
    队列的读-改-写全程持锁，防止并发调度重复出队。"""
    to_start = []
    with _state["lock"]:
        queue = load_queue()
        running_sites = set(_state["running"].keys())
        candidates = []
        for it in queue:
            s = it.get("site")
            if s and s not in running_sites and s not in candidates and site_enabled(s):
                candidates.append(s)
        for s in candidates:
            group = [it["url"] for it in queue if it.get("site") == s]
            queue = [it for it in queue if it.get("site") != s]
            _state["running"][s] = {
                "task_id": uuid.uuid4().hex[:8],
                "count": len(group),
                "started_at": time.time(),
                "process": None,
            }
            to_start.append((s, list(dict.fromkeys(group))))
        if to_start:
            save_queue(queue)

    if not to_start:
        with _state["lock"]:
            idle = not _state["running"]
        if idle:
            print("[调度] 队列空闲，无任务")
        return

    for site_name, urls in to_start:
        if not write_urls_txt(site_name, urls):
            print(f"[错误] [{site_name}] 写入 urls.txt 失败，任务回退队列")
            with _state["lock"]:
                _state["running"].pop(site_name, None)
                save_queue(load_queue() + [
                    {"url": u, "site": site_name, "timestamp": time.time()} for u in urls])
            continue
        tid = _state["running"][site_name]["task_id"]
        print(f"\n[{time.strftime('%H:%M:%S')}] 启动任务 {tid} | 站点: {site_name} | 链接数: {len(urls)}")
        threading.Thread(target=run_task, args=(site_name, urls, tid), daemon=True).start()

def run_task(site_name, urls, task_id):
    """阻塞执行一个站点的一批任务（每站点独立线程，跨站点并行）。"""
    bat = CFG["sites"][site_name]["bat"]
    print(f"{'='*50}\n[任务 {task_id}] [{site_name}] BAT: {bat}\n{'='*50}")

    if not create_lock(site_name):
        with _state["lock"]:
            _state["running"].pop(site_name, None)
        schedule()
        return

    try:
        process = subprocess.Popen(
            [bat],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="ignore",
            cwd=os.path.dirname(bat),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        with _state["lock"]:
            if site_name in _state["running"]:
                _state["running"][site_name]["process"] = process
        for line in process.stdout:
            line = line.strip()
            if line:
                print(f"[BAT:{site_name}] {line}")
        returncode = process.wait()
        print(f"\n[{time.strftime('%H:%M:%S')}] 任务 {task_id} [{site_name}] 结束，退出码: {returncode}\n")
        rename_downloaded_files(site_name)
    except Exception as e:
        print(f"[异常] [{site_name}] 启动BAT失败: {e}")
    finally:
        remove_lock(site_name)
        with _state["lock"]:
            _state["running"].pop(site_name, None)
        time.sleep(1)
        schedule()  # 连续消费队列

def stop_task(site_name):
    """终止某站点正在运行的任务（发送 terminate，BAT 收尾后由 run_task 清理）。"""
    with _state["lock"]:
        info = _state["running"].get(site_name)
    if not info:
        return False, f"[{site_name}] 没有正在运行的任务"
    p = info.get("process")
    if p is not None:
        try:
            p.terminate()
        except Exception as e:
            return False, f"终止失败: {e}"
    return True, f"已向 [{site_name}] 任务 {info['task_id']} 发送终止信号"

# ==================== HTTP 处理器 ====================

class MultiDownHandler(http.server.BaseHTTPRequestHandler):

    def log_message(self, format, *args):
        print(f"[HTTP] {args[0]}")

    def _check_auth(self):
        token = CFG.get("token", "")
        if not token:
            return True
        return self.headers.get("Authorization", "") == f"Bearer {token}"

    def _send_json(self, status_code, data):
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _read_body(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8")
        try:
            return json.loads(body) if body else {}
        except json.JSONDecodeError:
            return None

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/status":
            with _state["lock"]:
                running = {s: {k: v for k, v in info.items() if k != "process"}
                           for s, info in _state["running"].items()}
                enabled = sorted(_state["enabled"])
            queue = load_queue()
            per_site = {}
            for it in queue:
                per_site[it.get("site", "?")] = per_site.get(it.get("site", "?"), 0) + 1
            self._send_json(200, {
                "code": 200,
                "running": running,
                "enabled_sites": enabled,
                "queue_length": len(queue),
                "queue_by_site": per_site,
                "server_time": time.strftime("%Y-%m-%d %H:%M:%S")
            })
            return

        if path == "/api/sites":
            self._send_json(200, {
                "code": 200,
                "sites": {name: {"match": s.get("match", []), "download_dir": s["download_dir"]}
                          for name, s in CFG["sites"].items()},
                "fallback_site": CFG.get("fallback_site")
            })
            return

        if path == "/api/queue":
            self._send_json(200, {"code": 200, "queue": load_queue()})
            return

        if path == "/api/concurrency":
            with _state["lock"]:
                enabled = sorted(_state["enabled"])
                running = list(_state["running"].keys())
            self._send_json(200, {"code": 200, "enabled_sites": enabled, "running": running})
            return

        self._send_json(404, {"code": 404, "msg": "Not Found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        data = self._read_body()
        if data is None:
            self._send_json(400, {"code": 400, "msg": "JSON解析失败"})
            return

        if path == "/api/download":
            if not self._check_auth():
                self._send_json(401, {"code": 401, "msg": "Token鉴权失败"})
                return

            urls = data.get("urls", [])
            if not isinstance(urls, list) or not urls:
                self._send_json(400, {"code": 400, "msg": "urls 必须是非空数组"})
                return
            valid_urls = [u.strip() for u in urls if isinstance(u, str) and u.strip().startswith("http")]
            valid_urls = list(dict.fromkeys(valid_urls))
            if not valid_urls:
                self._send_json(400, {"code": 400, "msg": "无有效HTTP链接"})
                return

            groups, unknown = group_by_site(valid_urls)
            if not groups:
                self._send_json(400, {
                    "code": 400,
                    "msg": "链接未匹配到任何已配置站点，请在配置文件中添加对应 match 规则",
                    "skipped": unknown
                })
                return

            # 统一路径：所有任务先入队（持锁防丢），再交给调度器并行启动
            with _state["lock"]:
                queue = load_queue()
                for site_name, site_urls in groups.items():
                    for u in site_urls:
                        queue.append({"url": u, "site": site_name,
                                      "id": data.get("id", "unknown"),
                                      "timestamp": data.get("timestamp", time.time())})
                save_queue(queue)

            schedule()

            with _state["lock"]:
                running_sites = set(_state["running"].keys())
            parts, started, queued = [], [], []
            for s, us in groups.items():
                if s in running_sites:
                    parts.append(f"🚀 已启动 [{s}]（{len(us)} 个链接）")
                    started.append(s)
                else:
                    parts.append(f"⏳ 已排队 [{s}]（{len(us)} 个链接）")
                    queued.append(s)
            if unknown:
                parts.append(f"跳过 {len(unknown)} 个未匹配链接")
            self._send_json(200, {
                "code": 200,
                "msg": "；".join(parts),
                "status": "ok",
                "started_sites": started,
                "queued_sites": queued,
                "skipped": unknown
            })
            return

        if path == "/api/concurrency":
            if not self._check_auth():
                self._send_json(401, {"code": 401, "msg": "Token鉴权失败"})
                return
            sites_val = data.get("sites")
            if sites_val == "all" or data.get("mode") == "all":
                with _state["lock"]:
                    _state["enabled"] = set(CFG["sites"].keys())
            elif isinstance(sites_val, list):
                names = {s for s in sites_val if s in CFG["sites"]}
                with _state["lock"]:
                    _state["enabled"] = names
            else:
                self._send_json(400, {"code": 400,
                                      "msg": "请求体应为 {\"sites\": [\"a\",\"b\"]} 或 {\"sites\": \"all\"}"})
                return
            save_enabled()
            with _state["lock"]:
                enabled = sorted(_state["enabled"])
                running = list(_state["running"].keys())
            self._send_json(200, {"code": 200, "msg": "并发开关已更新",
                                  "enabled_sites": enabled, "running": running})
            return

        if path == "/api/reload":
            if not self._check_auth():
                self._send_json(401, {"code": 401, "msg": "Token鉴权失败"})
                return
            try:
                new_cfg = reload_config()
            except SystemExit as e:
                self._send_json(500, {"code": 500, "msg": f"重载失败: {e}"})
                return
            schedule()  # 新站点/恢复的站点可能已有积压任务
            self._send_json(200, {"code": 200,
                                  "msg": f"配置已热重载，当前站点: {', '.join(new_cfg['sites'].keys())}",
                                  "sites": list(new_cfg["sites"].keys())})
            return

        if path == "/api/task/stop":
            if not self._check_auth():
                self._send_json(401, {"code": 401, "msg": "Token鉴权失败"})
                return
            site_name = data.get("site")
            if not site_name or site_name not in CFG["sites"]:
                self._send_json(400, {"code": 400, "msg": f"site 必须是已配置站点: {list(CFG['sites'].keys())}"})
                return
            ok, msg = stop_task(site_name)
            self._send_json(200 if ok else 404, {"code": 200 if ok else 404, "msg": msg})
            return

        if path == "/api/queue/clear":
            if not self._check_auth():
                self._send_json(401, {"code": 401, "msg": "Token鉴权失败"})
                return
            save_queue([])
            self._send_json(200, {"code": 200, "msg": "队列已清空（运行中任务不受影响）"})
            return

        self._send_json(404, {"code": 404, "msg": "Not Found"})

# ==================== 本地控制台 ====================

def print_site_table():
    print("\n站点列表（控制台用编号或名称控制并发开关）：")
    for i, name in enumerate(CFG["sites"].keys(), 1):
        run_flag = "运行中" if name in _state["running"] else "空闲"
        en_flag = "开" if site_enabled(name) else "关"
        print(f"  [{i}] {name:<20} 开关:{en_flag}  状态:{run_flag}")
    print()

def resolve_sites(args):
    """把控制台参数（编号或名称）解析为站点名集合。"""
    names = list(CFG["sites"].keys())
    out = set()
    for a in args:
        if a.isdigit():
            i = int(a)
            if 1 <= i <= len(names):
                out.add(names[i - 1])
            else:
                print(f"[控制台] 编号 {a} 超出范围（1-{len(names)}）")
        elif a in CFG["sites"]:
            out.add(a)
        else:
            print(f"[控制台] 未知站点: {a}（可用: {', '.join(names)}）")
    return out

def print_status():
    with _state["lock"]:
        running = {s: {k: v for k, v in info.items() if k != "process"}
                   for s, info in _state["running"].items()}
        enabled = sorted(_state["enabled"])
    queue = load_queue()
    per_site = {}
    for it in queue:
        per_site[it.get("site", "?")] = per_site.get(it.get("site", "?"), 0) + 1
    print(f"[状态] 运行中: {json.dumps(running, ensure_ascii=False)}")
    print(f"[状态] 并发开关: {enabled}")
    print(f"[状态] 队列 ({len(queue)}): {json.dumps(per_site, ensure_ascii=False)}")

CONSOLE_HELP = """命令：
  ls / list            显示站点编号表（开关 + 运行状态）
  on  <编号或名称…>    允许指定站点参与调度（可多个，如: on 1 3）
  off <编号或名称…>    禁用指定站点（运行中任务不受影响，新任务只排队）
  all                  允许全部站点
  status               查看运行中任务与队列
  reload               热重载站点配置文件（不用重启服务器）
  stop <编号或名称>    终止该站点正在运行的任务
  clear                清空等待队列（不影响运行中任务）
  help                 显示本帮助
  quit / exit          停止服务器"""

def console_loop(server):
    print("\n========== 本地控制台 ==========")
    print(CONSOLE_HELP)
    print("================================\n")
    while True:
        try:
            line = input("MultiDown> ").strip()
        except EOFError:
            print("\n[控制台] 输入流结束，控制台退出（HTTP API 仍可用）")
            break
        except KeyboardInterrupt:
            print()
            continue
        if not line:
            continue
        parts = line.split()
        cmd, args = parts[0].lower(), parts[1:]

        if cmd in ("quit", "exit"):
            print("[控制台] 正在停止服务器...")
            server.shutdown()
            break
        elif cmd in ("help", "h", "?"):
            print(CONSOLE_HELP)
        elif cmd in ("ls", "list"):
            print_site_table()
        elif cmd == "on":
            if not args:
                print("[控制台] 用法: on <编号或名称…>")
                continue
            with _state["lock"]:
                _state["enabled"] |= resolve_sites(args)
            save_enabled()
            print(f"[控制台] 当前允许: {sorted(_state['enabled'])}")
        elif cmd == "off":
            if not args:
                print("[控制台] 用法: off <编号或名称…>")
                continue
            with _state["lock"]:
                _state["enabled"] -= resolve_sites(args)
            save_enabled()
            print(f"[控制台] 当前允许: {sorted(_state['enabled'])}")
        elif cmd == "all":
            with _state["lock"]:
                _state["enabled"] = set(CFG["sites"].keys())
            save_enabled()
            print("[控制台] 已全部放开")
        elif cmd == "status":
            print_status()
        elif cmd == "reload":
            try:
                reload_config()
                print_site_table()
            except SystemExit as e:
                print(f"[控制台] 重载失败: {e}")
        elif cmd == "stop":
            if not args:
                print("[控制台] 用法: stop <编号或名称>")
                continue
            targets = resolve_sites(args[:1])
            for t in targets:
                ok, msg = stop_task(t)
                print(f"[控制台] {msg}")
        elif cmd == "clear":
            save_queue([])
            print("[控制台] 队列已清空")
        else:
            print(f"[控制台] 未知命令: {cmd}（输入 help 查看帮助）")

# ==================== 启动 ====================
class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True

if __name__ == "__main__":
    print("=" * 60)
    print("MultiDown 本地调度服务器 v2.0（多站点并行调度版）")
    print(f"配置文件: {CONFIG_PATH}")
    print(f"并发开关: {ENABLED_PATH}")
    print(f"监听地址: http://0.0.0.0:{CFG['listen_port']}")
    print(f"允许调度的站点: {', '.join(sorted(_state['enabled']))}")
    print("-" * 60)
    for name, s in CFG["sites"].items():
        print(f"  [{name}] bat={s['bat']}")
        print(f"          txt ={s['urls_txt']}")
        print(f"          dir ={s['download_dir']}")
    print("-" * 60)
    print("⚠️  提醒：各 BAT 中请勿保留 'pause' / 'start cmd'")
    print("=" * 60)
    print_site_table()

    server = ThreadedHTTPServer(("0.0.0.0", CFG["listen_port"]), MultiDownHandler)

    # 本地控制台（仅交互式终端启动；无控制台时 HTTP API 仍可控制）
    if sys.stdin is not None and sys.stdin.isatty():
        threading.Thread(target=console_loop, args=(server,), daemon=True).start()
    else:
        print("[提示] 非交互式终端，本地控制台未启动（HTTP API 仍可用）")

    residual = load_queue()
    if residual:
        print(f"[启动] 发现 {len(residual)} 个残留任务，3秒后自动消费...")
        threading.Timer(3.0, schedule).start()

    try:
        print(f"[运行] 服务器已启动，按 Ctrl+C 停止")
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[关闭] 服务器停止")
        server.shutdown()
