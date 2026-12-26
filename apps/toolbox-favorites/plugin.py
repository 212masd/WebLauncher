# -*- coding: utf-8 -*-
"""toolbox-favorites · 路径收藏夹（WebLauncher 原生插件）

把从资源管理器 / 360 文件管理器复制的任意绝对路径粘贴进来，容错解析后批量收藏；
点一下即可在本机文件管理器打开目录（或启动收藏的程序），支持别名、搜索、导出/恢复。

数据存 data/toolbox/toolbox-favorites.json（原子写），所有写操作走 _toolbox 安全内核。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import uuid
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
for _p in (str(_APPS), str(_APPS.parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _toolbox import core as tb  # noqa: E402
from fastapi import APIRouter, HTTPException, Request  # noqa: E402

PLUGIN = "toolbox-favorites"
STORE = tb.Store(PLUGIN, {"items": []})
_lock = threading.Lock()
MAX_ITEMS = 1000
MAX_TEXT = 200_000

META = {
    "title": "路径收藏夹",
    "description": "粘贴任意绝对路径批量收藏常用目录与程序，点一下直接打开文件夹或启动",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "📌",
}

# 提取 Windows 绝对路径（盘符路径或 UNC 路径），自动忽略前后杂文字与分隔符
_PATH_RE = re.compile(r'(?:[A-Za-z]:[\\/][^\r\n;；,，"\'<>|*?]+|\\\\[^\r\n;；,，"\'<>|*?]+)')
_BAD_CHARS = re.compile(r'[<>|*?]')


def _ci(p: str) -> str:
    return os.path.normcase(os.path.normpath(str(p or "").rstrip("\\/"))).lower()


def _default_name(path: str) -> str:
    p = str(path).rstrip("\\/")
    name = os.path.basename(p)
    if not name:
        m = re.match(r"^([A-Za-z]:)", p)
        return (m.group(1) + "\\") if m else p
    return name


def _parse_paths(text: str) -> list[str]:
    """容错解析粘贴文本：支持多行、逗号/分号/中文标点分隔、引号包裹、盘符/UNC 路径。"""
    raw = str(text or "")[:MAX_TEXT]
    if not raw.strip():
        return []
    found, seen = [], set()
    for m in _PATH_RE.finditer(raw):
        p = m.group(0).strip().strip('"').strip("'").rstrip(" ,;，；\t")
        p = _BAD_CHARS.sub("", p)
        if not p or "\\" not in p and "/" not in p:
            continue
        try:
            p = os.path.normpath(p.replace("/", "\\"))
        except Exception:
            continue
        if not os.path.isabs(p) or len(p) <= 3:
            continue
        key = _ci(p)
        if key in seen:
            continue
        seen.add(key)
        found.append(p)
        if len(found) >= MAX_ITEMS:
            break
    return found


def _decorate(item: dict, existing: set[str] | None = None) -> dict:
    p = str(item.get("path") or "")
    exists = os.path.exists(p)
    return {
        "id": item.get("id", ""),
        "name": item.get("name") or _default_name(p),
        "path": p,
        "kind": item.get("kind") or ("dir" if os.path.isdir(p) else "file"),
        "exists": exists,
        "duplicate": bool(existing and _ci(p) in existing),
        "created": item.get("created", ""),
        "last_used": item.get("last_used", ""),
        "uses": int(item.get("uses") or 0),
    }


async def _body(request: Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _find(items: list[dict], item_id: str) -> dict | None:
    return next((x for x in items if x.get("id") == item_id), None)


def _open_target(item: dict, action: str) -> tuple[bool, str]:
    """打开文件管理器目录（默认），或启动收藏的可执行文件。"""
    p = str(item.get("path") or "")
    if not p or not os.path.exists(p):
        return False, "路径已不存在：%s" % p
    is_dir = os.path.isdir(p)
    if action == "auto" and not is_dir:
        ext = os.path.splitext(p)[1].lower()
        if ext in (".exe", ".lnk", ".url"):
            if tb.is_dangerous(Path(p)):
                return False, "安全拦截：系统关键目录中的程序不允许启动"
            if os.name == "nt":
                flags = 0x00000008 | 0x00000200
                subprocess.Popen([p], cwd=os.path.dirname(p), creationflags=flags,
                                 close_fds=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(["xdg-open", p], close_fds=True)
            return True, "已启动「%s」" % item.get("name", p)
    if os.name == "nt":
        if not is_dir:
            subprocess.Popen(["explorer", "/select,", p], close_fds=True)
            return True, "已在文件管理器中定位「%s」" % item.get("name", p)
        os.startfile(p)  # noqa
    else:
        subprocess.Popen(["xdg-open", p if is_dir else os.path.dirname(p)], close_fds=True)
    return True, "已在文件管理器中打开「%s」" % (p if is_dir else os.path.dirname(p))


router = APIRouter()


@router.get("/overview")
def overview(request: Request):
    tb.require_session(request)
    with _lock:
        data = STORE.load()
    items = [_decorate(x) for x in data.get("items", [])]
    items.sort(key=lambda x: (not x["exists"], x["name"].lower()))
    return {
        "items": items,
        "total": len(items),
        "dirs": sum(1 for x in items if x["kind"] == "dir"),
        "files": sum(1 for x in items if x["kind"] == "file"),
        "broken": sum(1 for x in items if not x["exists"]),
    }


@router.post("/preview")
async def preview(request: Request):
    tb.require_session(request)
    body = await _body(request)
    paths = _parse_paths(body.get("text", ""))
    with _lock:
        existing = {_ci(x.get("path")) for x in STORE.load().get("items", [])}
    rows = [_decorate({"path": p}, existing) for p in paths]
    return {
        "rows": rows,
        "count": len(rows),
        "new": sum(1 for r in rows if not r["duplicate"]),
        "missing": sum(1 for r in rows if not r["exists"]),
    }


@router.post("/import")
async def import_paths(request: Request):
    tb.require_session(request)
    body = await _body(request)
    rows = body.get("rows")
    if isinstance(rows, list):
        paths = []
        names = {}
        for r in rows[:MAX_ITEMS]:
            if not isinstance(r, dict):
                continue
            p = os.path.normpath(str(r.get("path") or "").replace("/", "\\"))
            if p and os.path.isabs(p):
                paths.append(p)
                if r.get("name"):
                    names[_ci(p)] = str(r["name"]).strip()[:120]
    else:
        paths = _parse_paths(body.get("text", ""))
        names = {}
    added, dup = [], 0
    with _lock:
        data = STORE.load()
        items = data.get("items", [])
        seen = {_ci(x.get("path")) for x in items}
        for p in paths:
            key = _ci(p)
            if key in seen or len(items) >= MAX_ITEMS:
                dup += 1
                continue
            rec = {
                "id": uuid.uuid4().hex[:10],
                "path": p,
                "name": names.get(key) or _default_name(p),
                "kind": "dir" if os.path.isdir(p) else "file",
                "created": tb.now_str(),
                "last_used": "",
                "uses": 0,
            }
            items.append(rec)
            seen.add(key)
            added.append(rec)
        data["items"] = items
        STORE.save(data)
    tb.audit(PLUGIN, "import", added=len(added), duplicate=dup, paths=[x["path"] for x in added])
    return {"ok": True, "added": len(added), "duplicate": dup, "items": added}


@router.post("/add")
async def add_one(request: Request):
    tb.require_session(request)
    body = await _body(request)
    p = str(body.get("path") or "").strip().strip('"').strip("'")
    if not p or not os.path.isabs(p):
        raise HTTPException(400, "请填写绝对路径")
    p = os.path.normpath(p.replace("/", "\\"))
    if not os.path.exists(p):
        raise HTTPException(400, "路径不存在：%s" % p)
    with _lock:
        data = STORE.load()
        items = data.get("items", [])
        if any(_ci(x.get("path")) == _ci(p) for x in items):
            raise HTTPException(409, "该路径已在收藏夹中")
        if len(items) >= MAX_ITEMS:
            raise HTTPException(400, "收藏夹已达上限 %d 条" % MAX_ITEMS)
        rec = {
            "id": uuid.uuid4().hex[:10],
            "path": p,
            "name": str(body.get("name") or "").strip()[:120] or _default_name(p),
            "kind": "dir" if os.path.isdir(p) else "file",
            "created": tb.now_str(),
            "last_used": "",
            "uses": 0,
        }
        items.append(rec)
        data["items"] = items
        STORE.save(data)
    tb.audit(PLUGIN, "add", path=p, name=rec["name"])
    return {"ok": True, "item": rec}


@router.post("/open")
async def open_item(request: Request):
    tb.require_session(request)
    body = await _body(request)
    item_id = str(body.get("id") or "")
    action = str(body.get("action") or "auto")
    if action not in ("auto", "folder", "launch"):
        raise HTTPException(400, "未知操作：%s" % action)
    with _lock:
        data = STORE.load()
        item = _find(data.get("items", []), item_id)
        if not item:
            raise HTTPException(404, "收藏项不存在")
        ok, msg = _open_target(item, action)
        if ok:
            item["last_used"] = tb.now_str()
            item["uses"] = int(item.get("uses") or 0) + 1
            STORE.save(data)
    if not ok:
        raise HTTPException(400, msg)
    tb.audit(PLUGIN, "open", path=item["path"], mode=action)
    return {"ok": True, "message": msg}


@router.post("/rename")
async def rename_item(request: Request):
    tb.require_session(request)
    body = await _body(request)
    name = str(body.get("name") or "").strip()[:120]
    if not name:
        raise HTTPException(400, "名称不能为空")
    with _lock:
        data = STORE.load()
        item = _find(data.get("items", []), str(body.get("id") or ""))
        if not item:
            raise HTTPException(404, "收藏项不存在")
        item["name"] = name
        STORE.save(data)
    tb.audit(PLUGIN, "rename", id=item["id"], name=name)
    return {"ok": True, "item": item}


@router.post("/delete")
async def delete_item(request: Request):
    tb.require_session(request)
    body = await _body(request)
    with _lock:
        data = STORE.load()
        items = data.get("items", [])
        item = _find(items, str(body.get("id") or ""))
        if not item:
            raise HTTPException(404, "收藏项不存在")
        data["items"] = [x for x in items if x.get("id") != item["id"]]
        STORE.save(data)
    tb.audit(PLUGIN, "delete", path=item["path"])
    return {"ok": True, "removed": item["id"], "deleted_files": False,
            "message": "已从收藏夹移除，磁盘文件未做任何改动"}


@router.post("/export")
async def export_items(request: Request):
    tb.require_session(request)
    with _lock:
        data = STORE.load()
    return {"ok": True, "json_text": json_dumps(data.get("items", []))}


@router.post("/import-json")
async def import_json(request: Request):
    tb.require_session(request)
    body = await _body(request)
    try:
        items = json.loads(str(body.get("json_text") or ""))
    except Exception as e:
        raise HTTPException(400, "JSON 解析失败：%s" % e)
    if not isinstance(items, list):
        raise HTTPException(400, "JSON 顶层应为数组")
    added, dup = [], 0
    with _lock:
        data = STORE.load()
        cur = data.get("items", [])
        seen = {_ci(x.get("path")) for x in cur}
        for raw in items[:MAX_ITEMS]:
            if not isinstance(raw, dict):
                continue
            p = str(raw.get("path") or "").strip().replace("/", "\\")
            if not p or not os.path.isabs(p):
                continue
            p = os.path.normpath(p)
            if _ci(p) in seen or len(cur) >= MAX_ITEMS:
                dup += 1
                continue
            rec = {
                "id": uuid.uuid4().hex[:10],
                "path": p,
                "name": str(raw.get("name") or "").strip()[:120] or _default_name(p),
                "kind": "dir" if os.path.isdir(p) else "file",
                "created": tb.now_str(),
                "last_used": "",
                "uses": 0,
            }
            cur.append(rec)
            seen.add(_ci(p))
            added.append(rec)
        data["items"] = cur
        STORE.save(data)
    tb.audit(PLUGIN, "import_json", added=len(added), duplicate=dup)
    return {"ok": True, "added": len(added), "duplicate": dup}


def json_dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def create_router() -> APIRouter:
    return router
