"""toolbox-rename · 批量重命名工坊（WebLauncher 原生插件）

支持正则替换 / 纯文本替换 / 前后缀 / 序号 / 大小写五种模式，先预览、再确认执行。
执行采用两阶段临时名重命名，支持撤销；不修改文件内容，不跨目录移动。

安全约束：
- 预览只读；执行必须登录 + token + 确认文本「确认重命名」；
- 冲突（目标已存在 / 计划内重名 / Windows 非法字符 / 路径过长）一律不执行；
- 每次执行写撤销记录，可逐条回滚。
"""
from __future__ import annotations

import csv
import datetime as _dt
import re
import sys
import uuid
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-rename"
REPORT_DIR = tb.DATA_DIR / "reports"
PLAN_STORE = "rename_plans"
UNDO_STORE = "rename_undo"
MAX_ITEMS = 2000
MAX_PATH = 259
INVALID_CHARS = set('<>:"/\\|?*')
RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} | {"lpt%d" % i for i in range(1, 10)}
MODES = ("regex", "replace", "prefix", "suffix", "sequence", "case")

META = {
    "title": "批量重命名工坊",
    "description": "正则/替换/前后缀/序号/大小写批量改名，冲突预检 + 令牌确认 + 两阶段执行 + 可撤销",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "✏️",
}


def _valid_name(name: str) -> str:
    """返回空串表示合法，否则返回原因。"""
    if not name or not name.strip():
        return "名称为空"
    if any(ch in INVALID_CHARS or ord(ch) < 32 for ch in name):
        return "包含 Windows 非法字符"
    if name[-1] in (" ", "."):
        return "名称以空格或点结尾"
    stem = name.split(".")[0].lower()
    if stem in RESERVED:
        return "使用了 Windows 保留名"
    if len(name) > 255:
        return "文件名超过 255 字符"
    return ""


def _list_files(root: Path, exts="", recursive: bool = False, max_files: int = MAX_ITEMS):
    if root.is_file():
        return [root], {"truncated": False}
    if recursive:
        files, _dirs, stats = tb.walk_files(root, exts=tb.parse_exts(exts) if exts else None,
                                            max_files=max_files, time_budget=25.0)
        return sorted(files), {"truncated": bool(stats.get("truncated"))}
    out = []
    try:
        for p in sorted(root.iterdir(), key=lambda x: x.name.lower()):
            if p.is_file():
                if exts and p.suffix.lower() not in tb.parse_exts(exts):
                    continue
                out.append(p)
                if len(out) >= max_files:
                    break
    except OSError:
        pass
    return out, {"truncated": len(out) >= max_files}


def _new_stem(stem: str, index: int, opts: dict) -> str:
    mode = opts.get("mode") or "replace"
    if mode == "regex":
        return re.sub(str(opts.get("pattern") or ""), str(opts.get("replacement") or ""), stem)
    if mode == "replace":
        old = str(opts.get("old") or "")
        return stem.replace(old, str(opts.get("new") or "")) if old else stem
    if mode == "prefix":
        return str(opts.get("prefix") or "") + stem
    if mode == "suffix":
        return stem + str(opts.get("suffix") or "")
    if mode == "sequence":
        start = int(opts.get("start") or 1)
        pad = max(1, min(int(opts.get("padding") or 3), 12))
        base = str(opts.get("base") or "")
        return base + str(start + index).zfill(pad)
    if mode == "case":
        how = str(opts.get("case") or "lower")
        return stem.lower() if how == "lower" else stem.upper()
    return stem


def build_preview(root: Path, opts: dict) -> dict:
    mode = str(opts.get("mode") or "replace")
    if mode not in MODES:
        raise ValueError("mode 必须是 %s 之一" % "/".join(MODES))
    files, stats = _list_files(root, str(opts.get("exts") or ""),
                               bool(opts.get("recursive")), MAX_ITEMS)
    if mode == "regex":
        pattern = str(opts.get("pattern") or "")
        if not pattern:
            raise ValueError("正则模式必须填写 pattern")
        try:
            re.compile(pattern)
        except re.error as e:
            raise ValueError("正则表达式无效：%s" % e)

    planned = []
    unchanged = 0
    invalid = 0
    for i, f in enumerate(files):
        stem, ext = f.stem, f.suffix
        new_stem = _new_stem(stem, i, opts)
        new_name = (new_stem + ext).strip()
        if new_name == f.name:
            unchanged += 1
            continue
        reason = _valid_name(new_name)
        dst = f.with_name(new_name)
        if not reason:
            if len(str(dst)) > MAX_PATH:
                reason = "完整路径超过 %d 字符" % MAX_PATH
            elif dst.exists() and str(dst) != str(f):
                reason = "目标文件已存在"
        if reason:
            invalid += 1
        planned.append({"src": str(f), "dst": str(dst), "old": f.name,
                        "new": new_name, "ok": not reason, "reason": reason})

    seen = {}
    for item in planned:
        key = item["dst"].lower()
        if key in seen:
            item["ok"] = False
            item["reason"] = "计划内目标重名"
        else:
            seen[key] = item["src"]
    return {"root": str(root), "mode": mode, "options": opts,
            "items": planned, "unchanged": unchanged, "invalid": invalid,
            "total": len(files), "truncated": stats.get("truncated", False),
            "ok_count": sum(1 for x in planned if x["ok"])}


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
        return {"plugin": PLUGIN, "version": META["version"], "modes": list(MODES),
                "max_items": MAX_ITEMS, "max_path": MAX_PATH,
                "note": "只改文件名，不改文件内容；执行前必须预览并确认"}

    @r.post("/preview")
    async def preview(request: Request):
        tb.require_session(request)
        b = await _body(request)
        root_s = str(b.get("root", "")).strip()
        if not root_s:
            raise HTTPException(400, "请填写目录绝对路径")
        root, err = tb.check_target(root_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        try:
            result = build_preview(root, b)
        except ValueError as e:
            raise HTTPException(400, str(e))
        items = [x for x in result["items"] if x["ok"]]
        token = tb.make_token(PLUGIN, items)
        store = tb.Store(PLAN_STORE)
        data = store.load()
        if not isinstance(data, dict):
            data = {}
        data[token] = {"items": items, "root": str(root), "created": tb.now_str(),
                       "applied": False}
        store.save(data)
        result["token"] = token
        result["apply_count"] = len(items)
        tb.audit(PLUGIN, "preview", root=str(root), mode=result["mode"],
                 total=result["total"], apply=len(items), invalid=result["invalid"])
        return result

    @r.post("/apply")
    async def apply(request: Request):
        tb.require_session(request)
        b = await _body(request)
        token = str(b.get("token", ""))
        if str(b.get("confirm", "")) != "确认重命名":
            raise HTTPException(400, "需输入确认文本「确认重命名」才能继续")
        store = tb.Store(PLAN_STORE)
        data = store.load()
        entry = data.get(token)
        if not entry:
            raise HTTPException(401, "计划令牌无效或已过期，请重新预览")
        if not tb.verify_token(PLUGIN, entry.get("items") or [], token):
            raise HTTPException(401, "令牌与计划内容不匹配，已拒绝执行")
        if entry.get("applied"):
            raise HTTPException(400, "该计划已执行过，请重新预览")

        items = entry.get("items") or []
        done = []
        errors = []
        temps = []
        # 第一阶段：全部改成临时名，避免交换名互相覆盖
        for item in items:
            src = Path(item["src"])
            dst = Path(item["dst"])
            if not src.exists():
                errors.append({"src": item["src"], "error": "源文件已不存在"})
                continue
            if dst.exists():
                errors.append({"src": item["src"], "error": "目标已存在，跳过"})
                continue
            tmp = src.with_name(".wlrename_%s_%s" % (uuid.uuid4().hex[:8], src.suffix))
            try:
                src.rename(tmp)
                temps.append({"item": item, "tmp": tmp})
            except OSError as e:
                errors.append({"src": item["src"], "error": "%s: %s" % (type(e).__name__, e)})
        # 第二阶段：临时名 -> 目标名
        for rec in temps:
            item, tmp = rec["item"], rec["tmp"]
            dst = Path(item["dst"])
            try:
                tmp.rename(dst)
                done.append({"src": item["src"], "dst": item["dst"]})
            except OSError as e:
                try:
                    tmp.rename(Path(item["src"]))
                except OSError:
                    pass
                errors.append({"src": item["src"], "error": "改名失败：%s" % e})

        entry["applied"] = True
        data[token] = entry
        store.save(data)
        undo = tb.Store(UNDO_STORE)
        records = undo.load().get("records", [])
        rec = {"id": _dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4],
               "ts": tb.now_str(), "root": entry.get("root", ""),
               "moves": done, "restored": False}
        records.append(rec)
        undo.save({"records": records})
        tb.audit(PLUGIN, "apply", renamed=len(done), failed=len(errors),
                 record_id=rec["id"])
        return {"ok": not errors, "record_id": rec["id"], "renamed": len(done),
                "failed": len(errors), "errors": errors[:50]}

    @r.get("/undo-list")
    def undo_list():
        records = tb.Store(UNDO_STORE).load().get("records", [])
        return {"records": [{"id": x["id"], "ts": x.get("ts"), "root": x.get("root"),
                             "moves": len(x.get("moves", [])),
                             "restored": x.get("restored", False)}
                            for x in reversed(records)]}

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
        restored = 0
        fails = []
        for m in reversed(rec.get("moves", [])):
            src, dst = Path(m["src"]), Path(m["dst"])
            if not dst.exists():
                fails.append({"path": str(dst), "error": "当前文件已不存在"})
                continue
            if src.exists():
                fails.append({"path": str(src), "error": "原位置已有同名文件"})
                continue
            try:
                dst.rename(src)
                restored += 1
            except OSError as e:
                fails.append({"path": str(dst), "error": str(e)})
        rec["restored"] = not fails
        rec["restored_at"] = tb.now_str()
        store.save(data)
        tb.audit(PLUGIN, "undo", record_id=rid, restored=restored, failed=len(fails))
        return {"ok": not fails, "restored": restored, "failed": len(fails),
                "errors": fails[:50]}

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        b = await _body(request)
        items = b.get("items") or []
        if not isinstance(items, list) or not items:
            raise HTTPException(400, "没有可导出的预览结果，请先预览")
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        target = REPORT_DIR / ("rename_preview_%s.csv" % stamp)
        with target.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["原文件名", "新文件名", "原路径", "新路径", "可执行", "原因"])
            for x in items[:MAX_ITEMS]:
                w.writerow([x.get("old"), x.get("new"), x.get("src"), x.get("dst"),
                            "是" if x.get("ok") else "否", x.get("reason", "")])
        tb.audit(PLUGIN, "export", path=str(target), count=len(items))
        return {"ok": True, "path": str(target)}

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        for n in ("a.txt", "b.txt", "c.md"):
            (p / n).write_text("x", encoding="utf-8")
        print(build_preview(p, {"mode": "prefix", "prefix": "new_"})["items"])
        print(build_preview(p, {"mode": "sequence", "base": "IMG_", "padding": 3})["items"])
