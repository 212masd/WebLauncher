#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WebLauncher · 单条 CRUD / 搜索镜像 / 小浣熊插件 / 旧接口兼容 端到端自检

- 纯标准库（urllib + cookiejar），进程内起 uvicorn（临时端口）
- 全程使用 %TEMP% 下的**临时配置副本**，不写用户 config.json；收尾比对真配置字节数未变
- 兼容 Python 3.8+（venv 为 3.9.1，禁用 3.10+ 语法）

用法：
    D:\\WebLauncher\\.venv\\Scripts\\python.exe tools\\e2e_crud.py [端口]
"""
from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8892
TEST_PASSWORD = "Crud@2026-wl"
REAL_CFG = ROOT / "config.json"

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  ✅ " if ok else "  ❌ ") + name + ("  " + detail if detail else ""))


def make_browser():
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", "wl-e2e-crud/1.0")]
    return opener


def call(opener, method, path, body=None):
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
    except Exception as e:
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


def build_fixture():
    tmp = Path(tempfile.mkdtemp(prefix="wl_crud_"))
    fix = tmp / "fixture"
    (fix / "01 实用工具" / "WeiXinTool").mkdir(parents=True)
    (fix / "02 游戏" / "GameX").mkdir(parents=True)
    (fix / "01 实用工具" / "WeiXinTool" / "WeiXinTool.exe").write_bytes(b"MZ fake")
    (fix / "02 游戏" / "GameX" / "GameX.exe").write_bytes(b"MZ fake")
    (fix / "Other").mkdir(parents=True)
    (fix / "Other" / "QQ.exe").write_bytes(b"MZ fake")
    (fix / "Other" / "新条目.exe").write_bytes(b"MZ fake")

    salt_hex = os.urandom(16).hex()
    phash = hashlib.pbkdf2_hmac("sha256", TEST_PASSWORD.encode(), bytes.fromhex(salt_hex), 200_000).hex()
    cfg = json.loads(REAL_CFG.read_text(encoding="utf-8")) if REAL_CFG.exists() else {}
    cfg.update({
        "host": "127.0.0.1", "port": PORT, "username": "admin",
        "password_salt": salt_hex, "password_hash": phash,
        "lan_only": True, "scan_roots": [str(fix)], "scan_root": str(fix),
        "apps": [], "session_ttl_hours": 12,
    })
    cfg_path = tmp / "config.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return tmp, fix, cfg_path


def main():
    real_size = REAL_CFG.stat().st_size if REAL_CFG.exists() else -1
    real_md5 = hashlib.md5(REAL_CFG.read_bytes()).hexdigest() if REAL_CFG.exists() else ""

    tmp, fix, cfg_path = build_fixture()
    os.environ["WELLAUNCHER_CONFIG"] = str(cfg_path)

    import uvicorn
    from weblauncher.main import create_app, start_plugin_watcher

    start_plugin_watcher()
    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    if not wait_port():
        print("❌ 服务没起来，端口 %d" % PORT)
        return 2

    br = make_browser()
    anon = make_browser()

    print("=" * 78)
    print("A. 登录 + 未鉴权拦截")
    print("=" * 78)
    st, _ = call(anon, "POST", "/api/apps", {"exe": "x.exe"})
    check("POST /api/apps 未登录 -> 401", st == 401, "status=%s" % st)
    st, _ = call(anon, "PATCH", "/api/apps/x", {"name": "x"})
    check("PATCH /api/apps/{id} 未登录 -> 401", st == 401, "status=%s" % st)
    st, _ = call(anon, "DELETE", "/api/apps/x")
    check("DELETE /api/apps/{id} 未登录 -> 401", st == 401, "status=%s" % st)
    st, _ = call(anon, "GET", "/api/apps/x")
    check("GET /api/apps/{id} 未登录 -> 401", st == 401, "status=%s" % st)
    st, body = call(br, "POST", "/api/login", {"username": "admin", "password": TEST_PASSWORD})
    check("登录成功", st == 200, "status=%s" % st)

    print("=" * 78)
    print("B. 单条 CRUD 全链路（建 → 查 → 改 → 删 → 再查 404）")
    print("=" * 78)
    exe_qq = str(fix / "Other" / "QQ.exe")
    st, body = call(br, "POST", "/api/apps", {"exe": exe_qq, "name": "  QQ 客户端  ", "category": "通讯社交"})
    d = json.loads(body) if st else {}
    app_id = (d.get("app") or {}).get("id")
    check("POST /api/apps 新建 -> 201", st == 201 and app_id, "status=%s id=%s" % (st, app_id))

    st, body = call(br, "POST", "/api/apps", {"exe": exe_qq})
    check("POST 重复 EXE -> 409", st == 409, "status=%s" % st)

    st, body = call(br, "POST", "/api/apps", {"exe": str(fix / "nope.exe")})
    check("POST 不存在的 EXE -> 400", st == 400, "status=%s" % st)

    st, body = call(br, "GET", "/api/apps/%s" % app_id)
    one = json.loads(body) if st == 200 else {}
    check("GET /api/apps/{id} -> 200 且字段齐", st == 200 and one.get("name") == "QQ 客户端"
          and one.get("exe") and one.get("dir"), "status=%s name=%r" % (st, one.get("name")))

    st, body = call(br, "PATCH", "/api/apps/%s" % app_id,
                    {"name": "QQ（改名）", "category": "开发办公", "enabled": False, "pinned": True})
    upd = json.loads(body).get("app", {}) if st == 200 else {}
    check("PATCH 改名/改分类/停用/置顶", st == 200 and upd.get("name") == "QQ（改名）"
          and upd.get("category") == "开发办公" and upd.get("enabled") is False
          and upd.get("pinned") is True,
          "status=%s %s" % (st, {k: upd.get(k) for k in ("name", "category", "enabled", "pinned")}))

    st, body = call(br, "PATCH", "/api/apps/%s" % app_id, {"category": "不存在的分类"})
    check("PATCH 未知分类 -> 400", st == 400, "status=%s" % st)

    st, body = call(br, "PATCH", "/api/apps/not-exist-id", {"name": "x"})
    check("PATCH 未知 id -> 404", st == 404, "status=%s" % st)

    st, body = call(br, "GET", "/api/apps/%s" % app_id)
    check("PATCH 落盘（重新 GET 命中新值）",
          json.loads(body).get("name") == "QQ（改名）" if st == 200 else False, "status=%s" % st)

    st, body = call(br, "DELETE", "/api/apps/%s" % app_id)
    dd = json.loads(body) if st == 200 else {}
    check("DELETE -> 200 且 deleted_files=false", st == 200 and dd.get("deleted_files") is False,
          "status=%s" % st)
    check("DELETE 不碰磁盘（exe 仍在）", os.path.isfile(exe_qq), exe_qq)

    st, body = call(br, "GET", "/api/apps/%s" % app_id)
    check("删除后再查 -> 404", st == 404, "status=%s" % st)

    st, body = call(br, "DELETE", "/api/apps/%s" % app_id)
    check("重复 DELETE -> 404", st == 404, "status=%s" % st)

    print("=" * 78)
    print("C. 搜索镜像 /api/apps?q=（只按名称、去空格、忽略大小写）")
    print("=" * 78)
    for exe in (str(fix / "01 实用工具" / "WeiXinTool" / "WeiXinTool.exe"),):
        call(br, "POST", "/api/apps", {"exe": exe, "name": "WeiXinTool 微信工具"})
    call(br, "POST", "/api/apps", {"exe": str(fix / "Other" / "新条目.exe"), "name": "Clannad 汉化版"})

    def q_get(q):
        st, body = call(br, "GET", "/api/apps?q=" + urllib.request.quote(q))
        return (st, json.loads(body) if st == 200 else {})

    st, d = q_get("微信")
    check("q=微信 命中 1 条且名称含微信",
          st == 200 and d.get("count") == 1 and "微信" in (d.get("apps") or [{}])[0].get("name", ""),
          "count=%s" % d.get("count"))
    st, d = q_get("  微信  ")
    check("q 带首尾空格 -> 仍命中", d.get("count") == 1, "count=%s" % d.get("count"))
    st, d = q_get("weixintool")
    check("q 小写命中（不区分大小写）", d.get("count") == 1, "count=%s" % d.get("count"))
    st, d = q_get("CLANNAD")
    check("q 大写命中 Clannad", d.get("count") == 1, "count=%s" % d.get("count"))
    st, d = q_get("")
    check("q 为空 -> 全部", d.get("count") == d.get("total") and d.get("count", 0) >= 2,
          "count=%s total=%s" % (d.get("count"), d.get("total")))
    st, d = q_get("01 实用工具")
    check("q 命中目录名但不在名称里 -> 0（只按名称）", d.get("count") == 0, "count=%s" % d.get("count"))
    st, d = q_get("不存在词xyz")
    check("q 无结果 -> 0", d.get("count") == 0, "count=%s" % d.get("count"))

    print("=" * 78)
    print("D. 小浣熊工具箱插件（apps/ranger-toolbox）")
    print("=" * 78)
    st, body = call(br, "GET", "/apps/ranger-toolbox/")
    check("落地页 200", st == 200 and len(body) > 500, "status=%s %dB" % (st, len(body)))
    st, body = call(br, "GET", "/apps/ranger-toolbox/api/status")
    d = json.loads(body) if st == 200 else {}
    check("GET /api/status（探活可用性）", st == 200 and "available" in d,
          "status=%s available=%s degraded=%s" % (st, d.get("available"), d.get("degraded")))
    st, body = call(br, "GET", "/apps/ranger-toolbox/api/ping")
    d = json.loads(body) if st == 200 else {}
    check("GET /api/ping（延迟）", st == 200 and "latency_ms" in d,
          "status=%s latency=%s" % (st, d.get("latency_ms")))
    st, body = call(br, "GET", "/apps/ranger-toolbox/api/apps-count")
    d = json.loads(body) if st == 200 else {}
    check("GET /api/apps-count（条目数）", st == 200 and isinstance(d.get("count"), int),
          "status=%s count=%s" % (st, d.get("count")))
    st, body = call(br, "GET", "/apps/ranger-toolbox/api/monitor")
    d = json.loads(body) if st == 200 else {}
    check("GET /api/monitor（服务监控）", st == 200 and "ok" in d, "status=%s" % st)
    st, body = call(anon, "POST", "/apps/ranger-toolbox/api/launch", {"mode": "name", "value": "微信工具"})
    check("POST /api/launch 未登录 -> 401", st == 401, "status=%s" % st)
    st, body = call(br, "POST", "/apps/ranger-toolbox/api/launch", {"mode": "name", "value": "WeiXinTool"})
    d = json.loads(body) if st == 200 else {}
    check("POST /api/launch 默认 dry-run（不启动）",
          st == 200 and d.get("dry_run") is True and d.get("plan") is not None,
          "status=%s plan=%s" % (st, d.get("plan_count")))
    st, body = call(br, "POST", "/apps/ranger-toolbox/api/launch",
                    {"mode": "name", "value": "WeiXinTool", "dry_run": False, "confirm": "随便写"})
    d = json.loads(body) if st in (200, 400) else {}
    check("POST /api/launch 真启动缺二次确认 -> 拒绝", d.get("rejected") is True or st == 400,
          "status=%s rejected=%s" % (st, d.get("rejected")))

    print("=" * 78)
    print("E. 旧接口兼容 /api/update-apps")
    print("=" * 78)
    st, body = call(br, "GET", "/api/apps")
    apps = json.loads(body).get("apps", [])
    keep = apps[:1]
    st, body = call(br, "POST", "/api/update-apps", {"apps": keep})
    check("POST /api/update-apps 整表覆盖仍可用", st == 200 and json.loads(body).get("count") == len(keep),
          "status=%s" % st)
    st, body = call(br, "GET", "/api/apps")
    check("覆盖后条目数变少（旧行为一致）", len(json.loads(body).get("apps", [])) == len(keep),
          "apps=%s" % len(json.loads(body).get("apps", [])))

    print("=" * 78)
    print("F. 兜底与真实配置零污染")
    print("=" * 78)
    st, body = call(br, "GET", "/api/apps/..%2F..%2Fetc")
    check("/api/apps/奇怪 id -> 404", st == 404, "status=%s" % st)
    st, body = call(br, "GET", "/apps/no-such-plugin-xyz/")
    check("未知插件落地页 -> 404", st == 404, "status=%s" % st)

    server.should_exit = True
    time.sleep(0.6)
    after_size = REAL_CFG.stat().st_size if REAL_CFG.exists() else -1
    after_md5 = hashlib.md5(REAL_CFG.read_bytes()).hexdigest() if REAL_CFG.exists() else ""
    check("真实 config.json 未被本轮测试改动",
          after_size == real_size and after_md5 == real_md5,
          "before=%sB after=%sB md5=%s" % (real_size, after_size, real_md5[:8]))

    passed = sum(1 for _n, ok, _d in results if ok)
    total = len(results)
    print("=" * 78)
    print("CRUD/契约自检结果：%d 项，通过 %d，失败 %d" % (total, passed, total - passed))
    print("=" * 78)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
