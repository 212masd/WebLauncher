#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WebLauncher（软件召唤阵）API 客户端核心库。

目标服务：D:\\WebLauncher 新版 FastAPI 服务（weblauncher/api.py，默认端口 8765）。
本库只用 Python 标准库（urllib + http.cookiejar），零第三方依赖；
接口契约全部来自对 weblauncher/api.py、auth.py、main.py 的只读分析（见 接口分析.md）。

接口清单（v2.0 重构版）：
    POST /api/login              登录，成功后服务端种下 wl_session Cookie
    POST /api/logout             登出
    GET  /api/me                 会话/服务信息（无需登录）
    GET  /api/apps               应用清单 + 扫描根 + 分类（无需登录，仅限局域网）
    POST /api/rescan             重扫 {roots?: [str], force?: bool}
    POST /api/scan-roots         设置扫描根 {scan_roots: [str]}
    GET  /api/drives             盘符列表（需登录）
    POST /api/drives/add-root    把盘符加入扫描根 {drive: str}
    POST /api/launch             启动程序 {app_id: str}
    POST /api/open-folder        打开所在文件夹 {app_id: str}
    POST /api/update-apps        整体覆盖条目 {apps: [dict]}
    POST /api/change-password    改密 {old_password, new_password}

已知服务端行为（客户端据此做了适配）：
- 会话只存内存（weblauncher/auth.py 的 _sessions）：服务重启后所有 Cookie 失效
  → 本库默认 auto_relogin=True，收到 401 自动用已保存的凭据重登一次再重试。
- 登录限速：同一 IP 连续失败 5 次锁 60 秒（auth.py MAX_LOGIN_FAILS）→ 429 映射为
  WLRateLimitedError，调用方应退避，不要重试轰炸。
- 局域网白名单：非私有 IP 会被中间件以 403 + HTML 页面拦截（main.py）→ 403 映射为
  WLLanBlockedError；此时响应体不是 JSON，解析已做容错。
- FastAPI 的错误响应统一是 {"detail": "..."}。
"""
from __future__ import annotations

import http.cookiejar
import json as _json
import urllib.error
import urllib.request

__all__ = [
    "WebLauncherClient", "WebLauncherError", "WLConnectionError", "WLAuthError",
    "WLLanBlockedError", "WLRateLimitedError", "WLNotFoundError",
    "WLBadRequestError", "WLServerError", "normalize_base_url",
]

__version__ = "1.0.0"

DEFAULT_TIMEOUT = 10.0


class WebLauncherError(Exception):
    """WebLauncher 客户端异常基类。status 为 HTTP 状态码（网络错误时为 None）。"""

    def __init__(self, message: str, status: int | None = None,
                 detail: str | None = None):
        super().__init__(message)
        self.status = status
        self.detail = detail


class WLConnectionError(WebLauncherError):
    """连不上服务：地址错误、服务未启动、超时等。"""


class WLAuthError(WebLauncherError):
    """401 未登录/会话失效，或登录凭据错误。"""


class WLLanBlockedError(WLAuthError):
    """403：被局域网白名单拦截（客户端不在私有网段，或服务端 lan_only 开启）。"""


class WLRateLimitedError(WebLauncherError):
    """429：登录失败次数过多被限速（默认 5 次失败锁 60 秒）。"""


class WLNotFoundError(WebLauncherError):
    """404：应用或接口不存在。"""


class WLBadRequestError(WebLauncherError):
    """400：服务端拒绝（路径越界、文件不存在、参数不合法等）。"""


class WLServerError(WebLauncherError):
    """5xx 或非 JSON 响应：服务端内部错误。"""


def normalize_base_url(base_url: str) -> str:
    """归一化 base_url：补 http://、去尾部斜杠和首尾空格。"""
    url = (base_url or "").strip()
    if not url:
        raise ValueError("base_url 不能为空，例如 http://192.168.1.3:8765")
    if "://" not in url:
        url = "http://" + url
    return url.rstrip("/")


def _map_status(status: int, detail: str) -> WebLauncherError:
    """把 HTTP 状态码映射成具体异常类型。"""
    if status == 400:
        return WLBadRequestError(f"服务端拒绝（400）：{detail}", status, detail)
    if status == 401:
        return WLAuthError(f"未登录或凭据错误（401）：{detail}", status, detail)
    if status == 403:
        return WLLanBlockedError(
            "被局域网白名单拦截（403）：本机地址不在服务端允许的私有网段内，"
            "或服务端 lan_only 已开启", status, detail)
    if status == 404:
        return WLNotFoundError(f"不存在（404）：{detail}", status, detail)
    if status == 429:
        return WLRateLimitedError(
            f"登录被限速（429）：{detail or '失败次数过多，请 60 秒后再试'}",
            status, detail)
    if 500 <= status <= 599:
        return WLServerError(f"服务端错误（{status}）：{detail}", status, detail)
    return WebLauncherError(f"请求失败（{status}）：{detail}", status, detail)


class WebLauncherClient:
    """WebLauncher API 客户端。

    用法：
        from wl_client import WebLauncherClient
        c = WebLauncherClient("http://192.168.1.3:8765", "admin", "你的密码")
        c.login()
        for app in c.find_apps(category="开发办公"):
            print(app["name"], app["exe"])
        c.launch_by_name("vscode")

    说明：
    - GET /api/me 与 GET /api/apps 服务端不要求登录（仅局域网限制），
      因此 me()/apps() 未登录时也可用。
    - auto_relogin=True 时，需要登录的接口收到 401 会自动重登一次再重试
      （服务端会话在内存里，服务重启后全员掉线，这个开关就是为此设计）。
    """

    def __init__(self, base_url: str, username: str | None = None,
                 password: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT,
                 auto_relogin: bool = True,
                 user_agent: str | None = None):
        self.base_url = normalize_base_url(base_url)
        self.username = username
        self.password = password
        self.timeout = float(timeout)
        self.auto_relogin = bool(auto_relogin)
        self.user_agent = user_agent or f"wl-client/{__version__}"
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._jar))

    # ---------------- 低层请求 ----------------
    def _decode(self, raw: bytes):
        if not raw:
            return {}
        try:
            return _json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            snippet = raw.decode("utf-8", "replace")[:120].strip()
            raise WLServerError(f"服务端返回了非 JSON 响应：{snippet!r}") from None

    def _detail_of(self, raw: bytes) -> str:
        """从错误响应体里提取可读信息；兼容 {"detail": ...} 与 HTML（403 拦截页）。"""
        try:
            data = _json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return raw.decode("utf-8", "replace")[:120].strip()
        if isinstance(data, dict):
            d = data.get("detail")
            if isinstance(d, list):  # pydantic 校验错误列表
                try:
                    return "; ".join(
                        f"{'.'.join(str(x) for x in e.get('loc', []))}: {e.get('msg', '')}"
                        for e in d if isinstance(e, dict))
                except Exception:
                    return str(d)
            if d is not None:
                return str(d)
            return _json.dumps(data, ensure_ascii=False)
        return str(data)

    def request(self, method: str, path: str, body=None, _retried: bool = False):
        """发一次请求并解析 JSON；非 2xx 抛对应 WebLauncherError 子类。"""
        url = self.base_url + path
        data = None
        headers = {"Accept": "application/json", "User-Agent": self.user_agent}
        if body is not None:
            data = _json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                status = getattr(resp, "status", None) or resp.getcode()
        except urllib.error.HTTPError as e:
            status = e.code
            raw = e.read() if hasattr(e, "read") else b""
            detail = self._detail_of(raw)
            # 会话失效自动重登一次（服务重启后 Cookie 全失效的场景）
            if (status == 401 and self.auto_relogin and not _retried
                    and path != "/api/login"
                    and self.username and self.password is not None):
                self.login()  # 重登失败会直接抛出更具体的错误
                return self.request(method, path, body, _retried=True)
            raise _map_status(status, detail) from None
        except urllib.error.URLError as e:
            raise WLConnectionError(
                f"无法连接 {url}（服务未启动？）：{e.reason}") from None
        except TimeoutError:
            raise WLConnectionError(
                f"连接/读取超时 {url}（>{self.timeout}s）") from None
        except OSError as e:
            raise WLConnectionError(f"网络错误 {url}：{e}") from None
        if status >= 400:
            raise _map_status(status, self._detail_of(raw))
        return self._decode(raw)

    # ---------------- 会话 ----------------
    def login(self, username: str | None = None, password: str | None = None) -> bool:
        """登录；成功后凭据会被保存（供 401 自动重登使用）。

        注意：登录失败时不会覆盖已保存的旧凭据——否则一次失败的
        login(错误密码) 会把自动重登用的好凭据冲掉。
        """
        old_user, old_pass = self.username, self.password
        if username:
            self.username = username
        if password is not None:
            self.password = password
        if not self.username or self.password is None:
            self.username, self.password = old_user, old_pass
            raise WLAuthError("缺少用户名或密码，无法登录")
        try:
            self.request("POST", "/api/login",
                         {"username": self.username, "password": self.password})
        except WebLauncherError:
            self.username, self.password = old_user, old_pass
            raise
        return True

    def logout(self) -> bool:
        """登出并清空本地 Cookie。"""
        self.request("POST", "/api/logout")
        self._jar.clear()
        return True

    # ---------------- 只读信息 ----------------
    def me(self) -> dict:
        """GET /api/me：{authed, username, lan_only, lan_ips, port}。"""
        return self.request("GET", "/api/me")

    def apps(self) -> dict:
        """GET /api/apps：{apps, scan_roots, per_root, new_drives, categories, ...}。"""
        return self.request("GET", "/api/apps")

    def drives(self) -> dict:
        """GET /api/drives：{drives, new_drives, scan_roots}（需登录）。"""
        return self.request("GET", "/api/drives")

    # ---------------- 扫描 ----------------
    def rescan(self, roots=None, force: bool = True) -> dict:
        """POST /api/rescan（需登录）。roots 为空 = 用服务端当前扫描根。"""
        body: dict = {"force": bool(force)}
        if roots:
            body["roots"] = [str(r) for r in roots]
        return self.request("POST", "/api/rescan", body)

    def set_scan_roots(self, roots) -> dict:
        """POST /api/scan-roots（需登录）。"""
        return self.request("POST", "/api/scan-roots",
                            {"scan_roots": [str(r) for r in roots]})

    def add_scan_root(self, drive: str) -> dict:
        """POST /api/drives/add-root（需登录），例如 add_scan_root("G:")。"""
        return self.request("POST", "/api/drives/add-root", {"drive": str(drive)})

    # ---------------- 启动 ----------------
    def launch(self, app_id: str) -> dict:
        """POST /api/launch（需登录）。返回 {"ok": True, "message": ...}。"""
        return self.request("POST", "/api/launch", {"app_id": str(app_id)})

    def open_folder(self, app_id: str) -> dict:
        """POST /api/open-folder（需登录）。"""
        return self.request("POST", "/api/open-folder", {"app_id": str(app_id)})

    # ---------------- 管理 ----------------
    def update_apps(self, apps) -> dict:
        """POST /api/update-apps（需登录）：整体覆盖服务端条目列表，慎用。"""
        return self.request("POST", "/api/update-apps", {"apps": list(apps)})

    def change_password(self, old_password: str, new_password: str) -> dict:
        """POST /api/change-password（需登录）。"""
        return self.request("POST", "/api/change-password",
                            {"old_password": old_password,
                             "new_password": new_password})

    # ---------------- 便捷封装 ----------------
    def probe(self):
        """轻量探活：GET /api/me。返回 (ok, latency_ms, info, error)。"""
        import time as _time
        t0 = _time.perf_counter()
        try:
            info = self.me()
            return True, (_time.perf_counter() - t0) * 1000.0, info, None
        except WebLauncherError as e:
            return False, (_time.perf_counter() - t0) * 1000.0, None, str(e)

    def is_alive(self) -> bool:
        """服务是否可达（不抛异常）。"""
        return self.probe()[0]

    def find_apps(self, name: str | None = None, category: str | None = None,
                  enabled_only: bool = False, apps: list | None = None) -> list:
        """客户端侧过滤应用；name 对 id/name/dir/exe 做不区分大小写的子串匹配。"""
        data = apps if apps is not None else self.apps().get("apps", [])
        out = []
        kw = (name or "").lower()
        for a in data:
            if enabled_only and a.get("enabled") is False:
                continue
            if category and a.get("category") != category:
                continue
            if kw:
                hay = " ".join(str(a.get(k, ""))
                               for k in ("id", "name", "dir", "exe")).lower()
                if kw not in hay:
                    continue
            out.append(a)
        return out

    def resolve_app(self, key, apps: list | None = None) -> dict:
        """把「id 或名称（支持子串）」解析成唯一应用；歧义/找不到时抛异常并列出候选。"""
        data = apps if apps is not None else self.apps().get("apps", [])
        k = str(key).strip().lower()
        if not k:
            raise WLBadRequestError("应用名/ID 不能为空")
        hits = [a for a in data if str(a.get("id", "")).lower() == k]
        if not hits:
            hits = [a for a in data if str(a.get("name", "")).lower() == k]
        if not hits:
            hits = [a for a in data
                    if k in str(a.get("name", "")).lower()
                    or k in str(a.get("id", "")).lower()]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise WLNotFoundError(
                f"找不到匹配「{key}」的应用（服务端共 {len(data)} 个条目）")
        preview = "、".join(str(a.get("name") or a.get("id") or "?") for a in hits[:6])
        more = "…" if len(hits) > 6 else ""
        raise WLBadRequestError(
            f"「{key}」匹配到 {len(hits)} 个应用，请用更精确的名称或 id：{preview}{more}")

    def launch_by_name(self, key) -> dict:
        """按名称/id（支持子串）启动应用。"""
        return self.launch(self.resolve_app(key)["id"])

    def open_folder_by_name(self, key) -> dict:
        """按名称/id（支持子串）打开应用所在文件夹。"""
        return self.open_folder(self.resolve_app(key)["id"])

    # ---------------- 上下文 ----------------
    def close(self):
        """清空本地会话 Cookie（只影响本客户端）。"""
        self._jar.clear()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


if __name__ == "__main__":
    # 极简自检：python wl_client.py http://127.0.0.1:8765
    import sys
    if len(sys.argv) != 2:
        print("用法：python wl_client.py <base_url>   # 探活一次")
        sys.exit(2)
    _c = WebLauncherClient(sys.argv[1])
    _ok, _ms, _info, _err = _c.probe()
    print(("OK " if _ok else "FAIL ") + f"{_ms:.0f}ms " + (_err or str(_info)))
    sys.exit(0 if _ok else 1)
