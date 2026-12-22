"""toolbox-notes · 便签板（WebLauncher 原生插件）

基于 data/toolbox/notes_data.json 的轻量便签：标题、正文、颜色、置顶、搜索、导出 Markdown。
所有读写都需要登录态；不读写工作区文件。
"""
from __future__ import annotations

import datetime as _dt
import json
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

PLUGIN = "toolbox-notes"
STORE = "notes_data"
REPORT_DIR = tb.DATA_DIR / "reports"
COLORS = ("indigo", "green", "amber", "red", "cyan")
MAX_TITLE = 200
MAX_BODY = 100000

META = {
    "title": "便签板",
    "description": "轻量便签：标题/正文/颜色/置顶/搜索，数据存 data/toolbox，导出 Markdown；需登录",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "📝",
}


def _store() -> tb.Store:
    return tb.Store(STORE, default={"notes": []})


def _load() -> list:
    data = _store().load()
    notes = data.get("notes") if isinstance(data, dict) else None
    return notes if isinstance(notes, list) else []


def _save(notes: list) -> None:
    _store().save({"notes": notes})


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
                "colors": list(COLORS), "report_dir": str(REPORT_DIR),
                "note": "数据保存在 data/toolbox/notes_data.json；需登录访问"}

    @r.get("/notes")
    def list_notes(request: Request):
        tb.require_session(request)
        notes = _load()
        notes.sort(key=lambda n: n.get("updated", ""), reverse=True)
        notes.sort(key=lambda n: not n.get("pinned", False))
        return {"notes": notes, "count": len(notes)}

    @r.post("/save")
    async def save(request: Request):
        tb.require_session(request)
        b = await _body(request)
        title = str(b.get("title") or "").strip()
        body = str(b.get("body") or "")
        if not title and not body.strip():
            raise HTTPException(400, "标题和正文不能同时为空")
        if len(title) > MAX_TITLE:
            raise HTTPException(400, "标题过长（上限 %d 字符）" % MAX_TITLE)
        if len(body) > MAX_BODY:
            raise HTTPException(400, "正文过长（上限 %d 字符）" % MAX_BODY)
        color = str(b.get("color") or "indigo")
        if color not in COLORS:
            color = "indigo"
        notes = _load()
        now = tb.now_str()
        note_id = str(b.get("id") or "").strip()
        if note_id:
            note = next((n for n in notes if n.get("id") == note_id), None)
            if not note:
                raise HTTPException(404, "便签不存在")
            note.update({"title": title or "无标题", "body": body, "color": color,
                         "pinned": bool(b.get("pinned", note.get("pinned", False))),
                         "updated": now})
        else:
            note = {"id": uuid.uuid4().hex[:12], "title": title or "无标题",
                    "body": body, "color": color,
                    "pinned": bool(b.get("pinned", False)),
                    "created": now, "updated": now}
            notes.append(note)
        _save(notes)
        tb.audit(PLUGIN, "save", id=note["id"], chars=len(body), pinned=note["pinned"])
        return {"ok": True, "note": note, "count": len(notes)}

    @r.post("/delete")
    async def delete(request: Request):
        tb.require_session(request)
        b = await _body(request)
        note_id = str(b.get("id") or "")
        notes = _load()
        target = next((n for n in notes if n.get("id") == note_id), None)
        if not target:
            raise HTTPException(404, "便签不存在")
        _save([n for n in notes if n.get("id") != note_id])
        tb.audit(PLUGIN, "delete", id=note_id)
        return {"ok": True, "id": note_id, "count": len(notes) - 1}

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        b = await _body(request)
        notes = _load()
        if not notes:
            raise HTTPException(400, "还没有便签可导出")
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        fmt = str(b.get("format") or "md").lower()
        if fmt == "json":
            target = REPORT_DIR / ("notes_%s.json" % stamp)
            target.write_text(json.dumps({"notes": notes}, ensure_ascii=False, indent=2),
                              encoding="utf-8")
        else:
            target = REPORT_DIR / ("notes_%s.md" % stamp)
            lines = ["# 便签导出", "", "- 导出时间：%s" % tb.now_str(),
                     "- 数量：%d" % len(notes), ""]
            for n in notes:
                lines += ["## %s%s" % ("📌 " if n.get("pinned") else "", n.get("title", "无标题")),
                          "", "> 更新于 %s" % n.get("updated", ""), "",
                          n.get("body", ""), "", "---", ""]
            target.write_text("\n".join(lines), encoding="utf-8")
        tb.audit(PLUGIN, "export", path=str(target), format=fmt, count=len(notes))
        return {"ok": True, "path": str(target), "format": fmt}

    return r


if __name__ == "__main__":
    import tempfile
    print("notes plugin ok")
