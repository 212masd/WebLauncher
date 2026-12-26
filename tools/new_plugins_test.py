#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/new_plugins_test.py · 三个新插件（relink / importer / shortcuts）端到端回归

在临时配置副本 + 回环临时端口上跑，绝不改动真实 config.json；
覆盖登录闸、锚点计划与重绑、路径解析与导入、快捷方式解析与安全创建。
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
REAL_CFG = BASE / "config.json"
PORT = 18788
COUNTS = {"pass": 0, "fail": 0}


def check(name: str, ok: bool, detail: str = ""):
    COUNTS["pass" if ok else "fail"] += 1
    print("%s %-42s %s" % ("✅" if ok else "❌", name, detail))
    return ok


def call(method: str, path: str, body=None, cookie: str = ""):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    headers = {}
    payload = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    try:
        conn.request(method, path, body=payload, headers=headers)
        r = conn.getresponse()
        return r.status, json.loads(r.read().decode("utf-8", errors="replace"))
    finally:
        conn.close()


def main() -> int:
    real_md5 = hashlib.md5(REAL_CFG.read_bytes()).hexdigest()
    tmp = Path(tempfile.mkdtemp(prefix="wl_newplugins_"))
    try:
        root = tmp / "scanroot"
        (root / "Game A").mkdir(parents=True)
        (root / "Tools").mkdir(parents=True)
        exe1 = root / "Game A" / "GameA.exe"
        exe2 = root / "Tools" / "ToolB.exe"
        exe1.write_bytes(b"MZ" + b"\x00" * 1024)
        exe2.write_bytes(b"MZ" + b"\x11" * 2048)
        url1 = root / "Tools" / "Site.url"
        url1.write_text("[InternetShortcut]\nURL=https://example.com\n", encoding="utf-8")
        lnk_broken = root / "Tools" / "Old.lnk"
        lnk_broken.write_bytes(b"broken lnk")

        os.environ["WELLAUNCHER_CONFIG"] = str(tmp / "config.json")
        import uvicorn  # noqa: E402
        from weblauncher import anchor as wa, auth, config as wc, plugins as PL  # noqa: E402
        from weblauncher.main import create_app  # noqa: E402

        old_exe = root / "OldMove" / "Game A" / "GameA.exe"
        cfg = {
            "apps": [{
                "id": "stale_game", "name": "GameA", "exe": str(old_exe),
                "dir": str(old_exe.parent), "root": str(root), "kind": "exe",
                "category": "游戏娱乐", "icon": "", "enabled": True,
                "custom": False, "pinned": False, "favorite": True,
                "stale": True, "anchor": wa.make_anchor(str(exe1), "exe"),
            }],
            "scan_roots": [str(root)], "port": PORT, "lan_only": True,
            "categories": [], "username": "admin",
        }
        wc.CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        PL.refresh_plugins()
        server = uvicorn.Server(uvicorn.Config(
            create_app(), host="127.0.0.1", port=PORT, log_level="error", access_log=False))
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        deadline = time.time() + 25
        while time.time() < deadline and not server.started:
            time.sleep(0.1)
        if not server.started:
            raise RuntimeError("临时服务启动失败")
        cookie = "wl_session=" + auth.create_session("admin", 1)

        print("=" * 78)
        print("新插件端到端回归 · 临时配置 %s" % wc.CONFIG_PATH)
        print("=" * 78)

        # ---------- 登录闸 ----------
        for name, ep in (("relink", "plan"), ("importer", "preview"), ("shortcuts", "plan")):
            st, _ = call("POST", "/apps/toolbox-%s/api/%s" % (name, ep), {})
            check("%s POST 未登录 401" % name, st == 401, str(st))

        # ---------- toolbox-relink ----------
        st, d = call("GET", "/apps/toolbox-relink/api/overview", cookie=cookie)
        check("relink 总览统计失效 1 条", st == 200 and d.get("dead") == 1 and d.get("favorite") == 1,
              str(d.get("dead")))
        st, d = call("GET", "/apps/toolbox-relink/api/export", cookie=cookie)
        check("relink 导出 CSV 含失效条目", st == 200 and "stale_game" in d.get("csv", ""))
        st, plan = call("POST", "/apps/toolbox-relink/api/plan", {}, cookie=cookie)
        sug = (plan.get("items") or [{}])[0].get("suggested", "")
        check("relink 锚点计划命中新路径", st == 200 and sug == str(exe1), sug)
        st, _ = call("POST", "/apps/toolbox-relink/api/apply",
                     {"token": "bad", "choices": {"stale_game": str(exe1)}}, cookie=cookie)
        check("relink 错误令牌被拒绝", st == 400, str(st))
        st, d = call("POST", "/apps/toolbox-relink/api/apply",
                     {"token": plan["token"], "choices": {"stale_game": str(exe1)}}, cookie=cookie)
        check("relink 批量重绑成功", st == 200 and d.get("ok_count") == 1, str(d.get("ok_count")))
        st, apps = call("GET", "/api/apps")
        recovered = next((a for a in apps.get("apps", []) if a["id"] == "stale_game"), {})
        check("重绑后路径更新且收藏保留",
              recovered.get("exe") == str(exe1) and not recovered.get("stale")
              and recovered.get("favorite") is True, str(recovered.get("exe")))

        # ---------- toolbox-importer ----------
        st, d = call("GET", "/apps/toolbox-importer/api/defaults", cookie=cookie)
        check("importer 默认值返回扫描根", st == 200 and str(root) in d.get("scan_roots", []))
        lines = "\n".join([
            "# 混合输入测试",
            str(exe2),
            "Tools/ToolB.exe",
            str(root / "*" / "*.exe"),
            "GameA",
        ])
        st, prev = call("POST", "/apps/toolbox-importer/api/preview",
                        {"lines": lines, "base": str(root)}, cookie=cookie)
        importable = prev.get("import_lines", [])
        entry_paths = [e.get("exe") for e in prev.get("entries", [])]
        check("importer 解析绝对/相对/通配/模糊并去重",
              st == 200 and str(exe2) in entry_paths and str(exe1) in entry_paths
              and str(exe2) in importable and str(exe1) not in importable,
              "entries=%d, importable=%d, skipped=%d" % (
                  len(entry_paths), len(importable), len(prev.get("skipped", []))))
        check("importer 生成 JSON 预览", '"exe"' in prev.get("json_text", ""))
        st, _ = call("POST", "/apps/toolbox-importer/api/apply",
                     {"token": "bad", "lines": [str(exe2)]}, cookie=cookie)
        check("importer 错误令牌被拒绝", st == 400, str(st))
        st, d = call("POST", "/apps/toolbox-importer/api/apply",
                     {"token": prev["token"], "lines": importable}, cookie=cookie)
        check("importer 一键导入成功", st == 200 and d.get("added_count", 0) >= 1,
              "新增 %s" % d.get("added_count"))
        st, apps = call("GET", "/api/apps")
        check("宿主条目数同步增长",
              len(apps.get("apps", [])) >= 2 and any(a.get("exe") == str(exe2)
                                                    for a in apps.get("apps", [])),
              str(len(apps.get("apps", []))))

        # ---------- toolbox-shortcuts ----------
        st, d = call("GET", "/apps/toolbox-shortcuts/api/scan", cookie=cookie)
        names = [x["name"] for x in d.get("items", [])]
        check("shortcuts 扫描发现 .url 与失效 .lnk",
              st == 200 and "Site" in names and "Old" in names, "%d 个" % d.get("count"))
        site = next((x for x in d.get("items", []) if x["name"] == "Site"), {})
        check("shortcuts 解析 .url 目标", site.get("target") == "https://example.com"
              and site.get("target_exists") is True, site.get("target", ""))
        st, d = call("POST", "/apps/toolbox-shortcuts/api/check",
                     {"paths": [str(url1), str(lnk_broken)]}, cookie=cookie)
        check("shortcuts 批量体检识别失效目标", st == 200 and d.get("broken") == 1,
              "失效 %s" % d.get("broken"))
        st, d = call("GET", "/apps/toolbox-shortcuts/api/export", cookie=cookie)
        check("shortcuts 导出 CSV", st == 200 and "https://example.com" in d.get("csv", ""))
        st, _ = call("POST", "/apps/toolbox-shortcuts/api/plan",
                     {"kind": "url", "name": "Evil", "target": "https://a.com",
                      "out_dir": str(tmp)}, cookie=cookie)
        check("shortcuts 拒绝扫描根外写入", st == 400, str(st))
        st, p = call("POST", "/apps/toolbox-shortcuts/api/plan",
                     {"kind": "url", "name": "MySite", "target": "https://example.org",
                      "out_dir": str(root / "Tools")}, cookie=cookie)
        check("shortcuts 创建计划通过", st == 200 and p.get("dest", "").endswith("MySite.url"),
              p.get("dest", ""))
        st, d = call("POST", "/apps/toolbox-shortcuts/api/create", {"token": p["token"]}, cookie=cookie)
        created = root / "Tools" / "MySite.url"
        check("shortcuts 安全创建 .url", st == 200 and created.is_file()
              and "https://example.org" in created.read_text(encoding="utf-8"))
        st, _ = call("POST", "/apps/toolbox-shortcuts/api/create", {"token": p["token"]}, cookie=cookie)
        check("shortcuts 拒绝覆盖已有文件", st == 409, str(st))

        check("真实 config.json 未被测试改动",
              hashlib.md5(REAL_CFG.read_bytes()).hexdigest() == real_md5)
        print("-" * 78)
        print("结果：通过 %d / 失败 %d" % (COUNTS["pass"], COUNTS["fail"]))
        return 0 if COUNTS["fail"] == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
