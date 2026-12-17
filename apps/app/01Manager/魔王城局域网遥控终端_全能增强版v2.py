# -*- coding: utf-8 -*-
"""
================================================================================
 魔王城 · 局域网遥控终端（全能增强版 v2.0）
 原名：本地文件控制器-Python服务端.py 的全面扩张版（旧文件原样保留，互不影响）
--------------------------------------------------------------------------------
 【这是什么】
   一个跑在你自己电脑上的「局域网全能遥控服务器」。手机 / 平板 / 同 WiFi 设备
   用浏览器打开 http://电脑IP:5000 ，就能得到一个手机适配的控制面板，远程：
     · 浏览 / 上传 / 下载 / 新建 / 重命名 / 删除 允许目录内的文件
     · 一键运行电脑上的 .bat 脚本（异步任务队列 + 实时日志 + 可终止，不再 60 秒掐断）
     · 把网页 / 油猴脚本里的链接批量提取、去重、落盘到收件箱，可联动自动跑 bat
     · 远程锁屏 / 睡眠 / 注销 / 重启 / 关机（带延迟与二次确认，可取消）
     · 查看电脑 CPU / 内存 / 磁盘 / IP / 运行时长
     · 兼容旧版 4 个接口（/save_txt /run_bat /list_bats /config），老油猴脚本零改动

 【怎么启动】
   推荐用同目录的「启动_魔王城遥控终端.bat」（已固定使用 D:\\exe\\python\\python.exe）。
   或命令行：
       D:\\exe\\python\\python.exe  魔王城局域网遥控终端_全能增强版v2.py
       D:\\exe\\python\\python.exe  魔王城局域网遥控终端_全能增强版v2.py 5011   # 换端口测试

 【安全说明（重要）】
   1. 默认 AUTH_TOKEN 为空 = 不强制鉴权（为了兼容旧油猴）。但服务绑定 0.0.0.0，
      同一局域网任何人都能访问。正式长期使用，强烈建议在下方 CONFIG 里填一串 Token，
      或在同目录「魔王城服务器配置.json」里设置 "auth_token"。
   2. 所有文件操作被限制在 ALLOWED_ROOTS 白名单目录内，防止 ../ 路径穿越。
   3. 关机 / 重启 / 删除 / 原始命令执行等危险能力都有独立开关，默认保守。
   4. 不要把本服务直接端口映射到公网；只在家庭 / 可信局域网内使用。

 【依赖】
   仅需 Flask（旧服务已在用：D:\\exe\\python 里是 Flask 3.1.3）。
   不需要 flask-cors（本文件自己处理跨域）。
   兼容 Python 3.9 ~ 3.13（刻意不用 3.10+ 专属语法）。
================================================================================
"""

import os
import sys
import json
import time
import socket
import shutil
import platform
import subprocess
import threading
import queue
import uuid
import re
import ipaddress
import datetime
from pathlib import Path
from functools import wraps

from flask import (
    Flask, request, jsonify, send_file, Response, abort
)

# ============================================================================
#  〇、路径与全局常量
# ============================================================================
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("SERVER_DATA_DIR", str(BASE_DIR)))
LOG_DIR = DATA_DIR / "logs"
TASK_LOG_DIR = LOG_DIR / "tasks"
INBOX_DIR = DATA_DIR / "inbox"
CONFIG_FILE = DATA_DIR / "魔王城服务器配置.json"

for _d in (DATA_DIR, LOG_DIR, TASK_LOG_DIR, INBOX_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

SERVER_START_TS = time.time()
APP_VERSION = "2.0.0"
APP_NAME = "魔王城·局域网遥控终端"

# ============================================================================
#  一、默认配置（可被同目录 魔王城服务器配置.json 覆盖；也可用 /api/config 热改）
# ============================================================================
DEFAULT_CONFIG = {
    # —— 网络 ——
    "host": "0.0.0.0",
    "port": 5000,                 # 命令行第 1 个参数可覆盖，例如 ...py 5011
    "auth_token": "",             # 留空=不强制；填一串字符后，写/执行接口都要带 Token
    "allowed_ips": [],            # 空=不限制 IP（局域网）；可填 ["192.168.1.*","10.0.0.0/24"]
    "cors_allow_origin": "*",    # 跨域来源；带 Token 时建议保持 * 也可，Token 本身即凭证

    # —— 目录白名单（所有文件 / bat 操作只能在这些根目录内，防路径穿越）——
    "allowed_roots": [
        r"C:\Users\马瑞\LocalController",
        r"D:\b战\BBDown_1.6.3_1080p\core\有趣python\02jyw",
        r"D:\b战\BBDown_1.6.3_1080p\core\download_ytdlp通用",
        r"D:\b战\BBDown_1.6.3_1080p\core\download Bili",
        r"D:\下载",
    ],
    "default_file_root": r"C:\Users\马瑞\LocalController\docs",   # 旧版 save_dir
    "default_bat_root": r"C:\Users\马瑞\LocalController\bats",    # 旧版 bat_dir

    # —— 任务队列 ——
    "max_concurrent_tasks": 1,    # 同时跑几个 bat（下载类建议 1，避免抢同一 urls.txt）
    "task_timeout_default": 1800, # 单个 bat 默认超时秒数（旧版只有 60，现在给足 30 分钟）
    "task_timeout_max": 7200,     # 允许通过参数申请的最大超时（2 小时）
    "task_keep_memory": 80,       # 内存里保留最近多少个任务（日志文件永久落盘）

    # —— 危险能力开关（默认保守，需要时再开）——
    "enable_power_control": True, # 锁屏/睡眠/注销/重启/关机
    "enable_file_delete": True,  # 删除文件/目录（仍需 Token + 白名单）
    "enable_raw_exec": False,      # 允许 /api/exec 直接执行任意 cmd 命令（默认关，只允许跑 bat）
    "power_delay_default": 30,     # 关机/重启默认延迟秒数（给你反悔时间，可用 /api/system/power cancel 取消）

    # —— 链接收件箱 ——
    "inbox_default_name": "链接收件箱.txt",
}

def _load_config():
    """合并 默认配置 + 配置文件（配置文件不存在则自动生成一份）。"""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # 深拷贝
    try:
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            if isinstance(user_cfg, dict):
                for k, v in user_cfg.items():
                    cfg[k] = v
        else:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_CONFIG, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("[配置警告] 读取/生成配置文件失败，使用内置默认配置：%s" % e)
    # 命令行参数覆盖端口
    if len(sys.argv) > 1:
        try:
            cfg["port"] = int(sys.argv[1])
        except ValueError:
            print("[配置警告] 命令行端口参数无效：%s（应为数字），沿用配置端口 %s" % (sys.argv[1], cfg["port"]))
    return cfg

CONFIG = _load_config()

def save_config():
    """把当前 CONFIG 持久化到配置文件（脱敏由调用方负责）。"""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(CONFIG, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print("[配置保存失败]", e)
        return False

# ============================================================================
#  二、通用工具：IP / 安全路径 / 编码 / 审计日志 / 系统信息
# ============================================================================
def get_lan_ip():
    """获取本机首选局域网 IPv4（不实际发包，UDP connect 技巧）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def get_all_lan_ips():
    """枚举本机所有 IPv4（含 WLAN/以太网/虚拟网卡），方便手机选对网段。"""
    ips = []
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip not in ips:
            ips.insert(0, ip)
    except Exception:
        pass
    return ips or ["127.0.0.1"]

def _norm_roots():
    roots = []
    for r in CONFIG.get("allowed_roots", []):
        try:
            p = Path(r).expanduser().resolve()
            roots.append(p)
        except Exception:
            pass
    # 默认根也强制纳入
    for r in (CONFIG.get("default_file_root"), CONFIG.get("default_bat_root")):
        try:
            p = Path(r).expanduser().resolve()
            if p not in roots:
                roots.append(p)
        except Exception:
            pass
    return roots

def resolve_safe_path(user_path, default_root=None, must_exist=False):
    """
    把用户传入的路径解析成绝对路径，并强制校验它位于某个白名单根目录内。
    - 相对路径：相对 default_root（缺省用 default_file_root）解析。
    - 绝对路径：直接 resolve。
    - 越界（含 ../ 穿越）抛 PermissionError。
    返回 Path 对象。
    """
    if user_path is None or str(user_path).strip() == "":
        if default_root:
            p = Path(default_root).expanduser()
        else:
            p = Path(CONFIG["default_file_root"])
    else:
        up = str(user_path).strip().strip('"').strip("'")
        p = Path(up).expanduser()
        if not p.is_absolute():
            base = Path(default_root) if default_root else Path(CONFIG["default_file_root"])
            p = base / p
    p = p.resolve()

    roots = _norm_roots()
    if not roots:
        raise PermissionError("服务器未配置任何允许目录（allowed_roots 为空）")
    if not any(_is_within(p, root) for root in roots):
        raise PermissionError("路径越界，被白名单拦截：%s" % p)

    if must_exist and not p.exists():
        raise FileNotFoundError("路径不存在：%s" % p)
    return p

def _is_within(child: Path, parent: Path) -> bool:
    """child 是否等于 parent 或位于 parent 之内（兼容 3.9，不用 is_relative_to）。"""
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False

def decode_bytes(b: bytes) -> str:
    """智能解码子进程输出：先 UTF-8，失败回退 GBK（中文 Windows cmd 默认代码页）；并把 CRLF/CR 归一为 LF。"""
    if b is None:
        return ""
    try:
        s = b.decode("utf-8")
    except UnicodeDecodeError:
        try:
            s = b.decode("gbk", errors="replace")
        except Exception:
            s = b.decode("utf-8", errors="replace")
    # 统一换行：cmd 输出常带 \r\n，逐块读取时 \r 可能落在块边界，归一为 \n 避免网页/接口挤成一行
    return s.replace("\r\n", "\n").replace("\r", "\n")

def audit_log(action, detail="", result=""):
    """审计日志：谁（IP/UA）在什么时候做了什么。"""
    try:
        ip = request.remote_addr if request else "-"
        ua = request.headers.get("User-Agent", "-") if request else "-"
        line = "[%s] IP=%s | %s | %s | result=%s | UA=%s\n" % (
            datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ip, action, str(detail)[:500], str(result)[:200], ua[:120]
        )
        with open(LOG_DIR / ("audit_%s.log" % datetime.date.today().isoformat()),
                  "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass

def get_system_status():
    """收集系统状态；psutil 可选，没有就用标准库 + Windows API 兜底。"""
    info = {
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "lan_ips": get_all_lan_ips(),
        "server_uptime_sec": int(time.time() - SERVER_START_TS),
        "cpu_count": os.cpu_count(),
        "disks": [],
        "cpu_percent": None,
        "mem_percent": None,
        "mem_total_gb": None,
        "mem_used_gb": None,
        "boot_time": None,
    }
    # 磁盘
    try:
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            drv = "%s:\\" % letter
            if os.path.exists(drv):
                u = shutil.disk_usage(drv)
                info["disks"].append({
                    "mount": drv,
                    "total_gb": round(u.total / 1024**3, 1),
                    "used_gb": round(u.used / 1024**3, 1),
                    "free_gb": round(u.free / 1024**3, 1),
                    "percent": round(u.used / u.total * 100, 1) if u.total else 0,
                })
    except Exception:
        pass
    # psutil 可选增强
    try:
        import psutil  # type: ignore
        info["cpu_percent"] = psutil.cpu_percent(interval=0.2)
        vm = psutil.virtual_memory()
        info["mem_percent"] = vm.percent
        info["mem_total_gb"] = round(vm.total / 1024**3, 1)
        info["mem_used_gb"] = round(vm.used / 1024**3, 1)
        info["boot_time"] = datetime.datetime.fromtimestamp(psutil.boot_time()).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        # 无 psutil 时用 Windows API 取开机时长
        try:
            import ctypes
            GetTickCount64 = ctypes.windll.kernel32.GetTickCount64
            ms = GetTickCount64()
            info["boot_time"] = "约 %.1f 小时前开机" % (ms / 1000 / 3600)
        except Exception:
            pass
    return info

# ============================================================================
#  三、鉴权 / IP 白名单 / 跨域
# ============================================================================
def _extract_token():
    """从 Authorization 头、X-Auth-Token 头或 ?token= 提取令牌。"""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    t = request.headers.get("X-Auth-Token", "")
    if t:
        return t.strip()
    return request.args.get("token", "") or (request.get_json(silent=True) or {}).get("token", "")

def _ip_allowed(ip):
    allowed = CONFIG.get("allowed_ips") or []
    if not allowed:
        return True
    if ip in ("127.0.0.1", "::1"):
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for rule in allowed:
        rule = rule.strip()
        if not rule:
            continue
        try:
            if "/" in rule:
                if addr in ipaddress.ip_network(rule, strict=False):
                    return True
            elif "*" in rule:
                # 通配符，如 192.168.1.*
                prefix = rule.split("*")[0]
                if ip.startswith(prefix):
                    return True
            elif rule == ip:
                return True
        except Exception:
            continue
    return False

def require_auth(fn):
    """鉴权装饰器：CONFIG.auth_token 为空时放行（兼容旧油猴）；否则校验 Token。"""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        ip = request.remote_addr or "?"
        if not _ip_allowed(ip):
            audit_log("BLOCK_IP", request.path, "IP 不在白名单")
            return jsonify({"success": False, "message": "你的 IP 不在允许列表里"}), 403
        token = CONFIG.get("auth_token", "")
        if token:
            provided = _extract_token()
            if not provided or not _safe_equal(provided, token):
                audit_log("AUTH_FAIL", request.path, "token 错误或缺失")
                return jsonify({"success": False, "message": "未授权：Token 错误或缺失（请在面板顶部填写）"}), 401
        return fn(*args, **kwargs)
    return wrapper

def _safe_equal(a, b):
    import hmac
    try:
        return hmac.compare_digest(str(a), str(b))
    except Exception:
        return str(a) == str(b)

def _cors_headers(resp):
    origin = request.headers.get("Origin", "")
    allow = CONFIG.get("cors_allow_origin", "*")
    if allow == "*":
        resp.headers["Access-Control-Allow-Origin"] = "*"
    elif origin and allow in (origin, "*"):
        resp.headers["Access-Control-Allow-Origin"] = origin
    else:
        resp.headers["Access-Control-Allow-Origin"] = allow or "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET,POST,PUT,DELETE,OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type,Authorization,X-Auth-Token"
    resp.headers["Access-Control-Allow-Credentials"] = "true"
    return resp

# ============================================================================
#  四、异步任务队列（跑 bat 不阻塞、可查日志、可终止、落盘）
# ============================================================================
TASKS = {}                 # task_id -> task dict
TASKS_LOCK = threading.Lock()
TASK_QUEUE = queue.Queue()
WORKER_STARTED = False

def _new_task(bat_name, bat_path, directory, args, timeout, source="api"):
    tid = uuid.uuid4().hex[:12]
    now = time.time()
    task = {
        "id": tid,
        "name": bat_name,
        "bat_path": str(bat_path),
        "directory": str(directory),
        "args": args or "",
        "timeout": int(timeout),
        "source": source,
        "status": "queued",          # queued / running / success / failed / timeout / killed
        "returncode": None,
        "created_at": now,
        "started_at": None,
        "finished_at": None,
        "log": "",
        "log_offset": 0,
        "pid": None,
        "error": "",
    }
    with TASKS_LOCK:
        TASKS[tid] = task
        # 控制内存数量
        if len(TASKS) > CONFIG.get("task_keep_memory", 80) * 2:
            old = sorted(TASKS.values(), key=lambda t: t["created_at"])[:-CONFIG.get("task_keep_memory", 80)]
            for t in old:
                TASKS.pop(t["id"], None)
    # 日志文件
    try:
        with open(TASK_LOG_DIR / ("%s_%s.log" % (tid, re.sub(r'[\\/:*?"<>|]', "_", bat_name))),
                  "w", encoding="utf-8") as f:
            f.write("任务 %s 提交于 %s\n脚本：%s\n目录：%s\n参数：%s\n" % (
                tid, datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                bat_path, directory, args or ""))
    except Exception:
        pass
    return tid

def _append_log(task, text):
    with TASKS_LOCK:
        task["log"] += text
        task["log_offset"] = len(task["log"].encode("utf-8", errors="ignore"))
    try:
        with open(TASK_LOG_DIR / ("%s_%s.log" % (task["id"], re.sub(r'[\\/:*?"<>|]', "_", task["name"]))),
                  "a", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass

def _run_task_worker():
    """后台 worker：从队列取任务，用独立进程组跑 cmd /c bat，逐行读输出。"""
    while True:
        tid = TASK_QUEUE.get()
        try:
            with TASKS_LOCK:
                task = TASKS.get(tid)
            if not task:
                continue
            task["status"] = "running"
            task["started_at"] = time.time()
            _append_log(task, "\n===== 开始执行 %s =====\n" % datetime.datetime.now().strftime("%H:%M:%S"))

            bat_path = task["bat_path"]
            args = task["args"]
            # 用 cmd /c 包裹。注意：必须传【字符串命令行】而不是 list——
            # 若传 ["cmd.exe","/c",'"路径"']，Python 的 list2cmdline 会把内部引号转义成 \"，
            # cmd.exe 反而把 \"路径\" 当成命令名，报“不是内部或外部命令”（rc=1）。
            # 字符串形式会原样作为 lpCommandLine 交给 CreateProcess，cmd 才能正确解析引号。
            cmd_line = 'cmd.exe /c "%s"' % str(bat_path)
            if args and str(args).strip():
                cmd_line += " " + str(args).strip()
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"

            creationflags = 0
            if os.name == "nt":
                creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

            proc = subprocess.Popen(
                cmd_line,
                cwd=task["directory"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                creationflags=creationflags,
                bufsize=0,
            )
            task["pid"] = proc.pid

            # 超时看门狗
            timed_out = {"v": False}
            def _watchdog():
                try:
                    proc.wait(timeout=task["timeout"])
                except subprocess.TimeoutExpired:
                    timed_out["v"] = True
                    try:
                        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                       capture_output=True)
                    except Exception:
                        pass
            wd = threading.Thread(target=_watchdog, daemon=True)
            wd.start()

            # 逐块读取输出（bytes 智能解码）
            while True:
                chunk = proc.stdout.read(4096)
                if not chunk:
                    break
                _append_log(task, decode_bytes(chunk))
            proc.wait()
            wd.join(timeout=2)

            task["returncode"] = proc.returncode
            task["finished_at"] = time.time()
            if timed_out["v"]:
                task["status"] = "timeout"
                task["error"] = "超过 %s 秒被强制终止" % task["timeout"]
                _append_log(task, "\n===== 超时终止（%ss）=====\n" % task["timeout"])
            elif task.get("killed"):
                task["status"] = "killed"
                _append_log(task, "\n===== 被手动终止 =====\n")
            elif proc.returncode == 0:
                task["status"] = "success"
                _append_log(task, "\n===== 执行成功（返回码 0）=====\n")
            else:
                task["status"] = "failed"
                task["error"] = "返回码 %s" % proc.returncode
                _append_log(task, "\n===== 执行结束，返回码 %s =====\n" % proc.returncode)
        except Exception as e:
            with TASKS_LOCK:
                if tid in TASKS:
                    TASKS[tid]["status"] = "failed"
                    TASKS[tid]["error"] = str(e)
                    TASKS[tid]["finished_at"] = time.time()
            _append_log({"id": tid, "name": "?"}, "\n[worker 异常] %s\n" % e)
        finally:
            TASK_QUEUE.task_done()

def start_workers():
    global WORKER_STARTED
    if WORKER_STARTED:
        return
    WORKER_STARTED = True
    n = max(1, int(CONFIG.get("max_concurrent_tasks", 1)))
    for i in range(n):
        t = threading.Thread(target=_run_task_worker, name="bat-worker-%d" % i, daemon=True)
        t.start()

def submit_bat(bat_name, directory=None, args="", timeout=None, source="api"):
    """校验并提交一个 bat 任务，返回 task_id。"""
    if not bat_name or not str(bat_name).strip():
        raise ValueError("缺少 bat_name")
    bat_name = str(bat_name).strip()
    # 只允许 .bat/.cmd，且不允许带路径分隔符（防止直接执行白名单外文件；要执行子目录请用 directory）
    if not re.search(r"\.(bat|cmd)$", bat_name, re.I):
        raise ValueError("只允许执行 .bat / .cmd 脚本")
    if "/" in bat_name or "\\" in bat_name or ".." in bat_name:
        raise ValueError("bat_name 只能是文件名，不能含路径；请用 directory 指定目录")

    target_dir = directory or CONFIG["default_bat_root"]
    dir_path = resolve_safe_path(target_dir, default_root=CONFIG["default_bat_root"], must_exist=True)
    bat_path = dir_path / bat_name
    if not bat_path.is_file():
        raise FileNotFoundError("在 %s 下找不到 %s" % (dir_path, bat_name))

    try:
        timeout = int(timeout or CONFIG["task_timeout_default"])
    except (TypeError, ValueError):
        timeout = CONFIG["task_timeout_default"]
    timeout = max(10, min(timeout, int(CONFIG.get("task_timeout_max", 7200))))

    tid = _new_task(bat_name, bat_path, dir_path, args, timeout, source)
    TASK_QUEUE.put(tid)
    return tid

# ============================================================================
#  五、Flask 应用与全局钩子
# ============================================================================
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # 上传上限 200MB

@app.after_request
def after_request(resp):
    return _cors_headers(resp)

@app.route("/", methods=["GET"])
def index():
    # 内容协商：浏览器（Accept 含 text/html）返回可视化面板；油猴/curl（*/* 或 json）返回旧版 JSON 状态
    accept = (request.headers.get("Accept", "") or "").lower()
    if "text/html" in accept and "application/json" not in accept:
        return Response(HTML_PAGE, mimetype="text/html; charset=utf-8")
    return jsonify({
        "service": APP_NAME,
        "status": "running",
        "save_dir": CONFIG["default_file_root"],
        "bat_dir": CONFIG["default_bat_root"],
        "version": APP_VERSION,
        "endpoints": {
            "save_txt": "POST /save_txt  保存文本文件（兼容旧版）",
            "run_bat": "POST /run_bat    执行BAT脚本（兼容旧版，默认60秒）",
            "list_bats": "GET /list_bats  列出可用BAT（兼容旧版 files 数组）",
            "config": "GET/POST /config 查看或修改配置（兼容旧版）",
            "api": "GET /api/endpoints 查看全部 %d 个增强接口" % len(ENDPOINT_DOC),
        },
    })

@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify({
        "success": True,
        "service": APP_NAME,
        "version": APP_VERSION,
        "status": "running",
        "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "lan_ips": get_all_lan_ips(),
        "port": CONFIG["port"],
        "auth_enabled": bool(CONFIG.get("auth_token")),
        "uptime_sec": int(time.time() - SERVER_START_TS),
    })

@app.route("/api/endpoints", methods=["GET"])
def api_endpoints():
    return jsonify({"success": True, "endpoints": ENDPOINT_DOC})

# ============================================================================
#  六、系统状态 / 电源控制
# ============================================================================
@app.route("/api/system/status", methods=["GET"])
@require_auth
def api_system_status():
    return jsonify({"success": True, "system": get_system_status()})

@app.route("/api/system/power", methods=["POST"])
@require_auth
def api_system_power():
    if not CONFIG.get("enable_power_control", True):
        return jsonify({"success": False, "message": "电源控制已被配置关闭（enable_power_control=false）"}), 403
    data = request.get_json(silent=True) or {}
    action = (data.get("action") or "").strip().lower()
    confirm = bool(data.get("confirm", False))
    delay = int(data.get("delay", CONFIG.get("power_delay_default", 30)))
    if action not in ("lock", "sleep", "logoff", "reboot", "shutdown", "cancel_shutdown"):
        return jsonify({"success": False, "message": "action 必须是 lock/sleep/logoff/reboot/shutdown/cancel_shutdown"}), 400
    if action in ("reboot", "shutdown") and not confirm:
        return jsonify({"success": False, "message": "关机/重启属于危险操作，请显式传 confirm=true（默认 %s 秒后执行，可取消）" % delay}), 400

    cmd = None
    if action == "lock":
        cmd = ["rundll32.exe", "user32.dll,LockWorkStation"]
    elif action == "sleep":
        cmd = ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]
    elif action == "logoff":
        cmd = ["shutdown", "/l"]
    elif action == "reboot":
        cmd = ["shutdown", "/r", "/t", str(max(0, delay)), "/c", "魔王城终端：电脑即将重启"]
    elif action == "shutdown":
        cmd = ["shutdown", "/s", "/t", str(max(0, delay)), "/c", "魔王城终端：电脑即将关机"]
    elif action == "cancel_shutdown":
        cmd = ["shutdown", "/a"]

    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        audit_log("POWER_" + action.upper(), "delay=%s confirm=%s" % (delay, confirm), "已下发")
        return jsonify({"success": True, "message": "指令已下发：%s" % action, "action": action, "delay": delay})
    except Exception as e:
        audit_log("POWER_" + action.upper(), "", str(e))
        return jsonify({"success": False, "message": str(e)}), 500

# ============================================================================
#  七、文件管理接口
# ============================================================================
@app.route("/api/file/list", methods=["GET"])
@require_auth
def api_file_list():
    try:
        d = request.args.get("dir", "")
        root = resolve_safe_path(d, default_root=CONFIG["default_file_root"], must_exist=True)
        items = []
        for p in sorted(root.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            try:
                st = p.stat()
                items.append({
                    "name": p.name,
                    "is_dir": p.is_dir(),
                    "size": st.st_size if p.is_file() else None,
                    "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                })
            except Exception:
                continue
        return jsonify({"success": True, "dir": str(root), "items": items})
    except PermissionError as e:
        return jsonify({"success": False, "message": str(e)}), 403
    except FileNotFoundError as e:
        return jsonify({"success": False, "message": str(e)}), 404
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/api/file/read", methods=["GET"])
@require_auth
def api_file_read():
    try:
        p = resolve_safe_path(request.args.get("path", ""), default_root=CONFIG["default_file_root"], must_exist=True)
        if p.is_dir():
            return jsonify({"success": False, "message": "这是目录，不是文件"}), 400
        if p.stat().st_size > 5 * 1024 * 1024:
            return jsonify({"success": False, "message": "文件超过 5MB，不支持在线读取，请用下载接口"}), 400
        raw = p.read_bytes()
        text = decode_bytes(raw)
        return jsonify({"success": True, "path": str(p), "content": text, "size": len(raw)})
    except PermissionError as e:
        return jsonify({"success": False, "message": str(e)}), 403
    except FileNotFoundError as e:
        return jsonify({"success": False, "message": str(e)}), 404
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

def save_text_core(filename, content, target_dir=None, append=False, backup=False):
    """保存文本的核心逻辑（不依赖 request，供新接口与旧版兼容接口共用）。返回 (http_status, dict)。"""
    try:
        filename = (filename or "").strip()
        if not filename:
            return 400, {"success": False, "message": "缺少 filename/path"}
        target_dir = target_dir or CONFIG["default_file_root"]
        # 始终以 directory 为基准拼接 filename（兼容旧版 os.path.join(target_dir, filename) 语义）；
        # 若 filename 本身是绝对路径，pathlib 会自动以它为准。
        base = Path(target_dir).expanduser()
        if not base.is_absolute():
            base = Path(CONFIG["default_file_root"]) / base
        base = base.resolve()
        base.mkdir(parents=True, exist_ok=True)
        p = (base / filename).resolve()
        # 白名单校验（防 ../ 穿越）
        p = resolve_safe_path(str(p), default_root=CONFIG["default_file_root"])

        if backup and p.exists():
            bak = p.with_name(p.name + ".bak_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
            shutil.copy2(p, bak)

        mode = "a" if append else "w"
        with open(p, mode, encoding="utf-8") as f:
            f.write(content or "")
        audit_log("FILE_SAVE", str(p), "%s 字符 append=%s" % (len(content or ""), append))
        return 200, {"success": True, "message": "已保存", "path": str(p), "size": p.stat().st_size}
    except PermissionError as e:
        return 403, {"success": False, "message": str(e)}
    except Exception as e:
        return 500, {"success": False, "message": str(e)}

@app.route("/api/file/save", methods=["POST"])
@require_auth
def api_file_save():
    data = request.get_json(silent=True) or {}
    status, body = save_text_core(
        filename=data.get("filename") or data.get("path") or "",
        content=data.get("content", ""),
        target_dir=data.get("directory") or data.get("dir"),
        append=bool(data.get("append", False)),
        backup=bool(data.get("backup", False)),
    )
    return jsonify(body), status

@app.route("/api/file/upload", methods=["POST"])
@require_auth
def api_file_upload():
    try:
        target_dir = request.form.get("dir") or request.form.get("directory") or CONFIG["default_file_root"]
        d = resolve_safe_path(target_dir, default_root=CONFIG["default_file_root"])
        d.mkdir(parents=True, exist_ok=True)
        files = request.files.getlist("files") or request.files.getlist("file")
        if not files:
            return jsonify({"success": False, "message": "没有收到文件（字段名用 files 或 file）"}), 400
        saved = []
        for f in files:
            name = os.path.basename(f.filename or "upload.bin")
            # 净化文件名，防路径穿越
            name = re.sub(r'[\\/:*?"<>|]', "_", name)
            p = d / name
            f.save(p)
            saved.append({"name": name, "path": str(p), "size": p.stat().st_size})
        audit_log("FILE_UPLOAD", str(d), "%d 个文件" % len(saved))
        return jsonify({"success": True, "message": "上传完成 %d 个文件" % len(saved), "files": saved})
    except PermissionError as e:
        return jsonify({"success": False, "message": str(e)}), 403
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/api/file/download", methods=["GET"])
@require_auth
def api_file_download():
    try:
        p = resolve_safe_path(request.args.get("path", ""), default_root=CONFIG["default_file_root"], must_exist=True)
        if p.is_dir():
            return jsonify({"success": False, "message": "不能下载目录"}), 400
        return send_file(str(p), as_attachment=True, download_name=p.name)
    except PermissionError as e:
        return jsonify({"success": False, "message": str(e)}), 403
    except FileNotFoundError as e:
        return jsonify({"success": False, "message": str(e)}), 404
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/api/file/mkdir", methods=["POST"])
@require_auth
def api_file_mkdir():
    try:
        data = request.get_json(silent=True) or {}
        p = resolve_safe_path(data.get("path") or data.get("dir") or "",
                             default_root=CONFIG["default_file_root"])
        p.mkdir(parents=True, exist_ok=True)
        audit_log("FILE_MKDIR", str(p), "")
        return jsonify({"success": True, "path": str(p)})
    except PermissionError as e:
        return jsonify({"success": False, "message": str(e)}), 403
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/api/file/rename", methods=["POST"])
@require_auth
def api_file_rename():
    try:
        data = request.get_json(silent=True) or {}
        src = resolve_safe_path(data.get("path") or data.get("src") or "",
                                default_root=CONFIG["default_file_root"], must_exist=True)
        dst = resolve_safe_path(data.get("new_path") or data.get("dst") or "",
                                 default_root=CONFIG["default_file_root"])
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        audit_log("FILE_RENAME", "%s -> %s" % (src, dst), "")
        return jsonify({"success": True, "from": str(src), "to": str(dst)})
    except PermissionError as e:
        return jsonify({"success": False, "message": str(e)}), 403
    except FileNotFoundError as e:
        return jsonify({"success": False, "message": str(e)}), 404
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/api/file/delete", methods=["POST"])
@require_auth
def api_file_delete():
    if not CONFIG.get("enable_file_delete", True):
        return jsonify({"success": False, "message": "删除功能已被配置关闭（enable_file_delete=false）"}), 403
    try:
        data = request.get_json(silent=True) or {}
        p = resolve_safe_path(data.get("path") or "", default_root=CONFIG["default_file_root"], must_exist=True)
        if p == Path(CONFIG["default_file_root"]).resolve() or p == Path(CONFIG["default_bat_root"]).resolve():
            return jsonify({"success": False, "message": "禁止删除默认根目录本身"}), 400
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()
        audit_log("FILE_DELETE", str(p), "")
        return jsonify({"success": True, "message": "已删除", "path": str(p)})
    except PermissionError as e:
        return jsonify({"success": False, "message": str(e)}), 403
    except FileNotFoundError as e:
        return jsonify({"success": False, "message": str(e)}), 404
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# ============================================================================
#  八、BAT 列表 / 异步运行 / 同步运行 / 任务查询 / 终止
# ============================================================================
@app.route("/api/bat/list", methods=["GET"])
@require_auth
def api_bat_list():
    try:
        d = request.args.get("dir", "")
        if d:
            roots = [resolve_safe_path(d, default_root=CONFIG["default_bat_root"], must_exist=True)]
        else:
            # 默认列出所有白名单根下的 bat（去重），并额外列出默认 bat 根
            roots = _norm_roots()
        result = []
        seen = set()
        for root in roots:
            if not root.exists() or not root.is_dir():
                continue
            try:
                for p in sorted(root.iterdir(), key=lambda x: x.name.lower()):
                    if p.is_file() and p.suffix.lower() in (".bat", ".cmd"):
                        key = str(p).lower()
                        if key in seen:
                            continue
                        seen.add(key)
                        result.append({
                            "name": p.name,
                            "dir": str(root),
                            "path": str(p),
                            "size": p.stat().st_size,
                            "mtime": datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                        })
            except Exception:
                continue
        return jsonify({"success": True, "count": len(result), "bats": result,
                        "default_bat_root": CONFIG["default_bat_root"]})
    except PermissionError as e:
        return jsonify({"success": False, "message": str(e)}), 403
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/api/bat/run", methods=["POST"])
@require_auth
def api_bat_run():
    try:
        data = request.get_json(silent=True) or {}
        tid = submit_bat(
            bat_name=data.get("bat_name") or data.get("bat") or "",
            directory=data.get("directory") or data.get("dir"),
            args=data.get("args") or "",
            timeout=data.get("timeout"),
            source=data.get("source", "api"),
        )
        audit_log("BAT_RUN", data.get("bat_name"), "task=%s" % tid)
        return jsonify({"success": True, "task_id": tid, "message": "任务已入队，用 /api/task/%s 查状态" % tid})
    except (ValueError, FileNotFoundError, PermissionError) as e:
        return jsonify({"success": False, "message": str(e)}), 400
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

def run_sync_core(bat_name, directory=None, args="", timeout=300, source="sync"):
    """同步执行核心：提交任务并阻塞等待结果。返回 (http_status, dict)，供新接口与旧版 /run_bat 共用。"""
    try:
        tid = submit_bat(
            bat_name=bat_name,
            directory=directory,
            args=args or "",
            timeout=timeout or 300,
            source=source,
        )
        wait_sec = int(timeout or 300) + 10
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            with TASKS_LOCK:
                t = TASKS.get(tid)
            if not t:
                break
            if t["status"] in ("success", "failed", "timeout", "killed"):
                return 200, {
                    "success": t["status"] == "success",
                    "task_id": tid,
                    "status": t["status"],
                    "returncode": t["returncode"],
                    "stdout": t["log"],
                    "stderr": t.get("error", ""),
                    "message": "BAT 执行完成（%s）" % t["status"],
                }
            time.sleep(0.5)
        return 202, {"success": False, "task_id": tid,
                     "message": "同步等待超时，任务仍在后台运行，可用任务接口继续查"}
    except (ValueError, FileNotFoundError, PermissionError) as e:
        return 400, {"success": False, "message": str(e)}
    except Exception as e:
        return 500, {"success": False, "message": str(e)}

@app.route("/api/bat/run_sync", methods=["POST"])
@require_auth
def api_bat_run_sync():
    """同步执行（兼容旧 /run_bat 语义）：提交后阻塞等待结果，默认 300 秒。"""
    data = request.get_json(silent=True) or {}
    status, body = run_sync_core(
        bat_name=data.get("bat_name") or data.get("bat") or "",
        directory=data.get("directory") or data.get("dir"),
        args=data.get("args") or "",
        timeout=data.get("timeout") or 300,
        source=data.get("source", "sync"),
    )
    return jsonify(body), status

@app.route("/api/tasks", methods=["GET"])
@require_auth
def api_tasks():
    with TASKS_LOCK:
        tasks = sorted(TASKS.values(), key=lambda t: t["created_at"], reverse=True)[:50]
        out = []
        for t in tasks:
            out.append({k: v for k, v in t.items() if k != "log"})
    return jsonify({"success": True, "count": len(out), "tasks": out,
                    "queue_size": TASK_QUEUE.qsize(),
                    "max_concurrent": CONFIG.get("max_concurrent_tasks")})

@app.route("/api/task/<tid>", methods=["GET"])
@require_auth
def api_task_detail(tid):
    with TASKS_LOCK:
        t = TASKS.get(tid)
        if not t:
            return jsonify({"success": False, "message": "任务不存在或已被清理（日志仍可能在 logs/tasks 下）"}), 404
        return jsonify({"success": True, "task": {k: v for k, v in t.items() if k != "log"},
                        "log_tail": t["log"][-8000:]})

@app.route("/api/task/<tid>/log", methods=["GET"])
@require_auth
def api_task_log(tid):
    offset = int(request.args.get("offset", 0) or 0)
    with TASKS_LOCK:
        t = TASKS.get(tid)
        if not t:
            return jsonify({"success": False, "message": "任务不存在"}), 404
        full = t["log"]
    chunk = full[offset:]
    return jsonify({"success": True, "task_id": tid, "offset": offset + len(chunk.encode("utf-8", errors="ignore")),
                    "new_log": chunk, "status": t["status"]})

@app.route("/api/task/<tid>/stop", methods=["POST"])
@require_auth
def api_task_stop(tid):
    with TASKS_LOCK:
        t = TASKS.get(tid)
        if not t:
            return jsonify({"success": False, "message": "任务不存在"}), 404
        if t["status"] not in ("running", "queued"):
            return jsonify({"success": False, "message": "任务已结束（%s）" % t["status"]}), 400
        t["killed"] = True
        pid = t.get("pid")
    if pid:
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        except Exception as e:
            return jsonify({"success": False, "message": "终止失败：%s" % e}), 500
    audit_log("TASK_STOP", tid, "pid=%s" % pid)
    return jsonify({"success": True, "message": "已发送终止信号（若 bat 内部用 start 拉起独立窗口，可能需手动结束）"})

@app.route("/api/exec", methods=["POST"])
@require_auth
def api_exec_raw():
    """原始 cmd 命令执行（默认关闭，需 enable_raw_exec=true 且带 Token）。"""
    if not CONFIG.get("enable_raw_exec", False):
        return jsonify({"success": False, "message": "原始命令执行已关闭（enable_raw_exec=false）。请改用 /api/bat/run 跑白名单 bat。"}), 403
    data = request.get_json(silent=True) or {}
    cmd = (data.get("cmd") or "").strip()
    if not cmd:
        return jsonify({"success": False, "message": "缺少 cmd"}), 400
    timeout = min(int(data.get("timeout") or 60), 600)
    try:
        proc = subprocess.run(["cmd.exe", "/c", cmd], capture_output=True,
                              timeout=timeout, cwd=CONFIG["default_file_root"])
        audit_log("RAW_EXEC", cmd[:200], "rc=%s" % proc.returncode)
        return jsonify({"success": proc.returncode == 0, "returncode": proc.returncode,
                        "stdout": decode_bytes(proc.stdout), "stderr": decode_bytes(proc.stderr)})
    except subprocess.TimeoutExpired:
        return jsonify({"success": False, "message": "命令超时（%ss）" % timeout}), 504
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# ============================================================================
#  九、链接收件箱（提取 / 去重 / 落盘 / 查看 / 清空 / 联动 bat）
# ============================================================================
URL_RE = re.compile(r'https?://[^\s"\'<>，。、；：）)】\]\}]+', re.I)

def extract_urls(text):
    if not text:
        return []
    found = URL_RE.findall(text)
    # 去掉末尾常见标点
    cleaned = []
    for u in found:
        u = u.rstrip('.,;:!?。，；：！？')
        if u not in cleaned:
            cleaned.append(u)
    return cleaned

def _inbox_path(target=None):
    name = target or CONFIG.get("inbox_default_name", "链接收件箱.txt")
    name = os.path.basename(name)  # 防穿越：只允许文件名
    if not name.lower().endswith(".txt"):
        name += ".txt"
    return INBOX_DIR / name

@app.route("/api/link/push", methods=["POST"])
@require_auth
def api_link_push():
    try:
        data = request.get_json(silent=True) or {}
        text = data.get("text") or ""
        urls = data.get("links") or data.get("urls") or []
        if isinstance(urls, str):
            urls = [urls]
        # 合并：显式 links + 从 text 提取
        all_urls = list(urls) + extract_urls(text)
        # 去重保序
        seen = set()
        uniq = []
        for u in all_urls:
            u = str(u).strip()
            if u and u not in seen:
                seen.add(u)
                uniq.append(u)
        if not uniq:
            return jsonify({"success": False, "message": "没有从内容里提取到任何 http(s) 链接"}), 400

        target = data.get("target") or data.get("inbox")
        inbox = _inbox_path(target)
        source = data.get("source", "油猴/手机")
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 读旧内容做去重（避免重复投递）
        existing = set()
        if inbox.exists():
            existing = set(extract_urls(inbox.read_text(encoding="utf-8", errors="ignore")))
        new_urls = [u for u in uniq if u not in existing]
        dup_count = len(uniq) - len(new_urls)

        with open(inbox, "a", encoding="utf-8") as f:
            f.write("\n# ===== 投递 %s | 来源=%s | 新增 %d 条 / 重复 %d 条 =====\n" % (ts, source, len(new_urls), dup_count))
            for u in new_urls:
                f.write(u + "\n")

        result = {"success": True, "inbox": str(inbox), "received": len(uniq),
                  "added": len(new_urls), "duplicated": dup_count, "urls": new_urls}

        # 可选：投递后自动触发某个 bat（异步任务）
        auto_bat = data.get("auto_run_bat") or data.get("bat")
        if auto_bat and new_urls:
            try:
                tid = submit_bat(
                    bat_name=auto_bat,
                    directory=data.get("bat_dir") or CONFIG["default_bat_root"],
                    args=data.get("bat_args") or "",
                    timeout=data.get("timeout"),
                    source="link-auto",
                )
                result["auto_task_id"] = tid
            except Exception as e:
                result["auto_run_error"] = str(e)

        audit_log("LINK_PUSH", str(inbox), "新增 %d 重复 %d" % (len(new_urls), dup_count))
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/api/link/inbox", methods=["GET"])
@require_auth
def api_link_inbox():
    try:
        inbox = _inbox_path(request.args.get("target"))
        if not inbox.exists():
            return jsonify({"success": True, "target": str(inbox), "content": "", "urls": []})
        content = inbox.read_text(encoding="utf-8", errors="ignore")
        return jsonify({"success": True, "target": str(inbox), "content": content,
                        "urls": extract_urls(content), "size": inbox.stat().st_size})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/api/link/clear", methods=["POST"])
@require_auth
def api_link_clear():
    try:
        data = request.get_json(silent=True) or {}
        inbox = _inbox_path(data.get("target"))
        if not inbox.exists():
            return jsonify({"success": True, "message": "收件箱本来就是空的"})
        # 先备份到 logs/inbox_archive
        arc_dir = LOG_DIR / "inbox_archive"
        arc_dir.mkdir(parents=True, exist_ok=True)
        bak = arc_dir / (inbox.stem + "_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".txt")
        shutil.copy2(inbox, bak)
        inbox.write_text("", encoding="utf-8")
        audit_log("LINK_CLEAR", str(inbox), "备份到 %s" % bak)
        return jsonify({"success": True, "message": "已清空（备份在 %s）" % bak, "backup": str(bak)})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# ============================================================================
#  十、配置查看 / 修改（热更新 + 持久化）
# ============================================================================
@app.route("/api/config", methods=["GET"])
@require_auth
def api_config_get():
    safe = json.loads(json.dumps(CONFIG))
    if safe.get("auth_token"):
        safe["auth_token"] = "******（已设置，留空保存则不修改）"
    safe["config_file"] = str(CONFIG_FILE)
    return jsonify({"success": True, "config": safe})

@app.route("/api/config", methods=["POST"])
@require_auth
def api_config_set():
    try:
        data = request.get_json(silent=True) or {}
        allowed_keys = {
            "auth_token", "allowed_ips", "cors_allow_origin", "allowed_roots",
            "default_file_root", "default_bat_root", "max_concurrent_tasks",
            "task_timeout_default", "task_timeout_max", "enable_power_control",
            "enable_file_delete", "enable_raw_exec", "power_delay_default",
            "inbox_default_name",
        }
        changed = []
        for k, v in data.items():
            if k in allowed_keys:
                # token 传掩码或空字符串时不覆盖
                if k == "auth_token" and (v == "******（已设置，留空保存则不修改）" or v is None):
                    continue
                CONFIG[k] = v
                changed.append(k)
        # 校验目录
        for r in CONFIG.get("allowed_roots", []):
            try:
                Path(r).expanduser().resolve()
            except Exception:
                pass
        save_config()
        audit_log("CONFIG_SET", ",".join(changed), "")
        return jsonify({"success": True, "changed": changed, "message": "配置已热更新并写入 %s" % CONFIG_FILE})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

# ============================================================================
#  十一、兼容旧版 4 个接口（老油猴脚本零改动）
#  严格对齐旧「本地文件控制器-Python服务端.py」的请求字段、响应字段、状态码与文案：
#    /save_txt  -> {success, message:"文件已保存 (N 字符)", path, size(字符数)}
#    /run_bat   -> 同步、默认 60s、找不到文件 404、成功恒 success=true 带 stdout/stderr/returncode
#    /list_bats -> {success, directory, files:[纯文件名...]}（只列顶层 .bat）
#    /config    -> GET 三字段；POST 更新并返回完整 CONFIG（token 脱敏）
# ============================================================================
def _legacy_resolve_dir(raw, default_root):
    """旧版语义：directory 不存在就回退默认根；新版额外做白名单校验，越权也静默回退（不报错、不泄露）。"""
    fallback = Path(default_root).expanduser().resolve()
    try:
        p = Path(raw or default_root).expanduser()
        if not p.is_absolute():
            p = Path(default_root) / p
        p = p.resolve()
        if not p.is_dir():
            return fallback
        resolve_safe_path(str(p), default_root=default_root, must_exist=True)
        return p
    except Exception:
        return fallback

@app.route("/save_txt", methods=["POST"])
def legacy_save_txt():
    """旧版：filename/content/directory → 保存文本（force 解析，兼容不带 JSON 头的旧油猴）。"""
    data = request.get_json(force=True, silent=True) or {}
    filename = data.get("filename") or data.get("path") or "untitled.txt"
    content = data.get("content", "")
    target_dir = _legacy_resolve_dir(data.get("directory") or data.get("dir"),
                                     CONFIG["default_file_root"])
    status, body = save_text_core(
        filename=filename,
        content=content,
        target_dir=str(target_dir),
        append=bool(data.get("append", False)),
        backup=bool(data.get("backup", False)),
    )
    # 对齐旧版：message 文案 + size 为字符数（旧版 len(content)，不是 UTF-8 字节数）
    if status == 200 and body.get("success"):
        body["message"] = "文件已保存 (%d 字符)" % len(content or "")
        body["size"] = len(content or "")
    return jsonify(body), status

@app.route("/run_bat", methods=["POST"])
def legacy_run_bat():
    """旧版：bat_name/directory → 同步执行，默认 60 秒超时，响应字段与旧版完全一致。"""
    data = request.get_json(force=True, silent=True) or {}
    bat_name = (data.get("bat_name") or data.get("bat") or "").strip()
    raw_dir = data.get("directory") or data.get("dir")

    # 旧版 os.path.join 允许 bat_name 带子目录；新版安全约束只允许纯文件名，这里拆成 directory + 文件名
    if bat_name and ("/" in bat_name or "\\" in bat_name):
        head, tail = os.path.split(bat_name.replace("/", os.sep).replace("\\", os.sep))
        if head:
            raw_dir = os.path.join(raw_dir or CONFIG["default_bat_root"], head)
        bat_name = tail

    target_dir = _legacy_resolve_dir(raw_dir, CONFIG["default_bat_root"])

    if not bat_name:
        return jsonify({"success": False, "message": "错误：未提供BAT文件名"}), 400

    # 旧版：找不到文件 → 404 + 固定文案（同时拦截路径穿越/越权，统一伪装成“找不到”）
    bat_path = target_dir / bat_name
    try:
        resolve_safe_path(str(bat_path), default_root=CONFIG["default_bat_root"], must_exist=True)
    except Exception:
        return jsonify({"success": False, "message": "错误：找不到文件 %s" % bat_name}), 404
    if not bat_path.is_file():
        return jsonify({"success": False, "message": "错误：找不到文件 %s" % bat_name}), 404

    try:
        timeout = int(data.get("timeout") or 60)  # 旧版固定 60s；显式传 timeout 可覆盖（增强）
    except (TypeError, ValueError):
        timeout = 60
    timeout = max(10, min(timeout, 7200))

    status, body = run_sync_core(
        bat_name=bat_name,
        directory=str(target_dir),
        args=data.get("args") or "",
        timeout=timeout,
        source="legacy",
    )

    # 超时：对齐旧版 500 + 固定文案
    if body.get("status") == "timeout" or status == 202:
        return jsonify({"success": False,
                        "message": "错误：BAT执行超时（超过%d秒）" % timeout}), 500
    if status != 200:
        return jsonify(body), status

    # 进程正常结束（哪怕返回码非 0）旧版也返回 success=true，这里严格复刻
    if body.get("returncode") is None and body.get("status") == "failed":
        return jsonify({"success": False, "message": body.get("message", "BAT 启动失败")}), 500
    return jsonify({
        "success": True,
        "message": "BAT执行完成",
        "returncode": body.get("returncode"),
        "stdout": body.get("stdout", ""),
        "stderr": body.get("stderr", ""),
    }), 200

@app.route("/list_bats", methods=["GET"])
def legacy_list_bats():
    """旧版：GET ?directory= → 只列该目录顶层 .bat 的纯文件名数组 files（不递归、不含 .cmd）。"""
    raw_dir = request.args.get("directory") or request.args.get("dir") or CONFIG["default_bat_root"]
    target_dir = _legacy_resolve_dir(raw_dir, CONFIG["default_bat_root"])
    try:
        files = sorted(p.name for p in target_dir.iterdir()
                       if p.is_file() and p.name.lower().endswith(".bat"))
        return jsonify({"success": True, "directory": str(target_dir), "files": files})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route("/config", methods=["GET", "POST"])
def legacy_config():
    if request.method == "GET":
        return jsonify({
            "success": True,
            "save_dir": CONFIG["default_file_root"],
            "bat_dir": CONFIG["default_bat_root"],
            "port": CONFIG["port"],
        })
    data = request.get_json(force=True, silent=True) or {}
    if data.get("save_dir"):
        CONFIG["default_file_root"] = data["save_dir"]
        try:
            Path(data["save_dir"]).mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
    if data.get("bat_dir"):
        CONFIG["default_bat_root"] = data["bat_dir"]
        try:
            Path(data["bat_dir"]).mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
    save_config()
    # 旧版 POST 返回完整 CONFIG；这里对 auth_token 脱敏，避免无鉴权兼容接口泄露密钥
    safe_cfg = dict(CONFIG)
    if safe_cfg.get("auth_token"):
        safe_cfg["auth_token"] = "******"
    return jsonify({"success": True, "config": safe_cfg})

# ============================================================================
#  十二、接口文档（供 /api/endpoints 与面板展示）
# ============================================================================
ENDPOINT_DOC = [
    {"group": "总览", "method": "GET", "path": "/api/health", "desc": "健康检查/版本/IP/鉴权状态（免鉴权）"},
    {"group": "总览", "method": "GET", "path": "/api/endpoints", "desc": "本接口清单（免鉴权）"},
    {"group": "系统", "method": "GET", "path": "/api/system/status", "desc": "CPU/内存/磁盘/IP/运行时长"},
    {"group": "系统", "method": "POST", "path": "/api/system/power", "desc": "电源控制：lock/sleep/logoff/reboot/shutdown/cancel_shutdown"},
    {"group": "文件", "method": "GET", "path": "/api/file/list?dir=", "desc": "列目录"},
    {"group": "文件", "method": "GET", "path": "/api/file/read?path=", "desc": "读取文本文件（≤5MB）"},
    {"group": "文件", "method": "POST", "path": "/api/file/save", "desc": "保存文本 {filename,content,directory,append,backup}"},
    {"group": "文件", "method": "POST", "path": "/api/file/upload", "desc": "上传文件（multipart，字段 files）"},
    {"group": "文件", "method": "GET", "path": "/api/file/download?path=", "desc": "下载文件"},
    {"group": "文件", "method": "POST", "path": "/api/file/mkdir", "desc": "新建目录 {path}"},
    {"group": "文件", "method": "POST", "path": "/api/file/rename", "desc": "重命名/移动 {path,new_path}"},
    {"group": "文件", "method": "POST", "path": "/api/file/delete", "desc": "删除 {path}（受开关控制）"},
    {"group": "脚本", "method": "GET", "path": "/api/bat/list?dir=", "desc": "列出白名单内所有 bat/cmd"},
    {"group": "脚本", "method": "POST", "path": "/api/bat/run", "desc": "异步运行 {bat_name,directory,args,timeout}，返回 task_id"},
    {"group": "脚本", "method": "POST", "path": "/api/bat/run_sync", "desc": "同步运行并等待结果（兼容旧 run_bat）"},
    {"group": "任务", "method": "GET", "path": "/api/tasks", "desc": "最近任务列表 + 队列长度"},
    {"group": "任务", "method": "GET", "path": "/api/task/<id>", "desc": "单个任务状态与日志尾部"},
    {"group": "任务", "method": "GET", "path": "/api/task/<id>/log?offset=", "desc": "增量拉取日志"},
    {"group": "任务", "method": "POST", "path": "/api/task/<id>/stop", "desc": "终止任务（杀进程树）"},
    {"group": "脚本", "method": "POST", "path": "/api/exec", "desc": "原始 cmd 执行（默认关闭，需 enable_raw_exec）"},
    {"group": "链接", "method": "POST", "path": "/api/link/push", "desc": "提取并保存链接 {text,links,target,source,auto_run_bat}"},
    {"group": "链接", "method": "GET", "path": "/api/link/inbox?target=", "desc": "查看收件箱与链接"},
    {"group": "链接", "method": "POST", "path": "/api/link/clear", "desc": "清空收件箱（自动备份）"},
    {"group": "配置", "method": "GET", "path": "/api/config", "desc": "查看配置（Token 脱敏）"},
    {"group": "配置", "method": "POST", "path": "/api/config", "desc": "热更新配置并持久化"},
    {"group": "兼容", "method": "POST", "path": "/save_txt", "desc": "旧版兼容：保存文本"},
    {"group": "兼容", "method": "POST", "path": "/run_bat", "desc": "旧版兼容：同步跑 bat"},
    {"group": "兼容", "method": "GET", "path": "/list_bats", "desc": "旧版兼容：列 bat"},
    {"group": "兼容", "method": "GET/POST", "path": "/config", "desc": "旧版兼容：查看/修改目录"},
]

# ============================================================================
#  十三、内置手机控制面板（单页，原生 JS，无外部依赖，局域网离线可用）
# ============================================================================
HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<title>魔王城 · 局域网遥控终端</title>
<style>
:root{
  --bg:#14101f; --card:#211a33; --card2:#2c2344; --line:#3a2f57;
  --pink:#ff5fa2; --purple:#9b6bff; --cyan:#46e0d6; --gold:#ffd166;
  --txt:#f3efff; --sub:#b6a9d6; --ok:#4ade80; --warn:#fbbf24; --err:#fb7185;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;font-family:-apple-system,"Microsoft YaHei",sans-serif;background:
 radial-gradient(1200px 600px at 80% -10%,#3b2a63 0,transparent 60%),var(--bg);color:var(--txt);padding-bottom:80px}
header{padding:18px 16px 10px;position:sticky;top:0;background:linear-gradient(180deg,rgba(20,16,31,.96),rgba(20,16,31,.82));backdrop-filter:blur(8px);z-index:10;border-bottom:1px solid var(--line)}
h1{font-size:19px;margin:0 0 4px;letter-spacing:1px}
h1 .crown{color:var(--gold)}
.sub{color:var(--sub);font-size:12px;line-height:1.6}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--ok);box-shadow:0 0 8px var(--ok);margin-right:5px}
.dot.off{background:var(--err);box-shadow:0 0 8px var(--err)}
.wrap{max-width:760px;margin:0 auto;padding:12px 14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px;margin:12px 0;box-shadow:0 8px 24px rgba(0,0,0,.25)}
.card h2{font-size:15px;margin:0 0 10px;display:flex;align-items:center;gap:8px}
.tag{font-size:10px;padding:2px 7px;border-radius:999px;background:var(--card2);color:var(--cyan);border:1px solid var(--line)}
label{display:block;font-size:12px;color:var(--sub);margin:8px 0 4px}
input,textarea,select{width:100%;background:var(--card2);border:1px solid var(--line);color:var(--txt);border-radius:10px;padding:10px 12px;font-size:14px;outline:none}
input:focus,textarea:focus,select:focus{border-color:var(--purple)}
textarea{min-height:90px;resize:vertical;font-family:ui-monospace,Consolas,monospace;font-size:12px}
.row{display:flex;gap:8px;flex-wrap:wrap}
.row>*{flex:1;min-width:0}
button{border:0;border-radius:11px;padding:11px 14px;font-size:14px;font-weight:700;color:#fff;background:linear-gradient(135deg,var(--purple),var(--pink));cursor:pointer;transition:transform .05s,filter .2s}
button:active{transform:scale(.97)}
button.ghost{background:var(--card2);border:1px solid var(--line);color:var(--txt);font-weight:600}
button.cyan{background:linear-gradient(135deg,#14b8a6,#46e0d6);color:#06231f}
button.gold{background:linear-gradient(135deg,#f59e0b,#ffd166);color:#3a2a00}
button.danger{background:linear-gradient(135deg,#e11d48,#fb7185)}
button.sm{padding:7px 10px;font-size:12px;border-radius:9px}
button:disabled{opacity:.5;cursor:not-allowed}
.tabs{display:flex;gap:6px;overflow-x:auto;padding:10px 12px;position:sticky;top:64px;background:var(--bg);z-index:9}
.tabs button{flex:0 0 auto;background:var(--card);border:1px solid var(--line);color:var(--sub);font-weight:600}
.tabs button.on{background:linear-gradient(135deg,var(--purple),var(--pink));color:#fff;border-color:transparent}
.pane{display:none}.pane.on{display:block}
.list{list-style:none;margin:8px 0 0;padding:0}
.list li{display:flex;align-items:center;gap:10px;padding:10px;border:1px solid var(--line);border-radius:12px;margin:8px 0;background:var(--card2)}
.list .meta{flex:1;min-width:0}
.list .name{font-size:13px;font-weight:700;word-break:break-all}
.list .desc{font-size:11px;color:var(--sub);margin-top:2px;word-break:break-all}
.badge{font-size:10px;padding:2px 8px;border-radius:999px;font-weight:700;white-space:nowrap}
.b-queued{background:#3b3358;color:#c4b5fd}.b-running{background:#1e3a5f;color:#7dd3fc}
.b-success{background:#14361f;color:var(--ok)}.b-failed{background:#4a1d29;color:var(--err)}
.b-timeout,.b-killed{background:#4a3a12;color:var(--warn)}
.logbox{background:#0d0a17;border:1px solid var(--line);border-radius:10px;padding:10px;font-family:ui-monospace,Consolas,monospace;font-size:11px;color:#c9f7ef;white-space:pre-wrap;word-break:break-all;max-height:280px;overflow:auto;margin-top:8px}
.kv{display:grid;grid-template-columns:auto 1fr;gap:6px 12px;font-size:12px}
.kv b{color:var(--sub);font-weight:600}.kv span{word-break:break-all}
.toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:#000c;border:1px solid var(--line);color:#fff;padding:10px 16px;border-radius:999px;font-size:13px;z-index:99;opacity:0;transition:opacity .25s;max-width:90vw;text-align:center}
.toast.show{opacity:1}
.muted{color:var(--sub);font-size:11px}
a{color:var(--cyan)}
.filepath{font-family:ui-monospace,monospace;font-size:11px;color:var(--gold);word-break:break-all}
.powergrid{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.powergrid button{padding:14px 8px}
.hr{height:1px;background:var(--line);margin:12px 0}
details{border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:8px 0;background:var(--card2)}
summary{cursor:pointer;font-size:13px;font-weight:700}
code{background:#0d0a17;padding:1px 6px;border-radius:6px;font-size:11px;color:var(--cyan)}
</style>
</head>
<body>
<header>
  <h1><span class="crown">♛</span> 魔王城 · 局域网遥控终端 <span class="tag">v2.0</span></h1>
  <div class="sub"><span id="statusDot" class="dot"></span><span id="statusText">连接中…</span>
    &nbsp;|&nbsp; <span id="lanIp">-</span> &nbsp;|&nbsp; 运行 <span id="upTime">-</span></div>
</header>

<div class="tabs" id="tabs">
  <button data-tab="home" class="on">🏠 总览</button>
  <button data-tab="bat">⚔️ 脚本</button>
  <button data-tab="file">📁 文件</button>
  <button data-tab="link">🔗 链接</button>
  <button data-tab="power">⚡ 电源</button>
  <button data-tab="api">📜 接口</button>
</div>

<div class="wrap">

  <!-- 令牌 -->
  <div class="card">
    <h2>🔑 通行令牌 <span class="tag" id="authTag">未启用</span></h2>
    <div class="row">
      <input id="token" type="password" placeholder="若服务器设置了 auth_token，在这里填写（保存在本机浏览器）">
      <button class="ghost" style="flex:0 0 auto" onclick="saveToken()">保存</button>
    </div>
    <div class="muted">令牌只存在你当前浏览器的 localStorage，请求时自动带上；服务器未启用令牌时可留空。</div>
  </div>

  <!-- 总览 -->
  <div class="pane on" id="pane-home">
    <div class="card">
      <h2>🖥️ 魔王城状态</h2>
      <div class="kv" id="sysKv"><b>加载中…</b></div>
      <div class="row" style="margin-top:10px">
        <button class="cyan" onclick="loadSys()">刷新状态</button>
        <button class="ghost" onclick="loadTasks()">刷新任务</button>
      </div>
    </div>
    <div class="card">
      <h2>📊 最近任务</h2>
      <ul class="list" id="taskList"><li class="muted">暂无任务</li></ul>
    </div>
  </div>

  <!-- 脚本 -->
  <div class="pane" id="pane-bat">
    <div class="card">
      <h2>⚔️ 召唤脚本（运行 .bat）</h2>
      <label>脚本目录（留空用默认 bat 根）</label>
      <input id="batDir" placeholder="例如 C:\Users\马瑞\LocalController\bats">
      <div class="row" style="margin-top:8px">
        <button class="ghost" onclick="loadBats()">🔄 扫描脚本</button>
        <button class="cyan" onclick="runSelected()">▶ 运行选中</button>
      </div>
      <label>启动参数 args（可选，原样传给 bat）</label>
      <input id="batArgs" placeholder="例如 123 或 --fast">
      <label>超时秒数（默认 1800，最大 7200）</label>
      <input id="batTimeout" type="number" value="1800">
      <ul class="list" id="batList"><li class="muted">点「扫描脚本」加载</li></ul>
    </div>
    <div class="card">
      <h2>📜 任务日志（自动刷新）</h2>
      <div id="taskDetail" class="muted">运行任务后，这里会显示实时日志。</div>
    </div>
  </div>

  <!-- 文件 -->
  <div class="pane" id="pane-file">
    <div class="card">
      <h2>📁 文件宝库</h2>
      <label>当前目录（白名单内）</label>
      <div class="row">
        <input id="fileDir" placeholder="留空用默认文件根">
        <button class="ghost" style="flex:0 0 auto" onclick="loadFiles()">进入</button>
      </div>
      <div class="row" style="margin-top:8px">
        <button class="ghost sm" onclick="goUp()">⬆ 上级</button>
        <button class="ghost sm" onclick="mkdirPrompt()">＋ 新建文件夹</button>
        <button class="ghost sm" onclick="uploadClick()">⬆ 上传</button>
        <input type="file" id="fileInput" multiple style="display:none" onchange="uploadFiles()">
      </div>
      <ul class="list" id="fileList"><li class="muted">输入目录后点「进入」</li></ul>
    </div>
    <div class="card">
      <h2>📝 快速保存文本</h2>
      <label>文件名（可含子目录，需在白名单内）</label>
      <input id="saveName" placeholder="例如 notes\今天的链接.txt">
      <label>内容</label>
      <textarea id="saveContent" placeholder="粘贴要落盘的文本…"></textarea>
      <div class="row" style="margin-top:8px">
        <button class="cyan" onclick="saveText(false)">💾 覆盖保存</button>
        <button class="ghost" onclick="saveText(true)">➕ 追加保存</button>
      </div>
    </div>
  </div>

  <!-- 链接 -->
  <div class="pane" id="pane-link">
    <div class="card">
      <h2>🔗 链接讨伐队（自动提取/去重/落盘）</h2>
      <label>粘贴任意文本（会自动抓出所有 http(s) 链接）</label>
      <textarea id="linkText" placeholder="把网页内容、油猴抓到的链接、聊天记录粘贴到这里…"></textarea>
      <label>收件箱文件名（留空用默认）</label>
      <input id="linkTarget" placeholder="链接收件箱.txt">
      <label>投递后自动运行的 bat（可选，留空不跑）</label>
      <input id="linkAutoBat" placeholder="例如 01_立即下载_主力清单.bat">
      <div class="row" style="margin-top:8px">
        <button class="cyan" onclick="pushLinks()">📥 提取并投递</button>
        <button class="ghost" onclick="loadInbox()">👀 查看收件箱</button>
        <button class="danger sm" onclick="clearInbox()">🗑 清空(先备份)</button>
      </div>
      <div id="linkResult" class="muted" style="margin-top:8px"></div>
    </div>
  </div>

  <!-- 电源 -->
  <div class="pane" id="pane-power">
    <div class="card">
      <h2>⚡ 魔王城电源操控</h2>
      <div class="powergrid">
        <button class="ghost" onclick="power('lock')">🔒 锁屏</button>
        <button class="ghost" onclick="power('sleep')">😴 睡眠</button>
        <button class="gold" onclick="power('logoff')">🚪 注销</button>
        <button class="gold" onclick="power('reboot')">🔄 重启</button>
        <button class="danger" onclick="power('shutdown')">⏻ 关机</button>
        <button class="cyan" onclick="power('cancel_shutdown')">↩ 取消关机</button>
      </div>
      <div class="muted" style="margin-top:10px">关机/重启默认延迟 30 秒，期间可用「取消关机」撤回；锁屏/睡眠立即生效。</div>
    </div>
  </div>

  <!-- 接口文档 -->
  <div class="pane" id="pane-api">
    <div class="card">
      <h2>📜 外放接口清单</h2>
      <div class="muted" style="margin-bottom:8px">所有 /api 接口（除 health/endpoints）都支持 <code>Authorization: Bearer 令牌</code> 或 <code>?token=</code>。</div>
      <div id="apiList"></div>
    </div>
  </div>

</div>

<div class="toast" id="toast"></div>

<script>
const $ = id => document.getElementById(id);
let selectedBat = null, currentTask = null, logTimer = null, taskTimer = null;

function token(){ return localStorage.getItem('mw_token') || ''; }
function saveToken(){ localStorage.setItem('mw_token', $('token').value.trim()); toast('令牌已保存到本机浏览器'); }
function authHeaders(extra){ const h = Object.assign({'Content-Type':'application/json'}, extra||{}); const t=token(); if(t) h['Authorization']='Bearer '+t; return h; }
function toast(msg){ const t=$('toast'); t.textContent=msg; t.classList.add('show'); clearTimeout(t._tm); t._tm=setTimeout(()=>t.classList.remove('show'),2600); }
function esc(s){ return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

async function api(path, opt){
  opt = opt || {};
  opt.headers = authHeaders(opt.headers);
  const r = await fetch(path, opt);
  let data = {};
  try{ data = await r.json(); }catch(e){ data = {success:false, message:'非 JSON 响应 HTTP '+r.status}; }
  if(r.status===401){ toast('🔒 令牌错误或未填写'); }
  return {ok:r.ok, status:r.status, data};
}

// ---- Tab 切换 ----
document.querySelectorAll('#tabs button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('#tabs button').forEach(x=>x.classList.remove('on'));
  document.querySelectorAll('.pane').forEach(x=>x.classList.remove('on'));
  b.classList.add('on'); $('pane-'+b.dataset.tab).classList.add('on');
  if(b.dataset.tab==='bat') loadBats();
  if(b.dataset.tab==='file') loadFiles();
  if(b.dataset.tab==='api') loadEndpoints();
  if(b.dataset.tab==='home'){ loadSys(); loadTasks(); }
});

// ---- 健康检查 ----
async function loadHealth(){
  const r = await api('/api/health');
  if(r.data.success){
    $('statusDot').className='dot'; $('statusText').textContent='服务运行中 v'+r.data.version;
    $('lanIp').textContent = (r.data.lan_ips||[]).join(' / ')+':'+r.data.port;
    $('upTime').textContent = fmtUp(r.data.uptime_sec);
    $('authTag').textContent = r.data.auth_enabled ? '已启用' : '未启用（兼容旧油猴）';
    $('authTag').style.color = r.data.auth_enabled ? 'var(--ok)' : 'var(--warn)';
  }else{
    $('statusDot').className='dot off'; $('statusText').textContent='连接失败';
  }
}
function fmtUp(s){ s=+s||0; const h=Math.floor(s/3600),m=Math.floor(s%3600/60); return h+'时'+m+'分'; }

// ---- 系统状态 ----
async function loadSys(){
  const r = await api('/api/system/status');
  if(!r.data.success){ $('sysKv').innerHTML='<span class="muted">'+esc(r.data.message||'加载失败')+'</span>'; return; }
  const s=r.data.system;
  let disks=(s.disks||[]).map(d=>d.mount+' '+d.used_gb+'/'+d.total_gb+'GB ('+d.percent+'%)').join('；');
  $('sysKv').innerHTML =
    '<b>主机</b><span>'+esc(s.hostname)+' · '+esc(s.platform)+'</span>'+
    '<b>Python</b><span>'+esc(s.python)+'</span>'+
    '<b>CPU 核数</b><span>'+esc(s.cpu_count)+(s.cpu_percent!=null?' · 占用 '+s.cpu_percent+'%':'')+'</span>'+
    '<b>内存</b><span>'+(s.mem_percent!=null? s.mem_used_gb+'/'+s.mem_total_gb+'GB ('+s.mem_percent+'%)':'未安装 psutil，暂不显示')+'</span>'+
    '<b>磁盘</b><span>'+esc(disks||'无')+'</span>'+
    '<b>开机</b><span>'+esc(s.boot_time||'-')+'</span>';
}

// ---- 任务 ----
async function loadTasks(){
  const r = await api('/api/tasks');
  const ul=$('taskList');
  if(!r.data.success){ ul.innerHTML='<li class="muted">'+esc(r.data.message)+'</li>'; return; }
  if(!r.data.tasks || !r.data.tasks.length){ ul.innerHTML='<li class="muted">暂无任务</li>'; return; }
  ul.innerHTML = r.data.tasks.map(t=>`
    <li>
      <div class="meta">
        <div class="name">${esc(t.name)} <span class="badge b-${t.status}">${t.status}</span></div>
        <div class="desc">${esc(t.id)} · ${t.returncode!=null?'返回码 '+t.returncode+' · ':''}${fmtTime(t.created_at)}</div>
      </div>
      <button class="sm ghost" onclick="showTask('${t.id}')">日志</button>
      ${(t.status==='running'||t.status==='queued')?`<button class="sm danger" onclick="stopTask('${t.id}')">终止</button>`:''}
    </li>`).join('');
}
function fmtTime(ts){ if(!ts)return''; const d=new Date(ts*1000); return d.toLocaleTimeString('zh-CN',{hour12:false}); }
async function showTask(id){
  currentTask=id;
  document.querySelector('[data-tab="bat"]').click();
  const r=await api('/api/task/'+id);
  if(r.data.success){ $('taskDetail').innerHTML='<div class="muted">'+esc(r.data.task.name)+' · '+esc(r.data.task.status)+'</div><div class="logbox" id="logBox">'+esc(r.data.log_tail||'')+'</div>'; }
  if(logTimer) clearInterval(logTimer);
  let off=0;
  logTimer=setInterval(async()=>{
    const rr=await api('/api/task/'+id+'/log?offset='+off);
    if(rr.data.success){ off=rr.data.offset; const box=$('logBox'); if(box){ box.textContent+=rr.data.new_log; box.scrollTop=box.scrollHeight; } if(['success','failed','timeout','killed'].includes(rr.data.status)){ clearInterval(logTimer); loadTasks(); } }
  },1200);
}
async function stopTask(id){ if(!confirm('确定终止该任务？会尝试杀掉整个进程树。'))return; const r=await api('/api/task/'+id+'/stop',{method:'POST'}); toast(r.data.message||'已操作'); loadTasks(); }

// ---- bat 列表/运行 ----
async function loadBats(){
  const dir=$('batDir').value.trim();
  const r=await api('/api/bat/list'+(dir?('?dir='+encodeURIComponent(dir)):''));
  const ul=$('batList');
  if(!r.data.success){ ul.innerHTML='<li class="muted">'+esc(r.data.message)+'</li>'; return; }
  if(!r.data.bats.length){ ul.innerHTML='<li class="muted">该目录没有 .bat/.cmd</li>'; return; }
  ul.innerHTML=r.data.bats.map(b=>`
    <li>
      <div class="meta">
        <div class="name">${esc(b.name)}</div>
        <div class="desc">${esc(b.dir)} · ${(b.size/1024).toFixed(1)}KB</div>
      </div>
      <button class="sm cyan" onclick="runBat('${esc(b.name)}','${esc(b.dir)}')">运行</button>
    </li>`).join('');
}
async function runBat(name, dir){
  const body={bat_name:name, directory:dir, args:$('batArgs').value.trim(), timeout:+$('batTimeout').value||1800, source:'手机面板'};
  const r=await api('/api/bat/run',{method:'POST',body:JSON.stringify(body)});
  if(r.data.success){ toast('⚔️ 任务已入队：'+r.data.task_id); showTask(r.data.task_id); loadTasks(); }
  else toast('❌ '+r.data.message);
}
function runSelected(){ /* 列表里每个按钮自带目录，这里仅提示 */ toast('请点脚本右侧的「运行」按钮'); }

// ---- 文件 ----
async function loadFiles(){
  const dir=$('fileDir').value.trim();
  const r=await api('/api/file/list'+(dir?('?dir='+encodeURIComponent(dir)):''));
  const ul=$('fileList');
  if(!r.data.success){ ul.innerHTML='<li class="muted">'+esc(r.data.message)+'</li>'; return; }
  $('fileDir').value=r.data.dir;
  ul.innerHTML=r.data.items.map(it=>`
    <li>
      <div class="meta">
        <div class="name">${it.is_dir?'📁':'📄'} ${esc(it.name)}</div>
        <div class="desc">${it.is_dir?'文件夹':(it.size/1024).toFixed(1)+' KB'} · ${esc(it.mtime)}</div>
      </div>
      ${it.is_dir?`<button class="sm ghost" onclick="enterDir('${esc(it.name)}')">进入</button>`:
        `<button class="sm ghost" onclick="readFile('${esc(it.name)}')">看</button>
         <a class="sm ghost" style="text-decoration:none;display:inline-block" href="/api/file/download?path=${encodeURIComponent(r.data.dir+'\\\\'+it.name)}&token=${encodeURIComponent(token())}">下</a>`}
    </li>`).join('') || '<li class="muted">空目录</li>';
}
function enterDir(name){ $('fileDir').value = $('fileDir').value.replace(/[\\/]+$/,'')+'\\'+name; loadFiles(); }
function goUp(){ const v=$('fileDir').value.replace(/[\\/]+$/,''); const i=Math.max(v.lastIndexOf('\\'),v.lastIndexOf('/')); if(i>2){ $('fileDir').value=v.slice(0,i); loadFiles(); } }
async function readFile(name){
  const p=$('fileDir').value.replace(/[\\/]+$/,'')+'\\'+name;
  const r=await api('/api/file/read?path='+encodeURIComponent(p));
  if(r.data.success){ alert(r.data.content.slice(0,4000)); } else toast(r.data.message);
}
function mkdirPrompt(){ const name=prompt('新建文件夹名：'); if(!name)return; api('/api/file/mkdir',{method:'POST',body:JSON.stringify({path:$('fileDir').value+'\\'+name})}).then(r=>{toast(r.data.message||'完成');loadFiles();}); }
function uploadClick(){ $('fileInput').click(); }
async function uploadFiles(){
  const fs=$('fileInput').files; if(!fs.length)return;
  const fd=new FormData(); for(const f of fs) fd.append('files',f); fd.append('dir',$('fileDir').value);
  const r=await fetch('/api/file/upload',{method:'POST',headers:{'Authorization':'Bearer '+token()},body:fd}).then(x=>x.json());
  toast(r.success?('上传成功 '+r.files.length+' 个'):('上传失败 '+r.message)); loadFiles();
}
async function saveText(append){
  const body={filename:$('saveName').value.trim(), content:$('saveContent').value, append:append};
  if(!body.filename){ toast('请填文件名'); return; }
  const r=await api('/api/file/save',{method:'POST',body:JSON.stringify(body)});
  toast(r.data.success?('已保存：'+r.data.path):('❌ '+r.data.message));
}

// ---- 链接 ----
async function pushLinks(){
  const body={text:$('linkText').value, target:$('linkTarget').value.trim(), source:'手机面板',
    auto_run_bat:$('linkAutoBat').value.trim()};
  const r=await api('/api/link/push',{method:'POST',body:JSON.stringify(body)});
  if(r.data.success){ $('linkResult').innerHTML=`✅ 收到 ${r.data.received} 条，新增 <b style="color:var(--ok)">${r.data.added}</b>，重复 ${r.data.duplicated} 条<br><span class="filepath">${esc(r.data.inbox)}</span>${r.data.auto_task_id?'<br>⚔️ 已自动触发任务 '+r.data.auto_task_id:''}`; toast('链接已投递'); }
  else toast('❌ '+r.data.message);
}
async function loadInbox(){
  const t=$('linkTarget').value.trim();
  const r=await api('/api/link/inbox'+(t?('?target='+encodeURIComponent(t)):''));
  if(r.data.success){ $('linkResult').innerHTML='<div class="logbox">'+esc(r.data.content||'(空)')+'</div>'; }
}
async function clearInbox(){ if(!confirm('清空收件箱？会先自动备份到 logs/inbox_archive。'))return; const r=await api('/api/link/clear',{method:'POST',body:JSON.stringify({target:$('linkTarget').value.trim()})}); toast(r.data.message||'完成'); }

// ---- 电源 ----
async function power(action){
  if((action==='shutdown'||action==='reboot') && !confirm('确定要'+(action==='shutdown'?'关机':'重启')+'吗？将延迟 30 秒，可取消。'))return;
  const body={action, confirm:true, delay:30};
  const r=await api('/api/system/power',{method:'POST',body:JSON.stringify(body)});
  toast(r.data.success?('⚡ '+r.data.message):('❌ '+r.data.message));
}

// ---- 接口文档 ----
async function loadEndpoints(){
  if($('apiList').dataset.loaded) return;
  const r=await api('/api/endpoints');
  if(!r.data.success) return;
  const groups={};
  r.data.endpoints.forEach(e=>{ (groups[e.group]=groups[e.group]||[]).push(e); });
  $('apiList').innerHTML=Object.keys(groups).map(g=>`<details open><summary>${g}（${groups[g].length}）</summary>`+
    groups[g].map(e=>`<div style="margin:8px 0"><span class="tag">${esc(e.method)}</span> <code>${esc(e.path)}</code><div class="muted" style="margin-top:3px">${esc(e.desc)}</div></div>`).join('')+
    `</details>`).join('');
  $('apiList').dataset.loaded='1';
}

// ---- 初始化 & 定时刷新 ----
$('token').value=token();
loadHealth(); loadSys(); loadTasks();
setInterval(loadHealth, 15000);
setInterval(loadTasks, 5000);
setInterval(()=>{ if($('pane-home').classList.contains('on')) loadSys(); }, 10000);
</script>
</body>
</html>
"""

# ============================================================================
#  十四、启动入口
# ============================================================================
def _port_in_use(host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        return s.connect_ex((host if host != "0.0.0.0" else "127.0.0.1", port)) == 0
    finally:
        s.close()

if __name__ == "__main__":
    start_workers()
    port = int(CONFIG["port"])
    host = CONFIG["host"]
    print("=" * 64)
    print("  %s v%s 已启动" % (APP_NAME, APP_VERSION))
    print("=" * 64)
    print("  本机访问 : http://127.0.0.1:%s" % port)
    for ip in get_all_lan_ips():
        print("  局域网   : http://%s:%s   （手机连同一 WiFi 后用这个）" % (ip, port))
    print("  数据目录 : %s" % DATA_DIR)
    print("  配置文件 : %s" % CONFIG_FILE)
    print("  鉴权     : %s" % ("已启用 Token" if CONFIG.get("auth_token") else "未启用（兼容旧油猴，建议在配置里设置 auth_token）"))
    print("  并发任务 : %s   超时默认 %ss" % (CONFIG.get("max_concurrent_tasks"), CONFIG.get("task_timeout_default")))
    print("=" * 64)
    if _port_in_use("127.0.0.1", port):
        print("[警告] 端口 %s 已被占用！很可能旧版服务还在跑。" % port)
        print("       若要替换旧服务：先在旧窗口按 Ctrl+C 或结束 PID，再启动本服务；")
        print("       若只是想先测试：用  D:\\exe\\python\\python.exe  本文件.py 5011  换端口。")
    try:
        app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
    except OSError as e:
        print("[启动失败] %s" % e)
        print("       端口可能被占用，可换端口：python 本文件.py 5011")
        sys.exit(1)
