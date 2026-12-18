#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/selfcheck_plugins.py · WebLauncher 插件自检

做的事（全部在本机回环完成，不碰真实浏览器、不开新端口给外部）：
1. 装载全部插件（等价于线上热加载）
2. 在 127.0.0.1 上起一个临时端口跑 create_app() 出来的应用
3. 逐个插件检查：落地页能否返回 HTML、GET 路由能否响应
4. 逐个插件检查：所有 POST 路由在"未登录"时是否返回 401（工具箱安全契约）
5. 汇总打印，有失败则退出码 1

用法：
    .venv\\Scripts\\python.exe tools\\selfcheck_plugins.py
    .venv\\Scripts\\python.exe tools\\selfcheck_plugins.py 8899
"""
from __future__ import annotations

import http.client
import json
import sys
import threading
import time
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

import uvicorn                                   # noqa: E402

from weblauncher import auth, plugins as PL      # noqa: E402
from weblauncher.main import create_app          # noqa: E402

HOST = "127.0.0.1"


# ----------------------------------------------------------------- 最小 HTTP 客户端
def http_call(port: int, method: str, path: str, cookie: str = "",
              body=None, timeout: float = 90.0):
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)
    headers = {"Accept": "*/*"}
    payload = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    try:
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        text = raw.decode("utf-8", errors="replace")
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, text
    finally:
        conn.close()


# ----------------------------------------------------------------- 启动临时服务
class _Server:
    def __init__(self, port: int):
        self.port = port
        self.server = uvicorn.Server(uvicorn.Config(
            create_app(), host=HOST, port=port, log_level="error", access_log=False))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.time() + 25
        while time.time() < deadline and not getattr(self.server, "started", False):
            time.sleep(0.15)
        if not getattr(self.server, "started", False):
            raise RuntimeError("临时服务启动失败")
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=10)


# ----------------------------------------------------------------- 主流程
def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    PL.refresh_plugins()
    registry = PL.get_plugins()

    rows = []
    fails = []

    def record(ok: bool, plugin: str, item: str, detail: str):
        rows.append((("PASS" if ok else "FAIL"), plugin, item, detail))
        if not ok:
            fails.append("%s / %s / %s" % (plugin, item, detail))

    with _Server(port) as srv:
        # 0) 插件列表接口（Mount 会把 /apps 307 到 /apps/，这里直接打带斜杠的地址）
        st, _h, txt = http_call(port, "GET", "/apps/")
        record(st == 200, "-", "GET /apps/", "%s %s" % (st, txt[:80]))

        token = auth.create_session("selfcheck", 1)
        cookie = "wl_session=" + token

        for name in sorted(registry):
            item = registry[name]
            meta = item.get("meta", {})
            if item.get("error"):
                record(False, name, "装载", item["error"])
                continue

            # 1) 落地页
            st, headers, txt = http_call(port, "GET", "/apps/%s/" % name)
            ctype = (headers.get("content-type") or "").lower()
            ok = st == 200 and "html" in ctype
            record(ok, name, "GET /apps/%s/" % name,
                   "%s %s %d bytes" % (st, ctype.split(";")[0], len(txt)))

            router = item.get("router")
            if router is None:
                continue
            all_paths = bool(item.get("all_paths"))
            prefix = "" if all_paths else "/api"

            for route in getattr(router, "routes", []):
                rp = getattr(route, "path", "")
                methods = sorted(getattr(route, "methods", []) or [])
                if "{" in rp:
                    continue
                url = "/apps/%s%s%s" % (name, prefix, rp)
                if rp in ("", "/"):
                    url = "/apps/%s/%s" % (name, prefix) if prefix else "/apps/%s/" % name

                # 2) GET 路由：带登录态应返回 2xx/4xx（不是 5xx）
                if "GET" in methods:
                    try:
                        st, _h, txt = http_call(port, "GET", url, cookie=cookie, timeout=90)
                        ok = st < 500
                        record(ok, name, "GET " + url, "%s %s" % (st, txt[:60].replace("\n", " ")))
                    except Exception as e:
                        record(False, name, "GET " + url, "异常 %s" % e)

                # 3) POST 路由：未登录必须 401（工具箱契约）
                if "POST" in methods and meta.get("group") == "toolbox":
                    try:
                        st, _h, txt = http_call(port, "POST", url, body={}, timeout=30)
                        ok = st == 401
                        record(ok, name, "POST(未登录) " + url,
                               "%s %s" % (st, txt[:60].replace("\n", " ")))
                    except Exception as e:
                        record(False, name, "POST(未登录) " + url, "异常 %s" % e)

    width = max(len(r[2]) for r in rows) if rows else 20
    print()
    print("=" * 96)
    print("WebLauncher 插件自检报告  (%s)" % time.strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 96)
    for st, plugin, item, detail in rows:
        mark = "✅" if st == "PASS" else "❌"
        print("%s %-6s %-22s %-*s %s" % (mark, st, plugin[:22], width, item, detail))
    print("-" * 96)
    print("插件数：%d   检查项：%d   通过：%d   失败：%d"
          % (len(registry), len(rows), len(rows) - len(fails), len(fails)))
    if fails:
        print("\n失败明细：")
        for f in fails:
            print("  -", f)
    print()
    return 0 if not fails else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
