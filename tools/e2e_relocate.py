# -*- coding: utf-8 -*-
"""WebLauncher · 手动扫描 / 收藏保留 / 目录变动重绑 / 快捷方式 端到端自检

- 纯标准库（urllib + cookiejar），进程内起 uvicorn（临时端口 8891）
- 全程临时配置与临时目录，收尾比对真实 config.json MD5 未变
用法：
    D:\\WebLauncher\\.venv\\Scripts\\python.exe tools\\e2e_relocate.py [端口]
"""
from __future__ import annotations

import hashlib
import http.cookiejar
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8891
TEST_PASSWORD = "Reloc@2026-wl"
REAL_CFG = ROOT / "config.json"
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  ✅ " if ok else "  ❌ ") + name + ("  " + detail if detail else ""))


def make_browser():
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.addheaders = [("User-Agent", "wl-e2e-reloc/1.0")]
    return op


def call(op, method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path),
                                 data=data, headers=headers, method=method)
    try:
        with op.open(req, timeout=60) as r:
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


def read_cfg(cfg_path):
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def find_app(cfg_path, app_id):
    return next((a for a in read_cfg(cfg_path).get("apps", []) if a.get("id") == app_id), None)


def main():
    real_md5 = hashlib.md5(REAL_CFG.read_bytes()).hexdigest() if REAL_CFG.exists() else ""
    tmp = Path(tempfile.mkdtemp(prefix="wl_reloc_"))
    fix = tmp / "apps"
    d1 = fix / "01 DemoTool"
    d1.mkdir(parents=True)
    exe = d1 / "DemoTool.exe"
    exe.write_bytes(b"MZ" + b"\x00" * 4094)
    d2 = fix / "02 WebLink"
    d2.mkdir(parents=True)
    url = d2 / "DemoTool 官网.url"
    url.write_text("[InternetShortcut]\nURL=https://example.com/demo\n", encoding="utf-8")

    salt = os.urandom(16).hex()
    phash = hashlib.pbkdf2_hmac("sha256", TEST_PASSWORD.encode(), bytes.fromhex(salt), 200_000).hex()
    cfg = json.loads(REAL_CFG.read_text(encoding="utf-8")) if REAL_CFG.exists() else {}
    cfg.update({
        "host": "127.0.0.1", "port": PORT, "username": "admin",
        "password_salt": salt, "password_hash": phash,
        "lan_only": True, "scan_roots": [str(fix)], "scan_root": str(fix),
        "apps": [], "session_ttl_hours": 12,
    })
    cfg_path = tmp / "config.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.environ["WELLAUNCHER_CONFIG"] = str(cfg_path)

    import uvicorn
    from weblauncher.main import create_app

    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=PORT, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    if not wait_port():
        print("❌ 服务没起来，端口 %d" % PORT)
        return 2

    br = make_browser()
    print("=" * 78)
    print("登录")
    print("=" * 78)
    st, _ = call(br, "POST", "/api/login", {"username": "admin", "password": TEST_PASSWORD})
    check("登录成功", st == 200, "status=%s" % st)

    print("=" * 78)
    print("A. 手动扫描 + 统计字段")
    print("=" * 78)
    st, body = call(br, "POST", "/api/rescan", {"force": True})
    data = json.loads(body)
    check("POST /api/rescan 200", st == 200, "status=%s" % st)
    check("返回只增统计字段", all(k in data for k in ("added", "kept", "relinked", "stale", "dropped")),
          str({k: data.get(k) for k in ("added", "kept", "relinked", "stale", "dropped")}))
    apps = read_cfg(cfg_path)["apps"]
    check("扫描结果写入 config.json", len(apps) >= 2, "count=%d" % len(apps))
    check("条目带 anchor / stale", all("anchor" in a and "stale" in a for a in apps))
    target = next((a for a in apps if a.get("exe") == str(exe)), None)
    check("识别到 EXE 主程序", target is not None)
    app_id = target["id"] if target else ""

    print("=" * 78)
    print("B. 收藏 + 目录改名后手动扫描：收藏与名称保留")
    print("=" * 78)
    st, _ = call(br, "PATCH", "/api/apps/" + app_id, {"favorite": True, "name": "收藏的演示工具"})
    check("收藏并改名", st == 200)
    moved = fix / "99 MovedTool"
    shutil.move(str(d1), str(moved))
    st, body = call(br, "POST", "/api/rescan", {"force": True})
    a = find_app(cfg_path, app_id)
    check("改名后重扫成功", st == 200)
    check("收藏条目仍在且 favorite / name 不变",
          a is not None and a.get("favorite") is True and a.get("name") == "收藏的演示工具")
    check("路径自动重绑到新目录",
          a is not None and a.get("exe", "").lower() == str(moved / "DemoTool.exe").lower(),
          (a or {}).get("exe", ""))
    check("重绑后 stale=False", a is not None and a.get("stale") is False)

    print("=" * 78)
    print("C. 再改名但不扫描：点启动时实时定位并回写")
    print("=" * 78)
    final = fix / "88 FinalTool"
    shutil.move(str(moved), str(final))
    st, body = call(br, "POST", "/api/launch", {"app_id": app_id})
    a = find_app(cfg_path, app_id)
    check("点启动路径已回写到新目录（假 exe 预期启动失败）",
          a is not None and a.get("exe", "").lower() == str(final / "DemoTool.exe").lower(),
          "status=%s body=%s" % (st, body[:120]))
    check("启动自动重绑后 stale=False", a is not None and a.get("stale") is False)

    print("=" * 78)
    print("D. 文件真丢失：标失效并提示重新定位")
    print("=" * 78)
    (final / "DemoTool.exe").unlink()
    st, body = call(br, "POST", "/api/launch", {"app_id": app_id})
    a = find_app(cfg_path, app_id)
    check("提示重新定位", st == 400 and "重新定位" in body, body[:140])
    check("条目标记 stale=True", a is not None and a.get("stale") is True)

    print("=" * 78)
    print("E. 手动重新定位")
    print("=" * 78)
    new_dir = fix / "77 Recovered"
    new_dir.mkdir(exist_ok=True)
    new_exe = new_dir / "DemoTool.exe"
    new_exe.write_bytes(b"MZ" + b"\x00" * 4094)
    st, body = call(br, "POST", "/api/relocate", {"app_id": app_id, "path": str(new_exe)})
    a = find_app(cfg_path, app_id)
    check("POST /api/relocate 成功", st == 200, "status=%s" % st)
    check("绑定新路径且保留收藏",
          a is not None and a.get("exe") == str(new_exe) and a.get("favorite") is True
          and a.get("stale") is False)

    print("=" * 78)
    print("F. 快捷方式 .url 导入与扫描")
    print("=" * 78)
    st, body = call(br, "POST", "/api/import-one", {"exe": str(url)})
    check("导入 .url 快捷方式", st == 200, "status=%s" % st)
    ua = next((a for a in read_cfg(cfg_path)["apps"] if a.get("exe") == str(url)), None)
    check("条目 kind=url 且锚点含目标", ua is not None and ua.get("kind") == "url"
          and "example.com/demo" in (ua.get("anchor") or {}).get("target", ""))

    after_md5 = hashlib.md5(REAL_CFG.read_bytes()).hexdigest() if REAL_CFG.exists() else ""
    check("真实 config.json 未被改动", after_md5 == real_md5)
    shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, good, _ in results if good)
    print("-" * 78)
    print("结果：通过 %d / %d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
