"""toolbox-dupes · 重复文件猎手（WebLauncher 原生插件）

先按文件大小分组，再算「首段哈希」和「完整 SHA-256」确认重复，最后把多余副本
移入工具箱回收站（可原样撤销），保留副本由用户选择策略决定。

安全约束：
- 只读扫描；写操作走 preview -> token -> apply，且必须登录 + 输入确认文本；
- 永不删除保留副本；不覆盖任何文件；所有动作落审计。
"""
from __future__ import annotations

import csv
import datetime as _dt
import hashlib
import sys
from collections import defaultdict
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-dupes"
REPORT_DIR = tb.DATA_DIR / "reports"
SCAN_STORE = "dupes_last_scan"
PLAN_STORE = "dupes_plans"
UNDO_STORE = "dupes_undo"
MAX_GROUPS = 500
MAX_FILES_PER_GROUP = 200
MAX_PLAN_ITEMS = 2000

META = {
    "title": "重复文件猎手",
    "description": "大小预筛 + 首段哈希 + 完整 SHA-256 确认重复；多余副本进回收站，可撤销、全程审计",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🧬",
}


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _fmt_time(ts: float) -> str:
    try:
        return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError):
        return ""


def hash_file(path: Path, limit: int = 0) -> str:
    """流式 SHA-256；limit>0 时只读前 limit 字节（首段哈希）。失败返回空串。"""
    h = hashlib.sha256()
    read = 0
    try:
        with path.open("rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                if limit and read + len(chunk) > limit:
                    h.update(chunk[: limit - read])
                    break
                h.update(chunk)
                read += len(chunk)
                if limit and read >= limit:
                    break
    except OSError:
        return ""
    return h.hexdigest()


def scan_root(root: Path, min_size: int = 1024, max_files: int = 200000,
              partial_kb: int = 64, max_hash_mb: int = 1024) -> dict:
    """扫描目录并返回重复组。"""
    min_size = max(0, int(min_size or 0))
    partial_bytes = max(1, int(partial_kb or 64)) * 1024
    max_hash_bytes = max(1, int(max_hash_mb or 1024)) * 1024 * 1024
    files, _dirs, stats = tb.walk_files(root, max_files=max_files, time_budget=30.0)

    by_size = defaultdict(list)
    for f in files:
        try:
            st = f.stat()
        except OSError:
            continue
        if st.st_size >= min_size:
            by_size[st.st_size].append((f, st))

    groups = []
    candidate_groups = 0
    hashed_files = 0
    for size, items in by_size.items():
        if len(items) < 2:
            continue
        candidate_groups += 1
        by_partial = defaultdict(list)
        for f, st in items:
            hashed_files += 1
            ph = hash_file(f, limit=partial_bytes)
            if ph:
                by_partial[ph].append((f, st))
        for ph, sub in by_partial.items():
            if len(sub) < 2:
                continue
            if size <= max_hash_bytes:
                by_full = defaultdict(list)
                for f, st in sub:
                    hashed_files += 1
                    fh = hash_file(f)
                    if fh:
                        by_full[fh].append((f, st))
                for fh, sub2 in by_full.items():
                    if len(sub2) > 1:
                        groups.append(_group(size, fh, sub2, False))
            else:
                groups.append(_group(size, ph, sub, True))

    groups.sort(key=lambda g: (-g["wasted"], g["size"], g["hash"]))
    total_wasted = sum(g["wasted"] for g in groups)
    return {
        "root": str(root),
        "summary": {
            "scanned_files": len(files),
            "candidate_groups": candidate_groups,
            "dup_groups": len(groups),
            "dup_files": sum(g["count"] - 1 for g in groups),
            "wasted": total_wasted,
            "wasted_human": tb.human_size(total_wasted),
            "hashed": hashed_files,
            "truncated": bool(stats.get("truncated")),
            "elapsed": stats.get("elapsed", 0),
        },
        "groups": groups[:MAX_GROUPS],
        "generated": tb.now_str(),
    }


def _group(size: int, digest: str, items, partial_only: bool) -> dict:
    rows = []
    for f, st in items[:MAX_FILES_PER_GROUP]:
        rows.append({"path": str(f), "mtime": _fmt_time(st.st_mtime),
                     "mtime_ts": st.st_mtime, "size": st.st_size})
    rows.sort(key=lambda r: r["path"])
    return {
        "size": size,
        "size_human": tb.human_size(size),
        "hash": digest,
        "partial_only": bool(partial_only),
        "count": len(items),
        "wasted": size * (len(items) - 1),
        "wasted_human": tb.human_size(size * (len(items) - 1)),
        "files": rows,
    }


def build_plan(groups, keep: str = "oldest") -> list:
    """按保留策略为每个重复组生成「多余副本」清单。"""
    keep = keep if keep in ("oldest", "newest", "shortest", "first") else "oldest"
    plan = []
    for g in groups:
        rows = list(g.get("files") or [])
        if len(rows) < 2:
            continue
        if keep == "newest":
            keeper = max(rows, key=lambda r: (r.get("mtime_ts") or 0, r["path"]))
        elif keep == "shortest":
            keeper = min(rows, key=lambda r: (len(r["path"]), r["path"]))
        elif keep == "first":
            keeper = min(rows, key=lambda r: r["path"])
        else:
            keeper = min(rows, key=lambda r: (r.get("mtime_ts") or 0, r["path"]))
        for r in rows:
            if r["path"] == keeper["path"]:
                continue
            plan.append({"src": r["path"], "keep": keeper["path"],
                         "size": r["size"], "hash": g["hash"]})
            if len(plan) >= MAX_PLAN_ITEMS:
                return plan
    return plan


def create_router():
    from fastapi import APIRouter, HTTPException

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @r.get("/env")
    def env():
        return {"plugin": PLUGIN, "version": META["version"],
                "data_dir": str(tb.DATA_DIR), "report_dir": str(REPORT_DIR),
                "max_groups": MAX_GROUPS, "max_plan_items": MAX_PLAN_ITEMS,
                "note": "写操作只把多余副本移入回收站，保留副本永不改动"}

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        root_s = str(b.get("root", "")).strip()
        if not root_s:
            raise HTTPException(400, "请填写要扫描的目录绝对路径")
        root, err = tb.check_target(root_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        if not root.is_dir():
            raise HTTPException(400, "请选择一个目录，而不是文件")
        result = scan_root(root, b.get("min_size", 1024),
                           b.get("max_files", 200000), b.get("partial_kb", 64),
                           b.get("max_hash_mb", 1024))
        tb.Store(SCAN_STORE).save(result)
        tb.audit(PLUGIN, "scan", root=str(root),
                 groups=result["summary"]["dup_groups"],
                 wasted=result["summary"]["wasted"])
        return result

    @r.post("/plan")
    async def plan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        cache = tb.Store(SCAN_STORE).load()
        if not cache or not cache.get("groups"):
            raise HTTPException(400, "还没有扫描结果，请先扫描")
        keep = str(b.get("keep", "oldest"))
        items = build_plan(cache.get("groups") or [], keep)
        if not items:
            raise HTTPException(400, "没有可隔离的多余副本")
        token = tb.make_token(PLUGIN, items)
        store = tb.Store(PLAN_STORE)
        data = store.load()
        if not isinstance(data, dict):
            data = {}
        data[token] = {"items": items, "keep": keep, "root": cache.get("root", ""),
                       "created": tb.now_str(), "applied": False}
        store.save(data)
        tb.audit(PLUGIN, "plan", keep=keep, items=len(items), token_prefix=token[:8])
        return {"token": token, "keep": keep, "count": len(items),
                "total_size": sum(x["size"] for x in items),
                "total_human": tb.human_size(sum(x["size"] for x in items)),
                "items": items}

    @r.post("/apply")
    async def apply(request: Request):
        tb.require_session(request)
        b = await _body(request)
        token = str(b.get("token", ""))
        confirm = str(b.get("confirm", ""))
        if confirm != "确认隔离重复文件":
            raise HTTPException(400, "需输入确认文本「确认隔离重复文件」才能继续")
        store = tb.Store(PLAN_STORE)
        data = store.load()
        entry = data.get(token)
        if not entry:
            raise HTTPException(401, "计划令牌无效或已过期，请重新生成预览")
        if not tb.verify_token(PLUGIN, entry.get("items") or [], token):
            raise HTTPException(401, "令牌与计划内容不匹配，已拒绝执行")
        if entry.get("applied"):
            raise HTTPException(400, "该计划已执行过，请重新生成预览")

        moves = []
        errors = []
        for item in entry["items"]:
            src = Path(item["src"])
            if not src.exists() or not src.is_file():
                errors.append({"path": item["src"], "error": "文件已不存在"})
                continue
            try:
                if src.stat().st_size != item["size"]:
                    errors.append({"path": item["src"], "error": "文件大小已变化，跳过"})
                    continue
                rec = tb.trash_move(src, PLUGIN, note="重复文件，保留 %s" % item["keep"])
                moves.append({"src": item["src"], "trash_id": rec["id"],
                              "keep": item["keep"]})
            except Exception as e:  # noqa: BLE001
                errors.append({"path": item["src"], "error": "%s: %s" % (type(e).__name__, e)})

        entry["applied"] = True
        data[token] = entry
        store.save(data)

        undo = tb.Store(UNDO_STORE)
        records = undo.load().get("records", [])
        rec = {"id": _dt.datetime.now().strftime("%Y%m%d_%H%M%S"), "ts": tb.now_str(),
               "root": entry.get("root", ""), "moves": moves, "restored": False}
        records.append(rec)
        undo.save({"records": records})
        tb.audit(PLUGIN, "apply", moved=len(moves), failed=len(errors),
                 record_id=rec["id"])
        return {"ok": not errors, "record_id": rec["id"], "moved": len(moves),
                "failed": len(errors), "errors": errors[:50]}

    @r.get("/undo-list")
    def undo_list():
        records = tb.Store(UNDO_STORE).load().get("records", [])
        out = [{"id": x["id"], "ts": x.get("ts"), "root": x.get("root"),
                "moves": len(x.get("moves", [])), "restored": x.get("restored", False)}
               for x in reversed(records)]
        return {"records": out}

    @r.post("/undo")
    async def undo(request: Request):
        tb.require_session(request)
        b = await _body(request)
        rid = str(b.get("record_id", ""))
        store = tb.Store(UNDO_STORE)
        data = store.load()
        records = data.get("records", [])
        rec = next((x for x in records if x["id"] == rid), None)
        if not rec:
            raise HTTPException(404, "撤销记录不存在")
        if rec.get("restored"):
            raise HTTPException(400, "该记录已撤销过")
        ok_count = 0
        fails = []
        for m in rec.get("moves", []):
            ok, msg = tb.trash_restore(m["trash_id"])
            if ok:
                ok_count += 1
            else:
                fails.append({"path": m["src"], "error": msg})
        rec["restored"] = ok_count == len(rec.get("moves", []))
        rec["restored_at"] = tb.now_str()
        store.save(data)
        tb.audit(PLUGIN, "undo", record_id=rid, restored=ok_count, failed=len(fails))
        return {"ok": not fails, "restored": ok_count, "failed": len(fails),
                "errors": fails[:50]}

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        cache = tb.Store(SCAN_STORE).load()
        if not cache or not cache.get("groups"):
            raise HTTPException(400, "还没有可导出的扫描结果，请先扫描")
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        md_path = REPORT_DIR / ("dupes_%s.md" % stamp)
        csv_path = REPORT_DIR / ("dupes_%s.csv" % stamp)
        s = cache.get("summary", {})
        lines = ["# 重复文件报告", "", "- 生成时间：%s" % cache.get("generated", ""),
                 "- 扫描目录：`%s`" % cache.get("root", ""),
                 "- 重复组：%d，多余副本：%d，可回收：%s" % (
                     s.get("dup_groups", 0), s.get("dup_files", 0), s.get("wasted_human", "0 B")),
                 "", "| 组 | 大小 | 数量 | 可回收 | 文件 |", "| ---: | ---: | ---: | ---: | --- |"]
        for i, g in enumerate(cache.get("groups", []), 1):
            lines.append("| %d | %s | %d | %s | %s |" % (
                i, g["size_human"], g["count"], g["wasted_human"],
                "<br>".join("`%s`" % x["path"] for x in g["files"])))
        lines += ["", "---", "", "由 WebLauncher · 重复文件猎手生成（只读报告）", ""]
        md_path.write_text("\n".join(lines), encoding="utf-8")
        with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["组", "SHA256", "大小", "可回收", "文件路径", "修改时间"])
            for i, g in enumerate(cache.get("groups", []), 1):
                for x in g["files"]:
                    w.writerow([i, g["hash"], g["size"], g["wasted"], x["path"], x["mtime"]])
        tb.audit(PLUGIN, "export", md=str(md_path), csv=str(csv_path))
        return {"ok": True, "md": str(md_path), "csv": str(csv_path)}

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        (p / "a.txt").write_bytes(b"same-content" * 100)
        (p / "b.txt").write_bytes(b"same-content" * 100)
        (p / "c.txt").write_bytes(b"other" * 100)
        res = scan_root(p, min_size=1)
        print(res["summary"])
        print(build_plan(res["groups"], "oldest"))
