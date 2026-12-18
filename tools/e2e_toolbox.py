#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/e2e_toolbox.py · 工具箱插件端到端联调（真 HTTP + 真登录态 + 真文件）

和 selfcheck_plugins.py 的区别：
- selfcheck 只验证"页面能开、GET 能回、POST 未登录会 401"
- 本脚本拿真实 session cookie，按前端实际的请求体调一遍
  video / clean / move / bat / links / watch / doctor 的关键链路，
  并且真的在临时目录里造文件、移动、删进回收站、再撤销

所有测试文件都建在 workspace 暂存区，跑完自动清理；不会碰用户数据。
用法：
    .venv\\Scripts\\python.exe tools\\e2e_toolbox.py
"""
from __future__ import annotations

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

import uvicorn                                   # noqa: E402

from weblauncher import auth, plugins as PL    # noqa: E402
from weblauncher.main import create_app          # noqa: E402

HOST = "127.0.0.1"
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8898
COOKIE = "wl_session=" + auth.create_session("e2e", 1)
PL.refresh_plugins()                             # 等同于线上热加载，先装载插件

ROOT = Path(tempfile.mkdtemp(prefix="wl_e2e_", dir=os.environ.get("TEMP") or None))
RESULTS = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((ok, name, detail))
    print(("  ✅ " if ok else "  ❌ ") + name + ("  " + detail if detail else ""))
    return ok


def call(method: str, path: str, body=None, timeout: float = 60.0):
    conn = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    headers = {"Content-Type": "application/json", "Cookie": COOKIE}
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    try:
        conn.request(method, path, body=payload, headers=headers)
        r = conn.getresponse()
        raw = r.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except Exception:
            data = {"_raw": raw[:300]}
        return r.status, data
    finally:
        conn.close()


def wait_job(plugin: str, job_id: str, timeout: float = 45.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st, data = call("GET", "/apps/%s/api/job/%s" % (plugin, job_id))
        if st == 200 and data.get("state") in ("done", "error", "cancelled"):
            return data
        time.sleep(0.3)
    return {"state": "timeout"}


def mk(path: Path, size: int = 64):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def main() -> int:
    gen_dir = ROOT / "gen"
    src_dir = ROOT / "src"
    dst_dir = ROOT / "dst"
    bat_dir = ROOT / "bat"

    # ---- 造素材 ----
    for i in range(1, 7):
        mk(gen_dir / ("都市 片段%02d.mp4" % i), 200 + i)
    mk(gen_dir / "校园 日常01.mkv", 300)
    mk(gen_dir / ("我们那些年 第01集.mp4"), 400)
    mk(gen_dir / ("我们那些年 第02集.mp4"), 401)
    (gen_dir / "空目录").mkdir(exist_ok=True)

    for ext, size in ((".mp4", 100), (".mkv", 200), (".jpg", 300), (".txt", 400)):
        mk(src_dir / ("素材" + ext), size)

    mk(bat_dir / "坏样本1.bat", 10)
    (bat_dir / "坏样本1.bat").write_bytes(
        b"@echo off\r\necho \xe4\xbd\xa0\xe5\xa5\xbd\r\n".replace(b"\r\n", b"\n"))
    (bat_dir / "坏样本2.bat").write_bytes(b"\xef\xbb\xbf@echo off\necho hi\npause\n")

    server = uvicorn.Server(uvicorn.Config(create_app(), host=HOST, port=PORT,
                                           log_level="error", access_log=False))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(120):
        if getattr(server, "started", False):
            break
        time.sleep(0.15)
    print("\n临时服务：http://%s:%d   测试根目录：%s\n" % (HOST, PORT, ROOT))

    # ============================ toolbox-video ============================
    print("[1] toolbox-video 扫描 / 归类 / 执行 / 撤销")
    st, d = call("POST", "/apps/toolbox-video/api/scan", {"root": str(gen_dir)})
    check("scan 返回统计", st == 200 and d.get("video_count", 0) >= 9,
          "status=%s video_count=%s" % (st, d.get("video_count")))
    st, plan = call("POST", "/apps/toolbox-video/api/plan/classify",
                    {"root": str(gen_dir), "keywords": ["都市", "校园"], "mode": "move"})
    ok = st == 200 and plan.get("token") and plan.get("plan_id")
    check("plan/classify 出计划+令牌", bool(ok),
          "status=%s items=%d" % (st, len(plan.get("items") or [])))
    if ok:
        st, ap = call("POST", "/apps/toolbox-video/api/apply",
                      {"token": plan["token"], "plan_id": plan["plan_id"]})
        job = wait_job("toolbox-video", ap.get("job_id", "")) if st == 200 else {}
        moved = (job.get("result") or {}).get("moved")
        check("apply 执行成功", job.get("state") == "done", "state=%s moved=%s" % (job.get("state"), moved))
        check("磁盘真实归类", (gen_dir / "都市").is_dir() and (gen_dir / "校园").is_dir(),
              "都市/校园 子目录存在")
        st, ul = call("GET", "/apps/toolbox-video/api/undo-list")
        rec = (ul.get("records") or [{}])[0]
        if rec.get("id"):
            st, un = call("POST", "/apps/toolbox-video/api/undo", {"record_id": rec["id"]})
            leftover = len(list((gen_dir / "都市").rglob("*.*"))) + len(list((gen_dir / "校园").rglob("*.*")))
            back = len([p for p in gen_dir.glob("*.*") if p.suffix.lower() in (".mp4", ".mkv")])
            check("undo 还原", st == 200 and leftover == 0 and back >= 7,
                  "status=%s 归类目录残留=%d 根目录视频=%d" % (st, leftover, back))

    # ============================ toolbox-move ============================
    print("[2] toolbox-move 预览 / 搬家 / 撤销")
    st, prev = call("POST", "/apps/toolbox-move/api/preview",
                    {"source_root": str(src_dir), "target_root": str(dst_dir),
                     "mode": "move", "layout": "by_type", "conflict": "rename"})
    ok = st == 200 and prev.get("token")
    check("preview 出计划+令牌", bool(ok), "status=%s items=%d" % (st, len(prev.get("items") or [])))
    if ok:
        st, ap = call("POST", "/apps/toolbox-move/api/apply", {"token": prev["token"]})
        job = wait_job("toolbox-move", ap.get("job_id", "")) if st == 200 else {}
        left = list(src_dir.rglob("*.*"))
        check("apply 搬家完成", job.get("state") == "done" and not left,
              "state=%s 源剩余=%d" % (job.get("state"), len(left)))
        st, ul = call("GET", "/apps/toolbox-move/api/undo-list")
        rec = (ul.get("records") or [{}])[0]
        if rec.get("id"):
            st, un = call("POST", "/apps/toolbox-move/api/undo", {"record_id": rec["id"]})
            back = list(src_dir.rglob("*.*"))
            check("undo 还原", st == 200 and len(back) == 4, "status=%s 还原=%d" % (st, len(back)))

    # ============================ toolbox-clean ============================
    print("[3] toolbox-clean 预览 / 二次确认 / 回收站 / 还原")
    trash_dir = ROOT / "trashme"
    mk(trash_dir / "a.tmp", 11)
    mk(trash_dir / "b.tmp", 12)
    mk(trash_dir / "广告弹窗.txt", 13)
    (trash_dir / "空目录").mkdir(exist_ok=True)
    st, prev = call("POST", "/apps/toolbox-clean/api/preview",
                    {"root": str(trash_dir),
                     "rules": {"exts": ["tmp"], "name_patterns": ["*广告*"], "empty_dirs": True}})
    ok = st == 200 and prev.get("token")
    check("preview 出计划+令牌", bool(ok), "status=%s total=%s" % (st, prev.get("total")))
    if ok:
        st, d = call("POST", "/apps/toolbox-clean/api/apply",
                     {"plan_id": prev.get("plan_id"), "token": prev["token"], "confirm": "删除"})
        untouched = len(list(trash_dir.iterdir()))
        check("错误确认文本被拒绝", st == 400 and untouched == 4,
              "status=%s 目录项=%d" % (st, untouched))
        st, ap = call("POST", "/apps/toolbox-clean/api/apply",
                      {"plan_id": prev.get("plan_id"), "token": prev["token"], "confirm": "确认删除"})
        job_id = ap.get("job_id") or ap.get("id") or ""
        job = wait_job("toolbox-clean", job_id) if st == 200 and job_id else {}
        check("正确确认后进回收站", job.get("state") == "done",
              "state=%s 目录剩余=%d" % (job.get("state"), len(list(trash_dir.iterdir()))))
        st, tr = call("GET", "/apps/toolbox-clean/api/trash")
        mine = [r for r in (tr.get("records") or []) if str(trash_dir) in r.get("src", "")]
        check("回收站有记录", len(mine) >= 3, "记录数=%d" % len(mine))
        if mine:
            st, rs = call("POST", "/apps/toolbox-clean/api/trash/restore", {"id": mine[-1]["id"]})
            check("回收站还原单条", st == 200, "status=%s" % st)

    # ============================ toolbox-bat ============================
    print("[4] toolbox-bat 体检 / 修复")
    st, d = call("POST", "/apps/toolbox-bat/api/scan", {"root": str(bat_dir)})
    codes = set()
    for f in (d.get("files") or []):
        codes.update(f.get("issues") or f.get("codes") or [])
    check("扫描出问题码", st == 200 and bool(codes), "status=%s 问题码=%s" % (st, sorted(codes)[:6]))
    st, pf = call("POST", "/apps/toolbox-bat/api/preview-fix", {"root": str(bat_dir)})
    ok = st == 200 and pf.get("token")
    check("preview-fix 出计划+令牌", bool(ok), "status=%s items=%d" % (st, len(pf.get("items") or pf.get("plan") or [])))
    if ok:
        st, fx = call("POST", "/apps/toolbox-bat/api/apply-fix", {"token": pf["token"]})
        baks = list(bat_dir.glob("*.bak_*"))
        raw = (bat_dir / "坏样本1.bat").read_bytes()
        check("修复落盘且留备份", st == 200 and baks and b"\r\n" in raw,
              "status=%s 备份=%d CRLF=%s" % (st, len(baks), b"\r\n" in raw))

    # ============================ toolbox-links ============================
    print("[5] toolbox-links 生成 / 清洗 / 导出")
    st, d = call("POST", "/apps/toolbox-links/api/gen",
                 {"keywords": "萝莉妈妈\n桌面宠物", "template": "bilibili", "encoding": "url"})
    check("gen 生成链接", st == 200 and d.get("count") == 2, "status=%s count=%s" % (st, d.get("count")))
    st, d = call("POST", "/apps/toolbox-links/api/clean",
                 {"lines": "https://a.com/x?utm_source=1\nhttps://a.com/x\nb.com/y\nnot a url"})
    check("clean 去重+剥跟踪参数", st == 200 and d.get("duplicates") == 1,
          "status=%s after=%s dup=%s" % (st, d.get("after"), d.get("duplicates")))
    st, d = call("POST", "/apps/toolbox-links/api/export",
                 {"lines": ["https://a.com/x", "https://b.com/y"], "name": "e2e", "format": "txt"})
    check("export 落盘", st == 200 and Path(d.get("path", "")).exists(), "path=%s" % d.get("path"))

    # ============================ toolbox-watch ============================
    print("[6] toolbox-watch 规则 / 检查 / 事件")
    st, d = call("POST", "/apps/toolbox-watch/api/rules/save",
                 {"rules": [{"id": "e2e-" + str(int(time.time())), "name": "E2E 监视",
                             "dir": str(gen_dir), "exts": ["mp4"], "threshold": 3,
                             "mode": "above", "action": "alert", "interval_sec": 60,
                             "enabled": True, "note": "自检"}]})
    check("rules/save 保存", st == 200, "status=%s" % st)
    st, rl = call("GET", "/apps/toolbox-watch/api/rules")
    rid = ((rl.get("rules") or [{}])[0] or {}).get("id")
    if rid:
        st, ck = call("POST", "/apps/toolbox-watch/api/check", {"id": rid})
        check("check 立即检查", st == 200 and "count" in ck,
              "status=%s count=%s state=%s" % (st, ck.get("count"), ck.get("state")))
        st, ev = call("GET", "/apps/toolbox-watch/api/events?limit=5")
        check("事件已记录", st == 200 and len(ev.get("events") or []) >= 1,
              "事件数=%d" % len(ev.get("events") or []))
        call("POST", "/apps/toolbox-watch/api/rules/save", {"rules": []})   # 清掉自检规则

    # ============================ toolbox-doctor ============================
    print("[7] toolbox-doctor 体检总览 / 导出报告")
    st, d = call("GET", "/apps/toolbox-doctor/api/overview")
    check("overview 汇总", st == 200 and d.get("ports"),
          "ports=%s risky=%s" % ((d.get("ports") or {}).get("total"), (d.get("ports") or {}).get("risky")))
    st, d = call("POST", "/apps/toolbox-doctor/api/export", {})
    check("export 生成报告", st == 200 and d.get("md") and Path(d["md"]).exists(), str(d.get("md")))

    # ---- 收尾 ----
    server.should_exit = True
    t.join(timeout=10)
    shutil.rmtree(ROOT, ignore_errors=True)

    fails = [r for r in RESULTS if not r[0]]
    print("\n" + "=" * 80)
    print("E2E 结果：%d 项，通过 %d，失败 %d" % (len(RESULTS), len(RESULTS) - len(fails), len(fails)))
    for ok, name, detail in fails:
        print("  ❌", name, detail)
    print("=" * 80)
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
