#!/usr/bin/env python3
"""WebLauncher 全功能自动化测试（真实 uvicorn + 真实插件网关 + 登录会话）。

覆盖：
  1. 首页 / 登录页 / 静态资源 / AdminLTE 资产
  2. 主 API 全部路由（含一次可回滚的单条 CRUD）
  3. 15 个插件落地页 + 插件 /api/env
  4. app-manager 插件全部业务路由（SQLite CRUD / 回收站 / 导入导出 / 审计）
  5. toolbox-logaudit 插件（分析 / 导出 / 后台作业 / 审计）
测试结束会恢复 config.json 并清理所有测试产物。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn                                  # noqa: E402
from weblauncher import auth, plugins           # noqa: E402
from weblauncher.main import create_app         # noqa: E402

PORT = 18771
BASE = f"http://127.0.0.1:{PORT}"
PASS, FAIL, SKIP = [], [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  {detail}" if detail else ""))


class Client:
    def __init__(self, token: str):
        self.token = token

    def request(self, path: str, body=None, method: str | None = None, auth_on=True):
        url = BASE + urllib.parse.quote(path, safe="/&?=%,.:")
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if auth_on:
            headers["Cookie"] = "wl_session=" + self.token
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read().decode("utf-8-sig", "replace")
                try:
                    return resp.status, json.loads(raw)
                except Exception:
                    return resp.status, raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, raw


def main() -> int:
    cfg_path = ROOT / "config.json"
    backup = Path(tempfile.mkdtemp(prefix="wl_test_")) / "config.json"
    shutil.copyfile(cfg_path, backup)
    created_ids: list[str] = []
    report_paths: list[str] = []

    plugins.refresh_plugins()
    token = auth.create_session("admin", ttl_hours=1)
    client = Client(token)
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1",
                                           port=PORT, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)

    try:
        print("\n=== 1. 页面与静态资源 ===")
        s, home = client.request("/")
        check("首页 200（AdminLTE 模板）", s == 200 and 'class="wrapper"' in str(home))
        s, txt = client.request("/", auth_on=False)
        check("未登录首页跳转登录页", s == 200 and "login-form" in str(txt))
        s, login = client.request("/login", auth_on=False)
        check("登录页 200（AdminLTE 模板）", s == 200 and "login-box" in str(login))
        for p in ["/static/app.js?v=5", "/static/wl-adminlte.css?v=1",
                  "/static/adminlte/css/adminlte.min.css",
                  "/static/adminlte/js/jquery.min.js",
                  "/static/adminlte/js/bootstrap.bundle.min.js",
                  "/static/adminlte/js/adminlte.min.js",
                  "/static/adminlte/plugins/fontawesome-free/css/all.min.css"]:
            s, _ = client.request(p)
            check("静态资源 " + p, s == 200)

        print("\n=== 2. 主 API ===")
        s, d = client.request("/api/apps")
        check("GET /api/apps", s == 200 and isinstance(d, dict) and "apps" in d,
              f"total={d.get('total') if isinstance(d, dict) else '?'}")
        s, d = client.request("/api/apps?q=" + urllib.parse.quote("不存在的应用_xyz"))
        check("GET /api/apps?q= 过滤", s == 200 and d.get("count") == 0)
        s, d = client.request("/api/me")
        check("GET /api/me", s == 200)
        s, d = client.request("/api/drives")
        check("GET /api/drives", s == 200)
        s, d = client.request("/api/logout", {}, "POST")
        check("POST /api/logout", s == 200)
        token2 = auth.create_session("admin", ttl_hours=1)
        client.token = token2
        s, d = client.request("/api/apps/___不存在___")
        check("GET /api/apps/{id} 404", s == 404)
        s, d = client.request("/api/apps/___不存在___", {"name": "x"}, "PATCH")
        check("PATCH 不存在返回 404", s == 404)
        s, d = client.request("/api/login", {"username": "admin", "password": "__wrong__"},
                              "POST", auth_on=False)
        check("错误密码返回 401", s == 401)

        # 可回滚 CRUD：用虚拟环境 python.exe 作为测试条目
        test_exe = ROOT / ".venv" / "Scripts" / "python.exe"
        if test_exe.exists():
            s, d = client.request("/api/apps", {
                "exe": str(test_exe), "name": "__WL功能测试__", "enabled": True,
            }, "POST")
            aid = (d.get("app") or {}).get("id") if isinstance(d, dict) else None
            check("POST /api/apps 新建", s == 201 and bool(aid), str(aid))
            if aid:
                created_ids.append(aid)
                s, _ = client.request(f"/api/apps/{aid}")
                check("GET /api/apps/{id}", s == 200)
                s, d = client.request(f"/api/apps/{aid}", {"name": "__WL功能测试2__",
                                                           "pinned": True}, "PATCH")
                check("PATCH /api/apps/{id}", s == 200 and d["app"]["name"] == "__WL功能测试2__")
                s, d = client.request(f"/api/apps/{aid}", None, "DELETE")
                check("DELETE /api/apps/{id}（不动磁盘）", s == 200 and d.get("deleted_files") is False)
                created_ids.remove(aid)
        else:
            SKIP.append("POST /api/apps（测试 exe 不存在）")

        print("\n=== 3. 插件网关与落地页 ===")
        s, plist = client.request("/apps")
        names = [p["name"] for p in plist] if isinstance(plist, list) else []
        check("GET /apps 插件清单", s == 200 and len(names) >= 15, f"{len(names)} 个")
        for name in names:
            s, body = client.request(f"/apps/{name}/")
            check(f"落地页 /apps/{name}/", s == 200 and "<html" in str(body).lower()[:400])
        # 各插件真实存在的只读接口（按插件源码路由清单选取）
        for name in ["app-manager", "toolbox-logaudit", "toolbox-clean", "toolbox-watch"]:
            s, d = client.request(f"/apps/{name}/api/env")
            check(f"插件 {name} /api/env", s == 200)
        check("插件 toolbox-doctor /api/overview",
              client.request("/apps/toolbox-doctor/api/overview")[0] == 200)
        check("插件 toolbox-links /api/templates",
              client.request("/apps/toolbox-links/api/templates")[0] == 200)

        print("\n=== 4. app-manager（SQLite + Vue 3） ===")
        s, d = client.request("/apps/app-manager/api/migrate", {}, "POST")
        check("POST api/migrate（幂等）", s == 200)
        s, d = client.request("/apps/app-manager/api/apps?page=1&page_size=3")
        check("GET api/apps 分页", s == 200 and len(d.get("items", [])) <= 3,
              f"total={d.get('total')}")
        s, d = client.request("/apps/app-manager/api/apps", {
            "name": "__功能测试应用__", "category": "测试", "tags": "自动化, 测试", "rating": 5,
        }, "POST")
        aid = d.get("id") if isinstance(d, dict) else None
        check("POST api/apps 新建", s == 200 and bool(aid), str(aid))
        if aid:
            check("GET api/apps/{id}", client.request(f"/apps/app-manager/api/apps/{aid}")[0] == 200)
            s, d = client.request(f"/apps/app-manager/api/apps?q={urllib.parse.quote('__功能测试应用__')}")
            check("筛选 q", s == 200 and d.get("total", 0) >= 1)
            s, d = client.request(f"/apps/app-manager/api/apps?tag={urllib.parse.quote('自动化')}")
            check("筛选 tag", s == 200 and d.get("total", 0) >= 1)
            s, d = client.request(f"/apps/app-manager/api/apps/{aid}",
                                  {"name": "__功能测试应用2__", "rating": 2}, "PATCH")
            check("PATCH api/apps/{id}", s == 200 and d.get("rating") == 2)
            s, d = client.request(f"/apps/app-manager/api/apps/{aid}/toggle",
                                  {"field": "pinned"}, "POST")
            check("POST toggle pinned", s == 200 and d.get("pinned") is True)
            s, d = client.request(f"/apps/app-manager/api/apps?pinned=1")
            check("筛选 pinned=1", s == 200 and d.get("total", 0) >= 1)
            s, d = client.request(f"/apps/app-manager/api/apps/{aid}/rate",
                                  {"rating": 4}, "POST")
            check("POST rate", s == 200 and d.get("rating") == 4)
            s, d = client.request(f"/apps/app-manager/api/apps/{aid}/launch", {}, "POST")
            check("POST launch（无效路径安全拦截）", s == 400)
            check("GET api/stats", client.request("/apps/app-manager/api/stats")[0] == 200)
            check("GET api/categories", client.request("/apps/app-manager/api/categories")[0] == 200)
            check("GET api/suggest", client.request("/apps/app-manager/api/suggest?q=__")[0] == 200)
            check("DELETE 软删除", client.request(f"/apps/app-manager/api/apps/{aid}", None, "DELETE")[0] == 200)
            s, d = client.request("/apps/app-manager/api/trash")
            check("GET api/trash", s == 200 and any(x["id"] == aid for x in d["items"]))
            check("POST 恢复", client.request(f"/apps/app-manager/api/apps/{aid}/restore", {}, "POST")[0] == 200)
            check("DELETE 彻底删除", client.request(f"/apps/app-manager/api/apps/{aid}/purge", None, "DELETE")[0] == 200)
        s, d = client.request("/apps/app-manager/api/import", {
            "apps": [{"name": "__导入测试__", "category": "测试"}]}, "POST")
        check("POST api/import", s == 200)
        s, d = client.request("/apps/app-manager/api/apps?q=" + urllib.parse.quote("__导入测试__"))
        imported = d.get("items", [])
        if imported:
            check("DELETE 清理导入条目", client.request(
                f"/apps/app-manager/api/apps/{imported[0]['id']}/purge", None, "DELETE")[0] == 200)
        check("GET api/export?fmt=json", client.request("/apps/app-manager/api/export?fmt=json")[0] == 200)
        check("GET api/export?fmt=csv", client.request("/apps/app-manager/api/export?fmt=csv")[0] == 200)
        check("GET api/audit", client.request("/apps/app-manager/api/audit?limit=20")[0] == 200)

        print("\n=== 5. toolbox-logaudit（日志分析） ===")
        log = Path(tempfile.gettempdir()) / "wl_fulltest.log"
        log.write_text(
            '127.0.0.1 - - [18/Dec/2026:11:00:01 +0800] "GET / HTTP/1.1" 200 1024 "-" "Mozilla/5.0"\n'
            '10.0.0.5 - - [18/Dec/2026:11:00:02 +0800] "GET /?id=1%20union%20select HTTP/1.1" 500 0 "-" "curl/8.0"\n',
            encoding="utf-8")
        s, d = client.request("/apps/toolbox-logaudit/api/analyze",
                              {"path": str(log), "max_lines": 100}, "POST")
        check("POST api/analyze", s == 200 and d.get("summary", {}).get("parsed") == 2,
              f"可疑={d.get('summary', {}).get('suspicious_count')}")
        check("编码攻击识别", any("注入" in x.get("reason", "") for x in d.get("suspicious", [])))
        s, d = client.request("/apps/toolbox-logaudit/api/export",
                              {"format": "md", "source": str(log)}, "POST")
        rp = d.get("path", "") if isinstance(d, dict) else ""
        if rp and Path(rp).exists():
            report_paths.append(rp)
        check("POST api/export", s == 200 and bool(rp))
        s, job = client.request("/apps/toolbox-logaudit/api/job",
                                {"path": str(log), "max_lines": 100}, "POST")
        jid = job.get("id") if isinstance(job, dict) else None
        check("POST api/job", s == 200 and bool(jid))
        if jid:
            for _ in range(30):
                time.sleep(0.15)
                _, j = client.request("/apps/toolbox-logaudit/api/job/" + jid)
                if j.get("state") in ("done", "error", "cancelled"):
                    break
            check("后台作业完成", j.get("state") == "done", j.get("state", "?"))
        check("GET api/jobs", client.request("/apps/toolbox-logaudit/api/jobs")[0] == 200)
        check("GET api/audit", client.request("/apps/toolbox-logaudit/api/audit")[0] == 200)
        log.unlink(missing_ok=True)

    finally:
        server.should_exit = True
        time.sleep(0.3)
        # 恢复配置并清理测试产物
        shutil.copyfile(backup, cfg_path)
        for aid in created_ids:  # 双保险：若删除失败，直接从配置里剔除
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                cfg["apps"] = [a for a in cfg.get("apps", []) if a.get("id") != aid]
                cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
        for p in report_paths:
            Path(p).unlink(missing_ok=True)
        state = ROOT / "data" / "toolbox" / "logaudit_state.json"
        if state.exists():
            state.unlink()
        shutil.rmtree(backup.parent, ignore_errors=True)

    print(f"\n=== 结果：通过 {len(PASS)} / 失败 {len(FAIL)} / 跳过 {len(SKIP)} ===")
    if FAIL:
        print("失败项：")
        for x in FAIL:
            print("  -", x)
    if SKIP:
        print("跳过项：", SKIP)
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
