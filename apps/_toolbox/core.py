from __future__ import annotations

"""WebLauncher · 工具箱公共内核

给 apps/toolbox-* 系列原生插件复用的安全基座，与本项目"单端口、无外放"原则配套：

- 登录态：所有写操作必须带登录 Cookie（网关本身只校验局域网，不校验登录）
- 路径闸：拒绝系统关键目录/盘符根/危险重定向，防止误操作把系统搞坏
- 预览-确认：任何破坏性操作都走 preview -> token -> apply，token 与计划内容绑定
- 审计：所有写操作落 JSONL，可回溯
- 回收站：删除默认进 data/toolbox/_trash，可原样撤销
- 作业：耗时扫描/搬移放后台线程，前端轮询进度，可取消

本文件只依赖标准库 + fastapi（fastapi 仅用于 HTTPException）。
"""
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

logger = logging.getLogger("weblauncher.toolbox")

# ------------------------------------------------------------------ 路径常量
BASE_DIR = Path(__file__).resolve().parents[2]          # D:\WebLauncher
APPS_DIR = BASE_DIR / "apps"
DATA_DIR = BASE_DIR / "data" / "toolbox"
TRASH_DIR = DATA_DIR / "_trash"
AUDIT_FILE = DATA_DIR / "audit.jsonl"
CONFIG_PATH = BASE_DIR / "config.json"

# 永远不允许被"写/删/迁"的目录前缀（统一小写比较）
_DANGEROUS_PREFIXES = (
    r"c:\windows",
    r"c:\program files",
    r"c:\program files (x86)",
    r"c:\programdata",
    r"c:\$recycle.bin",
    r"c:\system volume information",
    r"c:\perflogs",
    r"c:\recovery",
    r"c:\boot",
)

# 遍历时默认跳过的噪音目录
SKIP_DIRS = {
    "$recycle.bin", "system volume information", "node_modules", ".git",
    "__pycache__", ".venv", "venv", "windows", "winsxs", "appdata",
    ".idea", ".vscode", ".pytest_cache", ".next", "dist-info",
}

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv", ".ts", ".m4v",
              ".webm", ".rmvb", ".rm", ".mpg", ".mpeg", ".m2ts", ".3gp"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
AUDIO_EXTS = {".mp3", ".flac", ".wav", ".aac", ".m4a", ".ogg", ".opus", ".wma"}
DOC_EXTS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
            ".txt", ".md", ".csv", ".epub", ".mobi"}
ARCHIVE_EXTS = {".zip", ".7z", ".rar", ".tar", ".gz", ".xz", ".bz2", ".iso"}


def ensure_dirs() -> None:
    for d in (DATA_DIR, TRASH_DIR):
        d.mkdir(parents=True, exist_ok=True)


# ------------------------------------------------------------------ 小工具
def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def human_size(n) -> str:
    try:
        n = float(n)
    except Exception:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024.0 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%.1f TB" % n


def parse_exts(text) -> set:
    """'mp4,mkv .avi' -> {'.mp4','.mkv','.avi'}"""
    out = set()
    if isinstance(text, (list, tuple, set)):
        parts = list(text)
    else:
        parts = re.split(r"[,;\s]+", str(text or ""))
    for p in parts:
        p = str(p).strip().lower().lstrip("*").lstrip(".")
        if p:
            out.add("." + p)
    return out


def read_text_smart(path: Path, limit: int = 2_000_000):
    """读文本，回退 GBK/UTF-8。返回 (text, encoding)"""
    raw = path.read_bytes()[:limit]
    for enc in ("utf-8-sig", "utf-8", "gbk", "cp936", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "unknown"


# ------------------------------------------------------------------ 登录态
def is_logged_in(request) -> bool:
    try:
        from weblauncher import auth
        return bool(auth.get_session(request.cookies.get("wl_session")))
    except Exception as e:      # pragma: no cover - 宿主结构变化时降级为拒绝
        logger.warning("登录态校验异常：%s", e)
        return False


def require_session(request):
    """写操作统一入口：未登录一律 401（网关只做局域网校验，不做登录校验）"""
    from fastapi import HTTPException
    if not is_logged_in(request):
        raise HTTPException(status_code=401, detail="未登录或会话已过期，请先登录 WebLauncher 控制台")
    return True


# ------------------------------------------------------------------ 路径闸
def norm_path(p) -> Path:
    return Path(os.path.normpath(str(p))).expanduser()


def is_dangerous(p: Path) -> bool:
    """系统关键目录 / 盘符根 / 本程序目录：一律视为高危目标。"""
    try:
        s = str(p).rstrip("\\/").lower() or "\\"
    except Exception:
        return True
    if len(s) <= 3:                                  # "c:", "c:\", "d:"
        return True
    for pre in _DANGEROUS_PREFIXES:
        if s == pre or s.startswith(pre + "\\"):
            return True
    # 本程序自身目录（含 data/ 回收站）
    try:
        base = str(BASE_DIR).rstrip("\\/").lower()
        if s == base or s.startswith(base + "\\"):
            return True
    except Exception:
        pass
    return False


def check_target(p, must_exist: bool = True, allow_dangerous: bool = False):
    """校验一个"要被读/写/删"的路径，返回 (Path, 错误信息)。错误信息为空表示通过。"""
    if p is None or str(p).strip() == "":
        return None, "路径不能为空"
    try:
        path = norm_path(str(p).strip().strip('"').strip("'"))
    except Exception as e:
        return None, "路径非法：%s" % e
    if not path.is_absolute():
        return None, "请使用绝对路径（例如 D:\\视频）"
    if str(path).startswith("\\\\?\\"):
        return None, "不支持 \\\\?\\ 长路径前缀"
    if must_exist and not path.exists():
        return None, "路径不存在：%s" % path
    if not allow_dangerous and is_dangerous(path):
        return None, "安全拦截：该系统目录/盘符根不允许批量操作：%s" % path
    return path, ""


def is_inside(p, parent) -> bool:
    try:
        Path(os.path.normcase(str(p))).relative_to(Path(os.path.normcase(str(parent))))
        return True
    except Exception:
        return False


def open_in_explorer(path) -> tuple:
    """在本机资源管理器打开（只在本机有效）"""
    try:
        if os.name == "nt":
            os.startfile(str(path))          # noqa: S606
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True, "已在资源管理器中打开"
    except Exception as e:
        return False, "打开失败：%s" % e


# ------------------------------------------------------------------ 遍历
def walk_files(root: Path, exts=None, max_files: int = 200000,
               max_depth: int = 12, time_budget: float = 25.0,
               skip_dirs=None, on_progress=None, cancel=None):
    """带预算的稳健遍历：返回 (files, dirs, stats)。

    files/dirs 为 Path 列表；stats = {dirs, files, skipped, truncated, elapsed}
    """
    exts = parse_exts(exts) if exts else None
    skip = {s.lower() for s in (skip_dirs or set())} | SKIP_DIRS
    files, dirs = [], []
    stats = {"dirs": 0, "files": 0, "skipped": 0, "truncated": False, "elapsed": 0.0}
    t0 = time.time()
    root_depth = len(root.parts)
    stack = [root]
    while stack:
        cur = stack.pop()
        if cancel is not None and cancel():
            stats["truncated"] = True
            break
        if time.time() - t0 > time_budget or len(files) >= max_files:
            stats["truncated"] = True
            break
        try:
            entries = list(os.scandir(cur))
        except (PermissionError, OSError):
            stats["skipped"] += 1
            continue
        for e in entries:
            name = e.name
            low = name.lower()
            try:
                if e.is_dir(follow_symlinks=False):
                    if low in skip or low.endswith(".bak"):
                        stats["skipped"] += 1
                        continue
                    if len(Path(e.path).parts) - root_depth > max_depth:
                        stats["skipped"] += 1
                        continue
                    dirs.append(Path(e.path))
                    stats["dirs"] += 1
                    stack.append(Path(e.path))
                elif e.is_file(follow_symlinks=False):
                    if exts and Path(low).suffix not in exts:
                        continue
                    files.append(Path(e.path))
                    stats["files"] += 1
                    if on_progress and stats["files"] % 200 == 0:
                        on_progress(stats["files"], None)
            except OSError:
                stats["skipped"] += 1
    stats["elapsed"] = round(time.time() - t0, 2)
    return files, dirs, stats


# ------------------------------------------------------------------ JSON 存储
class Store:
    """插件自己的小型状态库：data/toolbox/<name>.json（原子写 + 线程锁）"""

    def __init__(self, name: str, default=None):
        ensure_dirs()
        self.path = DATA_DIR / ("%s.json" % name)
        self.default = default if default is not None else {}
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if not self.path.exists():
                return json.loads(json.dumps(self.default))
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except Exception as e:
                logger.warning("读取 %s 失败：%s", self.path, e)
                return json.loads(json.dumps(self.default))

    def save(self, data) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)


# ------------------------------------------------------------------ 审计
_audit_lock = threading.Lock()


def audit(plugin: str, action: str, **payload) -> None:
    """追加一条审计记录（data/toolbox/audit.jsonl），永不抛异常。"""
    try:
        ensure_dirs()
        rec = {"ts": now_str(), "plugin": plugin, "action": action}
        rec.update(payload)
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with _audit_lock:
            with AUDIT_FILE.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception as e:            # pragma: no cover
        logger.warning("审计写入失败：%s", e)


def audit_tail(limit: int = 50) -> list:
    if not AUDIT_FILE.exists():
        return []
    try:
        lines = AUDIT_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except Exception:
                continue
        return list(reversed(out))
    except Exception:
        return []


# ------------------------------------------------------------------ 计划令牌
def make_token(plugin: str, plan) -> str:
    """把计划内容压成令牌，apply 时校验，防止页面上的"旧计划"被误执行。"""
    raw = json.dumps({"p": plugin, "plan": plan}, ensure_ascii=False, sort_keys=True,
                     default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def verify_token(plugin: str, plan, token: str) -> bool:
    try:
        return bool(token) and make_token(plugin, plan) == str(token)
    except Exception:
        return False


# ------------------------------------------------------------------ 回收站
_trash_lock = threading.Lock()
_TRASH_INDEX = "index.json"


def _trash_index_path() -> Path:
    ensure_dirs()
    return TRASH_DIR / _TRASH_INDEX


def trash_load() -> dict:
    p = _trash_index_path()
    if not p.exists():
        return {"records": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "records" not in data:
            return {"records": []}
        return data
    except Exception:
        return {"records": []}


def trash_save(data) -> None:
    p = _trash_index_path()
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def trash_move(path: Path, plugin: str = "", note: str = ""):
    """把文件/目录移进回收站（同盘秒移，跨盘自动复制后删除）。返回记录 dict。"""
    ensure_dirs()
    src = norm_path(str(path))
    if not src.exists():
        raise FileNotFoundError("源不存在：%s" % src)
    if is_dangerous(src):
        raise PermissionError("安全拦截：%s 属于系统/程序关键目录" % src)
    rid = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    bucket = TRASH_DIR / rid
    bucket.mkdir(parents=True, exist_ok=True)
    dst = bucket / src.name
    n = 1
    while dst.exists():
        dst = bucket / ("%s (%d)%s" % (src.stem, n, src.suffix))
        n += 1
    size = 0
    try:
        if src.is_dir():
            for f, _d, _s in walk_files(src, max_files=2000000, time_budget=30):
                try:
                    size += f.stat().st_size
                except OSError:
                    pass
        else:
            size = src.stat().st_size
    except Exception:
        pass
    try:
        os.replace(str(src), str(dst))
    except OSError:
        import shutil
        if src.is_dir():
            shutil.move(str(src), str(dst))
        else:
            shutil.copy2(str(src), str(dst))
            src.unlink()
    rec = {"id": rid, "src": str(src), "trash": str(dst), "is_dir": dst.is_dir(),
           "size": size, "plugin": plugin, "note": note, "ts": now_str(), "restored": False}
    with _trash_lock:
        data = trash_load()
        data["records"].append(rec)
        trash_save(data)
    audit(plugin or "toolbox", "trash_move", record_id=rid, src=rec["src"],
          trash=rec["trash"], size=size, is_dir=rec["is_dir"], note=note)
    return rec


def trash_restore(rid: str):
    with _trash_lock:
        data = trash_load()
        rec = next((r for r in data["records"] if r["id"] == rid), None)
        if not rec:
            return False, "回收站里没有这条记录"
        if rec.get("restored"):
            return False, "该记录已恢复过"
        src, dst = Path(rec["src"]), Path(rec["trash"])
        if not dst.exists():
            return False, "回收站里的文件已不存在：%s" % dst
        if src.exists():
            return False, "原位置已有同名文件，已跳过：%s" % src
        src.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(str(dst), str(src))
        except OSError:
            import shutil
            shutil.move(str(dst), str(src))
        rec["restored"] = True
        rec["restored_at"] = now_str()
        trash_save(data)
    audit("toolbox", "trash_restore", id=rid, src=rec["src"])
    return True, "已恢复到 %s" % rec["src"]


def trash_purge(rid: str):
    """彻底删除一条回收站记录（不可撤销）"""
    import shutil
    with _trash_lock:
        data = trash_load()
        rec = next((r for r in data["records"] if r["id"] == rid), None)
        if not rec:
            return False, "没有这条记录"
        dst = Path(rec["trash"])
        try:
            if dst.is_dir():
                shutil.rmtree(dst, ignore_errors=True)
            elif dst.exists():
                dst.unlink()
        except Exception as e:
            return False, "删除失败：%s" % e
        data["records"] = [r for r in data["records"] if r["id"] != rid]
        trash_save(data)
    audit("toolbox", "trash_purge", id=rid, path=rec["trash"])
    return True, "已彻底删除"


def trash_list(limit: int = 200) -> list:
    data = trash_load()
    recs = [r for r in data["records"] if not r.get("restored")]
    return list(reversed(recs))[:limit]


# ------------------------------------------------------------------ 后台作业
class JobCancelled(Exception):
    pass


class Job:
    def __init__(self, kind: str, meta=None):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.meta = meta or {}
        self.state = "pending"           # pending/running/done/error/cancelled
        self.total = 0
        self.done = 0
        self.message = "排队中"
        self.result = None
        self.error = ""
        self.created = now_str()
        self.finished = ""
        self._cancel = threading.Event()

    # -- 子任务内可用的接口 --
    def progress(self, done=None, total=None, message=None):
        if done is not None:
            self.done = int(done)
        if total is not None:
            self.total = int(total)
        if message is not None:
            self.message = str(message)
        if self._cancel.is_set():
            raise JobCancelled()

    def check_cancel(self):
        if self._cancel.is_set():
            raise JobCancelled()

    def cancel(self):
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def snapshot(self) -> dict:
        pct = 0.0
        if self.total:
            pct = round(min(100.0, self.done * 100.0 / self.total), 1)
        return {"id": self.id, "kind": self.kind, "state": self.state,
                "total": self.total, "done": self.done, "percent": pct,
                "message": self.message, "error": self.error,
                "result": self.result, "created": self.created,
                "finished": self.finished, "meta": self.meta}


class JobRunner:
    """一个插件一个实例：后台线程跑长任务，前端轮询 /job/{id}。"""

    def __init__(self, plugin: str, keep: int = 40):
        self.plugin = plugin
        self.keep = keep
        self._jobs = {}
        self._order = []
        self._lock = threading.Lock()

    def submit(self, kind: str, fn, meta=None) -> dict:
        job = Job(kind, meta)
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            while len(self._order) > self.keep:
                old = self._order.pop(0)
                self._jobs.pop(old, None)
        threading.Thread(target=self._run, args=(job, fn), daemon=True,
                         name="tb-job-%s-%s" % (self.plugin, kind)).start()
        return job.snapshot()

    def _run(self, job: Job, fn):
        job.state = "running"
        job.message = "执行中"
        try:
            job.result = fn(job)
            job.state = "cancelled" if job.cancelled else "done"
            job.message = "已取消" if job.cancelled else "完成"
        except JobCancelled:
            job.state = "cancelled"
            job.message = "已取消"
        except Exception as e:
            job.state = "error"
            job.error = "%s: %s" % (type(e).__name__, e)
            job.message = "出错"
            logger.exception("[%s] 作业 %s 失败", self.plugin, job.kind)
        finally:
            job.finished = now_str()

    def get(self, job_id: str):
        with self._lock:
            job = self._jobs.get(job_id)
        return job.snapshot() if job else None

    def cancel(self, job_id: str):
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            return False
        job.cancel()
        return True

    def list(self, limit: int = 20) -> list:
        with self._lock:
            ids = list(reversed(self._order))[:limit]
            return [self._jobs[i].snapshot() for i in ids if i in self._jobs]


# ------------------------------------------------------------------ 系统命令
def run_cmd(args, timeout: float = 20.0, cwd=None) -> tuple:
    """只读系统命令：不经过 shell，避免注入；返回 (code, text)。"""
    flags = 0
    if os.name == "nt":
        flags = 0x08000000                    # CREATE_NO_WINDOW
    try:
        p = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout,
                           creationflags=flags, shell=False)
    except subprocess.TimeoutExpired:
        return 124, "命令超时（%.0fs）" % timeout
    except Exception as e:
        return 1, "命令执行失败：%s" % e
    out = (p.stdout or b"") + (p.stderr or b"")
    for enc in ("utf-8", "gbk", "cp936"):
        try:
            return p.returncode, out.decode(enc)
        except UnicodeDecodeError:
            continue
    return p.returncode, out.decode("utf-8", errors="replace")


def tcp_listeners() -> list:
    """列出本机 TCP 监听端口：返回 [{addr, port, pid, proc}]。

    优先 netstat（标准库即可），失败返回空列表。
    """
    code, text = run_cmd(["netstat", "-ano", "-p", "TCP"], timeout=15)
    if code != 0:
        return []
    rows = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() not in ("TCP", "TCPV6"):
            continue
        local, state, pid = parts[1], parts[3].upper(), parts[4]
        if state != "LISTENING":
            continue
        addr, _, port = local.rpartition(":")
        addr = addr.strip("[]")
        try:
            port_i = int(port)
        except ValueError:
            continue
        key = (addr, port_i, pid)
        rows[key] = {"addr": addr, "port": port_i, "pid": pid, "proc": ""}
    out = list(rows.values())
    # 补进程名
    pids = sorted({r["pid"] for r in out})
    if pids and os.name == "nt":
        code, txt = run_cmd(["tasklist", "/FO", "CSV", "/NH"], timeout=20)
        if code == 0:
            names = {}
            for line in txt.splitlines():
                line = line.strip()
                if not line.startswith('"'):
                    continue
                cols = [c.strip().strip('"') for c in line.split('","')]
                if len(cols) >= 2:
                    names[cols[1].strip('"')] = cols[0].strip('"')
            for r in out:
                r["proc"] = names.get(r["pid"], "?")
    return sorted(out, key=lambda r: r["port"])


def whoami() -> str:
    return os.environ.get("USERNAME") or os.environ.get("USER") or "user"
