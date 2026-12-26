"""toolbox-relink · 锚点修复中心（WebLauncher 原生插件）

配合宿主的 weblauncher/anchor.py 稳定锚点与 POST /api/relocate：
- 只读体检 config.json 中的失效条目（stale / 原路径不存在）
- 一次遍历扫描根构建锚点索引，为每条失效条目给出 Top3 候选路径与置信度
- 用户勾选确认后，逐条调用宿主 /api/relocate 重绑（走宿主配置锁与审计，不直接写 config.json）
- 导出失效清单 CSV / Markdown
"""
from __future__ import annotations

import csv
import io
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))
if str(_APPS.parent) not in sys.path:
    sys.path.insert(0, str(_APPS.parent))

from _toolbox import core as tb  # noqa: E402
from fastapi import HTTPException, Request  # noqa: E402  （模块级：供路由注解解析）
from weblauncher import anchor as wa  # noqa: E402
from weblauncher import config as wc  # noqa: E402

PLUGIN = "toolbox-relink"
PLAN_KEY = "relink_last_plan"
MAX_ITEMS = 400
MAX_INDEX_SECONDS = 6.0
TOP_K = 3

META = {
    "title": "锚点修复中心",
    "description": "批量体检失效条目，按稳定锚点给出候选路径并一键重绑（走宿主 /api/relocate）",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🔗",
}


def _load_cfg() -> dict:
    try:
        return json.loads(wc.CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        raise HTTPException(500, "读取配置失败：%s" % e)


def _dead_entries(cfg: dict) -> list[dict]:
    """失效条目 = 标记了 stale，或原 exe/dir 在磁盘上已不存在。"""
    out = []
    for a in cfg.get("apps", []):
        if a.get("enabled") is False:
            continue
        target = a.get("exe") or (a.get("dir") if a.get("kind") == "folder" else "")
        if a.get("stale") or (target and not Path(target).exists()):
            out.append(a)
    return out


def _host_call(request: Request, path: str, body: dict, timeout: float = 15.0) -> tuple[int, dict]:
    """带当前登录 Cookie 调宿主本机接口，复用宿主配置锁、路径闸与审计。"""
    port = request.url.port or 8765
    url = "http://127.0.0.1:%d%s" % (port, path)
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    cookie = request.cookies.get("wl_session")
    if cookie:
        headers["Cookie"] = "wl_session=" + cookie
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", errors="replace"))
        except Exception:
            return e.code, {"detail": str(e)}
    except Exception as e:
        return 0, {"detail": "调用宿主接口失败：%s" % e}


def _confidence(score: int) -> str:
    if score >= wa.STRONG_THRESHOLD:
        return "high"
    if score >= wa.MATCH_THRESHOLD:
        return "medium"
    return "low"


def create_router():
    from fastapi import APIRouter

    router = APIRouter()

    @router.get("/overview")
    def overview():
        cfg = _load_cfg()
        apps = cfg.get("apps", [])
        dead = _dead_entries(cfg)
        roots = wc.get_scan_roots(cfg)
        by_cat = {}
        for a in dead:
            c = a.get("category") or "未分类"
            by_cat[c] = by_cat.get(c, 0) + 1
        return {
            "ok": True,
            "total": len(apps),
            "dead": len(dead),
            "stale_flag": sum(1 for a in apps if a.get("stale")),
            "with_anchor": sum(1 for a in apps if a.get("anchor")),
            "shortcuts": sum(1 for a in apps if a.get("kind") in ("lnk", "url")),
            "favorite": sum(1 for a in apps if a.get("favorite")),
            "scan_roots": roots,
            "dead_by_category": dict(sorted(by_cat.items(), key=lambda x: -x[1])),
            "dead_sample": [{"id": a.get("id"), "name": a.get("name"),
                             "exe": a.get("exe", ""), "dir": a.get("dir", ""),
                             "kind": a.get("kind", "exe"), "category": a.get("category", "")}
                            for a in dead[:12]],
        }

    @router.get("/export")
    def export_list():
        cfg = _load_cfg()
        dead = _dead_entries(cfg)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "name", "category", "kind", "old_exe", "old_dir", "anchor_stem"])
        for a in dead:
            anc = a.get("anchor") or {}
            w.writerow([a.get("id", ""), a.get("name", ""), a.get("category", ""),
                        a.get("kind", ""), a.get("exe", ""), a.get("dir", ""),
                        anc.get("stem", "")])
        md = ["# 失效条目清单", "", "共 %d 条，扫描时间 %s" % (len(dead), tb.now_str()), "",
              "| 名称 | 分类 | 原路径 | 锚点名 |", "|---|---|---|---|"]
        for a in dead:
            anc = a.get("anchor") or {}
            md.append("| %s | %s | `%s` | %s |" % (
                a.get("name", ""), a.get("category", ""),
                a.get("exe") or a.get("dir", ""), anc.get("stem", "")))
        return {"ok": True, "count": len(dead), "csv": buf.getvalue(),
                "markdown": "\n".join(md)}

    @router.post("/plan")
    def plan(body: dict, request: Request):
        tb.require_session(request)
        cfg = _load_cfg()
        roots = wc.get_scan_roots(cfg)
        dead = _dead_entries(cfg)[:MAX_ITEMS]
        t0 = time.time()
        index = wa.build_index(roots, {"max_depth": 4, "max_dirs": 4000,
                                       "time": MAX_INDEX_SECONDS})
        items = []
        for a in dead:
            old = a.get("anchor") or wa.make_anchor(a.get("exe") or a.get("dir", ""), a.get("kind"))
            old_exe, old_dir = a.get("exe") or "", a.get("dir") or ""
            scored = []
            for it in index:
                sc = wa._candidate_score(old, it["path"], it["kind"],
                                         old_exe, old_dir, it["anchor"])
                if sc >= wa.MATCH_THRESHOLD:
                    scored.append((sc, it["path"], it["kind"]))
            scored.sort(key=lambda x: (-x[0], x[1]))
            cands = [{"path": p, "kind": k, "score": sc, "confidence": _confidence(sc)}
                     for sc, p, k in scored[:TOP_K]]
            items.append({
                "id": a.get("id"), "name": a.get("name"), "category": a.get("category", ""),
                "kind": a.get("kind", "exe"), "old_exe": old_exe, "old_dir": old_dir,
                "anchor": old, "candidates": cands,
                "suggested": cands[0]["path"] if cands else "",
            })
        stats = {"dead": len(dead), "matched": sum(1 for i in items if i["candidates"]),
                 "high": sum(1 for i in items if i["candidates"] and
                             i["candidates"][0]["confidence"] == "high"),
                 "unmatched": sum(1 for i in items if not i["candidates"]),
                 "index_size": len(index), "elapsed": round(time.time() - t0, 2)}
        payload = {"generated": tb.now_str(), "roots": roots, "items": items, "stats": stats}
        token = tb.make_token(PLUGIN, {"ids": [i["id"] for i in items], "stats": stats})
        store = tb.Store(PLAN_KEY)
        store.save({"token": token, "payload": payload})
        tb.audit(PLUGIN, "plan", **stats)
        return {"ok": True, "token": token, **payload}

    @router.post("/apply")
    def apply(body: dict, request: Request):
        tb.require_session(request)
        store = tb.Store(PLAN_KEY)
        saved = store.load()
        token = str(body.get("token") or "")
        if not saved or not tb.verify_token(PLUGIN, {
                "ids": [i["id"] for i in saved.get("payload", {}).get("items", [])],
                "stats": saved.get("payload", {}).get("stats", {})}, token):
            raise HTTPException(400, "计划已过期或令牌不匹配，请重新生成计划")
        choices = body.get("choices") or {}
        if not isinstance(choices, dict) or not choices:
            raise HTTPException(400, "请至少勾选一条要重绑的条目")
        if len(choices) > MAX_ITEMS:
            raise HTTPException(400, "单次最多重绑 %d 条" % MAX_ITEMS)
        ok_items, fail_items = [], []
        for app_id, path in choices.items():
            if not path or not isinstance(path, str):
                continue
            st, res = _host_call(request, "/api/relocate",
                                 {"app_id": app_id, "path": path.strip()})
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

    return router
