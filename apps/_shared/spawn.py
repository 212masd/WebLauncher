"""spawn.py · 通用插件适配层：子进程托管 + HTTP 反向代理

一个「子进程挂载型插件」= 本文件 + plugin.py + static/index.html。
plugin.py 定义 APP_FILE / PORT，调用 make_manager() 与 proxy_response() 即可，
原应用代码无需任何修改（支持 Flask / 标准库 http.server 等）。

约定路径（由插件网关转发）：
- /apps/<name>/            → 插件落地页（static/index.html，控制按钮 + iframe）
- /apps/<name>/ctrl/...    → 启动 / 停止 / 状态
- /apps/<name>/app/...     → 反向代理到子进程 127.0.0.1:<PORT>
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

# Windows：新进程组，便于整体终止
_CREATIONFLAGS = 0x00000200 if os.name == "nt" else 0  # CREATE_NEW_PROCESS_GROUP

# 端口收编：所有被托管的老应用都经 run_guarded.py 启动，强制只绑 127.0.0.1
_RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_guarded.py")
_HOP_REQ = {"host", "connection", "content-length", "accept-encoding",
            "transfer-encoding", "upgrade"}
_HOP_RESP = {"connection", "keep-alive", "transfer-encoding", "content-length"}


def _port_open(port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


class AppManager:
    """托管一个本地服务子进程，并在端口就绪前等待。"""

    def __init__(self, app_file: str, port: int, args: tuple = (),
                 cwd: str | None = None, log_file: str | None = None,
                 startup_timeout: float = 20.0):
        self.app_file = os.path.abspath(app_file)
        self.port = int(port)
        self.args = tuple(args)
        self.cwd = cwd or os.path.dirname(self.app_file)
        self.log_file = log_file or os.path.join(self.cwd, "plugin_runtime.log")
        self.startup_timeout = startup_timeout
        self._proc: subprocess.Popen | None = None

    # -- 状态 --
    @property
    def pid(self) -> int | None:
        p = self._proc
        if p is not None and p.poll() is None:
            return p.pid
        return None

    def status(self) -> dict:
        running = self.pid is not None
        return {
            "running": running,
            "pid": self.pid,
            "port": self.port,
            "bind": "127.0.0.1",
            "loopback_only": True,
            "app_url": None if not running else f"app/",
            "reachable": _port_open(self.port) if running else False,
        }

    # -- 生命周期 --
    def start(self) -> dict:
        if self.pid is not None:
            return {**self.status(), "ok": True, "message": "已在运行"}
        if not os.path.isfile(_RUNNER):
            return {"running": False, "ok": False,
                    "message": f"缺少回环启动器：{_RUNNER}"}
        log = open(self.log_file, "ab")
        try:
            self._proc = subprocess.Popen(
                [sys.executable, _RUNNER, self.app_file, *self.args],
                cwd=self.cwd, stdout=log, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, creationflags=_CREATIONFLAGS,
            )
        finally:
            log.close()
        deadline = time.time() + self.startup_timeout
        while time.time() < deadline:
            if self._proc.poll() is not None:
                return {"running": False, "ok": False,
                        "message": f"进程退出（code={self._proc.returncode}），日志：{self.log_file}"}
            if _port_open(self.port):
                return {**self.status(), "ok": True, "message": "已启动"}
            time.sleep(0.4)
        return {**self.status(), "ok": False, "message": "启动超时，请查看日志"}

    def stop(self) -> dict:
        p = self._proc
        if p is None or p.poll() is not None:
            self._proc = None
            return {"running": False, "ok": True, "message": "未在运行"}
        p.terminate()
        try:
            p.wait(timeout=6)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=4)
        self._proc = None
        return {"running": False, "ok": True, "message": "已停止"}

    def ensure_running(self) -> dict:
        st = self.status()
        return st if st["running"] else self.start()


# -- 反向代理（同步实现，路由里用 run_in_threadpool 调用） --
_INJECT_TEMPLATE = (
    "<script>(function(){var P=\"__PREFIX__\";"
    "function fix(u){return (typeof u===\"string\"&&u.charAt(0)===\"/\"&&u.indexOf(P)!==0)?P+u:u}"
    "var of=window.fetch;window.fetch=function(u,o){return of.call(window,fix(u),o)};"
    "var ox=XMLHttpRequest.prototype.open;XMLHttpRequest.prototype.open=function(m,u){"
    "arguments[1]=fix(u);return ox.apply(this,arguments)};"
    "document.addEventListener('click',function(e){"
    "var a=e.target.closest&&e.target.closest('a[href]');if(!a)return;"
    "var h=a.getAttribute('href');if(h&&h.charAt(0)==='/'&&h.indexOf(P)!==0){"
    "e.preventDefault();location.href=P+h;}});"
    "document.addEventListener('submit',function(e){var f=e.target;if(!f||!f.getAttribute)return;"
    "var a=f.getAttribute('action');if(a&&a.charAt(0)==='/'&&a.indexOf(P)!==0){"
    "f.setAttribute('action',P+a);}});"
    "})();</script>"
)


def _patch_html(content: bytes, location_prefix: str) -> tuple[bytes, str]:
    """给代理返回的 HTML 注入 fetch/XHR 路径补丁 + <base>，
    让旧应用的根绝对路径请求自动落到 /apps/<name>/app/ 下。"""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = content.decode("gbk", errors="replace")
        except Exception:
            return content, "text/html; charset=utf-8"
    script = _INJECT_TEMPLATE.replace("__PREFIX__", location_prefix)
    base_tag = f'<base href="{location_prefix}/">'
    inject = script + base_tag
    low = text.lower()
    if "<head>" in low:
        idx = low.index("<head>") + len("<head>")
        text = text[:idx] + inject + text[idx:]
    else:
        text = inject + text
    return text.encode("utf-8"), "text/html; charset=utf-8"


def forward(base_url: str, method: str, path: str, query: str,
            body: bytes, headers, location_prefix: str = "") -> tuple[int, list, bytes]:
    """转发请求到 127.0.0.1 子进程，返回 (status, [(k, v)...], body)。
    location_prefix：重定向 Location 以 / 开头时拼上的挂载前缀（如 /apps/<name>/app），
    同时用于 HTML 注入补丁。"""
    url = f"{base_url}{path}"
    if query:
        url += "?" + query
    req = urllib.request.Request(url, data=None if method in ("GET", "HEAD") else body or None,
                                 method=method)
    for k, v in headers.items():
        if k.lower() not in _HOP_REQ and v:
            req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            status, raw_headers, content = resp.status, resp.headers.items(), resp.read()
    except urllib.error.HTTPError as e:
        status, raw_headers, content = e.code, e.headers.items(), e.read()
    except Exception as e:
        msg = f"502 上游服务不可达（{e.__class__.__name__}: {e}）。请先在落地页启动服务。"
        return 502, [("Content-Type", "text/plain; charset=utf-8")], msg.encode("utf-8")

    out: list = []
    ctype = ""
    for k, v in raw_headers:
        lk = k.lower()
        if lk in _HOP_RESP:
            continue
        if lk == "content-type":
            ctype = v
        if lk == "location" and v.startswith("/"):
            v = location_prefix + v
        out.append((k, v))

    # HTML 注入补丁（仅挂载型代理）
    if location_prefix and ctype.lower().startswith("text/html"):
        content, ctype2 = _patch_html(content, location_prefix)
        out = [(k, ctype2 if k.lower() == "content-type" else v) for k, v in out]
    return status, out, content
