#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WebLauncher · 宿主层端到端自检（登录鉴权 / 应用导入 / 路由兜底 / 插件落地页）

特点：
- 纯标准库（urllib + cookiejar），不依赖 httpx / requests
- 使用 **临时配置副本**（WELLAUNCHER_CONFIG 指向 %TEMP% 下的副本），
  全程不写用户的 config.json，测完自删临时目录
- 进程内起 uvicorn（临时端口），不占用 8765，不影响常驻服务
兼容 Python 3.8+（项目 venv 为 3.9.1，禁用 3.10+ 语法）

用法：
    D:\\WebLauncher\\.venv\\Scripts\\python.exe tools\\e2e_launcher.py [端口]
"""
from __future__ import annotations

import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import http.cookiejar
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8897
TEST_PASSWORD = "Test@2026-wl"

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  ✅ " if ok else "  ❌ ") + name + ("  " + detail if detail else ""))


def make_browser():
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", "wl-e2e/1.0")]
    return opener


def call(opener, method, path, body=None):
    """返回 (status, text)。不抛异常，4xx/5xx 交给调用方判断。"""
    url = "http://127.0.0.1:%d%s" % (PORT, path)
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # 连接失败等
        return 0, repr(e)


def wait_port(timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = socket.socket()
        s.settimeout(0.4)
        try:
            s.connect(("127.0.0.1", PORT))
            s.close()
            return True
        except Exception:
            s.close()
            time.sleep(0.3)
    return False


# ---------------------------------------------------------------- 夹具
def build_fixture():
    """临时配置 + 假 exe 目录，绝不碰用户真配置。"""
    tmp = Path(tempfile.mkdtemp(prefix="wl_e2e_"))
    fix = tmp / "fixture"
    (fix / "AppA" / "sub").mkdir(parents=True)
    (fix / "AppB").mkdir(parents=True)
    (fix / "AppA" / "AppA.exe").write_bytes(b"MZ fake")
    (fix / "AppA" / "sub" / "Deep.exe").write_bytes(b"MZ fake")
    (fix / "AppB" / "AppB.exe").write_bytes(b"MZ fake")
    (fix / "notes.txt").write_text("not an exe", encoding="utf-8")

    src = ROOT / "config.json"
    cfg = json.loads(src.read_text(encoding="utf-8")) if src.exists() else {}
    # 自己算 pbkdf2（与 weblauncher.config.hash_password 同算法），
    # 避免在设置 WELLAUNCHER_CONFIG 之前就 import 配置模块把真配置路径缓存进去
    import hashlib
    import secrets
    salt_hex = secrets.token_bytes(16).hex()
    phash = hashlib.pbkdf2_hmac("sha256", TEST_PASSWORD.encode("utf-8"),
                                bytes.fromhex(salt_hex), 200_000).hex()
    cfg.update({
        "host": "127.0.0.1",
        "port": PORT,
        "username": "admin",
        "password_salt": salt_hex,
        "password_hash": phash,
        "lan_only": True,
        "scan_roots": [str(fix)],
        "scan_root": str(fix),
        "apps": [],            # 空列表：导入断言更干净
        "session_ttl_hours": 12,
    })
    cfg_path = tmp / "config.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return tmp, fix, cfg_path


def main():
    tmp, fix, cfg_path = build_fixture()
    os.environ["WELLAUNCHER_CONFIG"] = str(cfg_path)

    import uvicorn
    from weblauncher.main import create_app, start_plugin_watcher
    from weblauncher import plugins as plugin_mod

    start_plugin_watcher()
    app = create_app()
    plugin_names = sorted(plugin_mod.get_plugins().keys())

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT,
                                           log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    if not wait_port():
        print("❌ 服务没起来，端口 %d" % PORT)
        return 2

    print("=" * 78)
    print("A. 登录与鉴权")
    print("=" * 78)
    anon = make_browser()
    st, body = call(anon, "GET", "/")
    check("/ 未登录 -> 跳转登录页", st in (302, 307) or "<form" in body or "登录" in body,
          "status=%s" % st)
    st, body = call(anon, "GET", "/login")
    check("/login 可匿名访问", st == 200 and "登录" in body, "status=%s %dB" % (st, len(body)))
    st, body = call(anon, "POST", "/api/rescan", {"force": True})
    check("/api/rescan 未登录 -> 401", st == 401, "status=%s" % st)
    st, body = call(anon, "POST", "/api/import-one", {"exe": "x.exe"})
    check("/api/import-one 未登录 -> 401", st == 401, "status=%s" % st)
    st, body = call(anon, "POST", "/api/import-batch", {"lines": "x"})
    check("/api/import-batch 未登录 -> 401", st == 401, "status=%s" % st)
    st, body = call(anon, "POST", "/api/update-apps", {"apps": []})
    check("/api/update-apps 未登录 -> 401", st == 401, "status=%s" % st)
    st, body = call(anon, "POST", "/api/login", {"username": "admin", "password": "wrong-pw"})
    check("错误密码 -> 401", st == 401, "status=%s" % st)

    br = make_browser()
    st, body = call(br, "POST", "/api/login", {"username": "admin", "password": TEST_PASSWORD})
    check("正确密码 -> 200 + 会话", st == 200, "status=%s %s" % (st, body[:60]))
    st, body = call(br, "GET", "/api/me")
    check("/api/me -> authed=true", st == 200 and json.loads(body).get("authed") is True,
          "status=%s" % st)

    print("=" * 78)
    print("B. 应用导入（单条 EXE / 批量清单 / 目录）")
    print("=" * 78)
    exe_a = str(fix / "AppA" / "AppA.exe")
    exe_b = str(fix / "AppB" / "AppB.exe")
    exe_deep = str(fix / "AppA" / "sub" / "Deep.exe")

    st, body = call(br, "POST", "/api/import-one", {"exe": exe_a})
    ok = st == 200 and json.loads(body).get("added_count") == 1
    check("单条导入（EXE 绝对路径）", ok, "status=%s %s" % (st, body[:90]))

    st, body = call(br, "POST", "/api/import-one", {"exe": exe_a})
    check("重复导入同一 EXE -> 409", st == 409, "status=%s" % st)

    st, body = call(br, "POST", "/api/import-one", {"exe": str(fix / "notes.txt")})
    check("非 exe -> 400", st == 400, "status=%s" % st)

    st, body = call(br, "POST", "/api/import-one", {"exe": str(fix / "nope.exe")})
    check("文件不存在 -> 400", st == 400, "status=%s" % st)

    st, body = call(br, "POST", "/api/import-one", {"exe": ""})
    check("空路径 -> 400", st == 400, "status=%s" % st)

    # 批量：exe 行 + 目录行（非递归，只识别主程序）+ 不存在行 + 注释行
    lines = "\n".join([
        "# 注释行会被忽略",
        exe_b,
        str(fix / "AppA"),
        str(fix / "MissingDir"),
        str(fix / "notes.txt"),
    ])
    st, body = call(br, "POST", "/api/import-batch", {"lines": lines})
    d = json.loads(body) if st == 200 else {}
    check("批量导入（清单混合）", st == 200 and d.get("added_count", 0) >= 1
          and d.get("skipped") is not None,
          "status=%s added=%s dup=%s skipped=%s" % (
              st, d.get("added_count"), d.get("duplicate_count"),
              len(d.get("skipped") or [])))
    check("批量导入跳过不存在/非 exe", st == 200 and len(d.get("skipped") or []) >= 2,
          "skipped=%s" % [s.get("reason") for s in (d.get("skipped") or [])])

    # 批量递归：目录递归能收录子目录里的 exe
    st, body = call(br, "POST", "/api/import-batch",
                    {"lines": str(fix), "recursive": True})
    d2 = json.loads(body) if st == 200 else {}
    st2, apps_body = call(br, "GET", "/api/apps")
    total = len(json.loads(apps_body).get("apps", []))
    check("批量递归导入目录", st == 200 and d2.get("duplicate_count", 0) >= 1,
          "status=%s added=%s dup=%s" % (st, d2.get("added_count"), d2.get("duplicate_count")))
    check("导入结果已落库（/api/apps 可读）", total >= 3, "apps=%d" % total)

    st, body = call(br, "POST", "/api/import-batch", {"lines": "   \n\n#仅注释\n"})
    check("空清单 -> 400", st == 400, "status=%s" % st)

    print("=" * 78)
    print("C. 扫描 / 启动 / 兜底路由")
    print("=" * 78)
    st, body = call(br, "POST", "/api/rescan", {"force": True})
    check("/api/rescan 登录后可扫", st == 200, "status=%s %s" % (st, body[:80]))
    st, body = call(br, "GET", "/api/apps")
    check("/api/apps 返回分类表", st == 200 and "categories" in body, "status=%s" % st)
    st, body = call(br, "POST", "/api/launch", {"app_id": "no-such-app"})
    check("/api/launch 未知 id -> 404", st == 404, "status=%s" % st)
    st, body = call(anon, "GET", "/static/app.js")
    check("/static/app.js 200", st == 200 and len(body) > 1000, "status=%s %dB" % (st, len(body)))
    st, body = call(anon, "GET", "/apps/")
    check("/apps/ 插件清单可读", st == 200 and "toolbox-doctor" in body, "status=%s" % st)
    st, body = call(anon, "GET", "/apps/no-such-plugin/")
    check("/apps/不存在/ -> 404 兜底", st == 404, "status=%s" % st)

    print("=" * 78)
    print("D. 12 个插件落地页")
    print("=" * 78)
    bad = []
    for n in plugin_names:
        st, body = call(anon, "GET", "/apps/%s/" % n)
        if st != 200 or len(body) < 100 or "<" not in body:
            bad.append("%s(status=%s,%dB)" % (n, st, len(body)))
    check("全部插件落地页 200", not bad, "共 %d 个插件%s" % (
        len(plugin_names), "" if not bad else "，异常：" + ", ".join(bad)))

    print("=" * 78)
    print("E. 端口收编检查（run_guarded 强制回环）")
    print("=" * 78)
    sys.path.insert(0, str(ROOT / "apps" / "_shared"))
    import run_guarded
    check("run_guarded 通配地址改写表", run_guarded._WILDCARD_V4 == {"0.0.0.0", ""}
          and "::" in run_guarded._WILDCARD_V6, "V4=%s V6=%s" % (
              sorted(run_guarded._WILDCARD_V4), sorted(run_guarded._WILDCARD_V6)))

    server.should_exit = True
    time.sleep(1.2)
    shutil.rmtree(tmp, ignore_errors=True)

    total_n = len(results)
    ok_n = sum(1 for _n, ok, _d in results if ok)
    print("=" * 78)
    print("宿主层自检结果：%d 项，通过 %d，失败 %d" % (total_n, ok_n, total_n - ok_n))
    print("=" * 78)
    return 0 if ok_n == total_n else 1


if __name__ == "__main__":
    sys.exit(main())
