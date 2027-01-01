# -*- coding: utf-8 -*-
"""toolbox-nameindex · 文件名快速索引重绑（WebLauncher 原生插件）

从 config.json 提取已绑定软件的 EXE / LNK / 目录名，只扫描用户指定的单个目录，
命中同名文件即生成高置信重绑计划；确认后逐条调用宿主 /api/relocate，
不直接写 config.json、不常驻后台扫描、不改变宿主运行逻辑。
"""
from __future__ import annotations

import csv
import io
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_APPS = _HERE.parent
for _p in (str(_HERE), str(_APPS), str(_APPS.parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _toolbox import core as tb  # noqa: E402
from fastapi import APIRouter, HTTPException, Request  # noqa: E402

import nameindex_core as indexer  # noqa: E402

PLUGIN = "toolbox-nameindex"
PLAN_KEY = "nameindex_last_plan"
INDEX_KEY = "nameindex_last_index"
MAX_ITEMS = 600

META = {
    "title": "文件名快速重绑",
    "description": "按配置里已绑定的 EXE 名字在你指定的目录建索引，秒级匹配并一键重新绑定",
    "version": "1.0.0",
    "group": "apps",
    "icon": "⚡",
}


def _load_cfg() -> dict:
    try:
        return json.loads(tb.CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        raise HTTPException(500, "读取配置失败：%s" % e)


def _host_relocate(request: Request, app_id: str, path: str) -> tuple[int, dict]:
    """带登录 Cookie 调宿主接口，复用配置锁、路径闸与审计。"""
    port = request.url.port or 8765
    url = "http://127.0.0.1:%d/api/relocate" % port
    headers = {"Content-Type": "application/json"}
    cookie = request.cookies.get("wl_session")
    if cookie:
        headers["Cookie"] = "wl_session=" + cookie
    req = urllib.request.Request(
        url, data=json.dumps({"app_id": app_id, "path": path}, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", errors="replace"))
        except Exception:
            return e.code, {"detail": str(e)}
    except Exception as e:
        return 0, {"detail": "调用宿主接口失败：%s" % e}


def create_router():
    router = APIRouter()

    @router.get("/defaults")
    def defaults():
        cfg = _load_cfg()
        dead = [a for a in cfg.get("apps", []) if indexer.is_dead(a)]
        names = indexer.collect_target_names(cfg)
        roots = cfg.get("scan_roots") or []
        return {
            "ok": True,
            "suggest_root": roots[0] if roots else str(tb.BASE_DIR),
            "scan_roots": roots,
            "dead": len(dead),
            "target_names": len(names),
            "limits": indexer.DEFAULT_LIMITS,
        }

    @router.get("/export")
    def export_list():
        """导出失效条目与待查文件名清单（CSV / Markdown）。"""
        cfg = _load_cfg()
        dead = [a for a in cfg.get("apps", []) if indexer.is_dead(a)]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "name", "category", "kind", "target_name", "old_path"])
        for a in dead:
            key, _ = indexer.target_key(a)
            w.writerow([a.get("id", ""), a.get("name", ""), a.get("category", ""),
                        a.get("kind", ""), key, a.get("exe") or a.get("dir", "")])
        md = ["# 失效条目与待查文件名", "", "共 %d 条 · %s" % (len(dead), tb.now_str()), "",
              "| 名称 | 查找文件名 | 原路径 |", "|---|---|---|"]
        for a in dead:
            key, _ = indexer.target_key(a)
            md.append("| %s | `%s` | `%s` |" % (
                a.get("name", ""), key, a.get("exe") or a.get("dir", "")))
        return {"ok": True, "count": len(dead), "csv": buf.getvalue(),
                "markdown": "\n".join(md)}

    @router.post("/plan")
    def plan(body: dict, request: Request):
        tb.require_session(request)
        cfg = _load_cfg()
        root, err = tb.check_target(body.get("root"), must_exist=True)
        if err:
            raise HTTPException(400, err)
        if not root.is_dir():
            raise HTTPException(400, "索引目录必须是文件夹：%s" % root)
        limits = dict(indexer.DEFAULT_LIMITS)
        for k, lo, hi in (("max_depth", 1, 24), ("max_dirs", 100, 80000), ("seconds", 1, 120)):
            try:
                limits[k] = max(lo, min(hi, float(body.get(k, limits[k]))))
            except (TypeError, ValueError):
                raise HTTPException(400, "参数 %s 非法" % k)

        store = tb.Store(INDEX_KEY)
        cached = store.load()
        index = None
        if body.get("use_cache") and cached.get("root") == str(root):
            index = cached.get("index")
            if not isinstance(index, dict):
                index = None
        if index is None:
            names = indexer.collect_target_names(cfg)
            index, idx_stats = indexer.build_name_index(
                str(root), set(names), max_depth=int(limits["max_depth"]),
                max_dirs=int(limits["max_dirs"]), seconds=limits["seconds"])
            store.save({"root": str(root), "generated": tb.now_str(),
                        "stats": idx_stats, "index": index})

        payload = indexer.make_plan(
            cfg, str(root), max_depth=int(limits["max_depth"]),
            max_dirs=int(limits["max_dirs"]), seconds=limits["seconds"], index=index)
        payload["generated"] = tb.now_str()
        payload["stats"]["index_truncated"] = bool(
            cached.get("stats", {}).get("truncated")) if index is not None else False
        token = tb.make_token(PLUGIN, {"root": payload["root"],
                                       "ids": [i["id"] for i in payload["items"]]})
        tb.Store(PLAN_KEY).save({"token": token, "payload": payload})
        tb.audit(PLUGIN, "plan", **payload["stats"])
        return {"ok": True, "token": token, **payload}

    @router.post("/apply")
    def apply(body: dict, request: Request):
        tb.require_session(request)
        saved = tb.Store(PLAN_KEY).load()
        token = str(body.get("token") or "")
        plan = saved.get("payload", {})
        if not saved or not tb.verify_token(PLUGIN, {
                "root": plan.get("root"), "ids": [i["id"] for i in plan.get("items", [])]}, token):
            raise HTTPException(400, "计划已过期或令牌不匹配，请重新新建索引")
        choices = body.get("choices") or {}
        if not isinstance(choices, dict) or not choices:
            raise HTTPException(400, "请至少勾选一条要重绑的条目")
        if len(choices) > MAX_ITEMS:
            raise HTTPException(400, "单次最多重绑 %d 条" % MAX_ITEMS)
        ok_items, fail_items = [], []
        for app_id, path in choices.items():
            if not path or not isinstance(path, str):
                continue
            st, res = _host_relocate(request, str(app_id), path.strip())
            if st == 200 and res.get("ok"):
                ok_items.append({"id": app_id, "path": path})
                tb.audit(PLUGIN, "relink_ok", app_id=app_id, path=path)
            else:
                fail_items.append({"id": app_id, "path": path,
                                   "detail": res.get("detail", "重绑失败")})
                tb.audit(PLUGIN, "relink_fail", app_id=app_id, path=path,
                         detail=res.get("detail", ""))
        return {"ok": True, "ok_count": len(ok_items), "fail_count": len(fail_items),
                "ok_items": ok_items, "fail_items": fail_items}

    @router.post("/clear-cache")
    def clear_cache(request: Request):
        tb.require_session(request)
        tb.Store(INDEX_KEY).save({})
        tb.Store(PLAN_KEY).save({})
        tb.audit(PLUGIN, "clear_cache")
        return {"ok": True}

    return router
