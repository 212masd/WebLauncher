"""toolbox-notes · 便签板 + 轻代码编辑器（WebLauncher 原生插件）

两个模式共用本插件：
  1. 便签板：基于 data/toolbox/notes_data.json 的轻量便签（保留全部原有接口与行为）
  2. 轻代码编辑器：VS Code 简化版 —— 工作区目录树、多标签、MD/TS/JS/JSON/PY 等文本代码文件、
     行号、查找、Markdown 预览、新建/重命名/回收站删除、覆盖前备份与审计

安全：所有编辑器文件操作限制在显式允许的工作区根目录内（默认指向项目源码/文档目录），
只处理纯文本/代码扩展名，写操作一律 require_session + audit。
"""
from __future__ import annotations

import datetime as _dt
import json
import os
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
EDITOR_STORE = "editor_data"
REPORT_DIR = tb.DATA_DIR / "reports"
BACKUP_DIR = tb.DATA_DIR / "_editor_backups"
WORKSPACE_DIR = tb.DATA_DIR / "editor-workspace"
COLORS = ("indigo", "green", "amber", "red", "cyan")
MAX_TITLE = 200
MAX_BODY = 100000

# ---------------- 编辑器安全白名单 ----------------
EDIT_EXTENSIONS = {
    ".md", ".markdown", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".json", ".txt", ".py", ".css", ".scss", ".less", ".html", ".htm",
    ".xml", ".yml", ".yaml", ".ini", ".cfg", ".toml", ".sql", ".sh",
    ".bat", ".ps1", ".log", ".csv", ".gitignore", ".env.example",
}
DEFAULT_ROOTS = [
    str(tb.BASE_DIR / "docs"),
    str(tb.BASE_DIR / "frontend"),
    str(tb.BASE_DIR / "weblauncher"),
    str(tb.BASE_DIR / "tools"),
    str(tb.BASE_DIR / "apps"),
    str(WORKSPACE_DIR),
]
MAX_FILE_BYTES = 512 * 1024          # 单文件最大 512 KB
MAX_TREE_ITEMS = 400                 # 单目录最多列出 400 项
MAX_SEARCH_FILES = 300               # 全文搜索最多扫描 300 个文件
MAX_SEARCH_HITS = 200                # 全文搜索最多返回 200 条
EDITOR_VERSION = "1.0.0"

META = {
    "title": "便签板 · 轻代码编辑器",
    "description": "便签 + VS Code 简化版：目录树浏览并编辑 MD/TS/JS/JSON/PY 等文本文件；需登录",
    "version": "2.0.0",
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


# ---------------- 编辑器路径与存储 ----------------
def _editor_data() -> dict:
    data = tb.Store(EDITOR_STORE, default={"roots": []}).load()
    return data if isinstance(data, dict) else {"roots": []}


def _editor_roots() -> list[Path]:
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    custom = [str(x) for x in (_editor_data().get("roots") or []) if isinstance(x, str)]
    seen, out = set(), []
    for r in DEFAULT_ROOTS + custom:
        p = tb.norm_path(r)
        k = os.path.normcase(str(p))
        if k not in seen:
            seen.add(k)
            out.append(p)   # 保留原始大小写，展示路径更友好
    return out


def _inside_roots_ci(path: Path) -> bool:
    p = os.path.normcase(os.path.realpath(str(path)))
    return any(p == os.path.normcase(os.path.realpath(str(r))) or
               p.startswith(os.path.normcase(os.path.realpath(str(r))).rstrip("\\/") + os.sep)
               for r in _editor_roots())


def _safe_dir(path: str, require_root: bool = False) -> Path:
    """把目录限制在允许的工作区根内（含根本身）。"""
    if not path:
        roots = _editor_roots()
        return roots[0] if roots else WORKSPACE_DIR
    p = tb.norm_path(path)
    if not p.is_absolute():
        raise ValueError("请使用绝对路径")
    if not _inside_roots_ci(p):
        raise PermissionError("安全拦截：目录不在编辑器允许的工作区根目录内")
    if not p.is_dir():
        raise FileNotFoundError("目录不存在：%s" % p)
    return p


def _ext_of(name: str) -> str:
    low = str(name).lower()
    if low in (".gitignore", ".env.example"):
        return low
    return Path(low).suffix


def _safe_file(path: str, must_exist: bool = True) -> Path:
    if not path:
        raise ValueError("文件路径不能为空")
    p = tb.norm_path(path)
    if not p.is_absolute():
        raise ValueError("请使用绝对路径")
    if not _inside_roots_ci(p):
        raise PermissionError("安全拦截：路径不在编辑器允许的工作区根目录内")
    if _ext_of(p.name) not in EDIT_EXTENSIONS:
        raise ValueError("只支持文本/代码文件（.md/.ts/.js/.json/.py/.txt/.html/.css 等）")
    if must_exist and not p.is_file():
        raise FileNotFoundError("文件不存在：%s" % p)
    return p


def _rel(path: Path) -> str:
    for r in _editor_roots():
        try:
            return str(path.relative_to(r)).replace("\\", "/")
        except ValueError:
            continue
    return path.name


def _file_meta(p: Path) -> dict:
    try:
        st = p.stat()
        return {"name": p.name, "path": str(p), "ext": _ext_of(p.name),
                "size": st.st_size, "mtime": int(st.st_mtime * 1000), "rel": _rel(p)}
    except OSError:
        return {"name": p.name, "path": str(p), "ext": _ext_of(p.name),
                "size": 0, "mtime": 0, "rel": _rel(p)}


def _list_dir(p: Path) -> dict:
    dirs, files = [], []
    try:
        with os.scandir(p) as it:
            for e in it:
                low = e.name.lower()
                if low in tb.SKIP_DIRS or low in ("node_modules", ".git", ".venv", "dist", "build"):
                    continue
                if e.name.startswith("$") or e.name.endswith(".bak"):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        if len(dirs) < MAX_TREE_ITEMS:
                            dirs.append({"name": e.name, "path": e.path})
                    elif e.is_file(follow_symlinks=False) and _ext_of(e.name) in EDIT_EXTENSIONS:
                        if len(files) < MAX_TREE_ITEMS:
                            files.append(_file_meta(Path(e.path)))
                except OSError:
                    continue
    except OSError:
        pass
    dirs.sort(key=lambda x: x["name"].lower())
    files.sort(key=lambda x: x["name"].lower())
    return {"path": str(p), "dirs": dirs, "files": files,
            "count": {"dirs": len(dirs), "files": len(files)}}


def _backup(path: Path) -> str:
    """覆盖保存前留一份备份，最多保留 40 份，防止误改项目文件。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    target = BACKUP_DIR / ("%s_%s_%s.bak" % (stamp, path.stem[:28], uuid.uuid4().hex[:4]))
    target.write_bytes(path.read_bytes())
    baks = sorted(BACKUP_DIR.glob("*.bak"), key=lambda x: x.stat().st_mtime, reverse=True)
    for old in baks[40:]:
        try:
            old.unlink()
        except OSError:
            pass
    return str(target)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".wl.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _editor_trash(path: Path) -> str:
    """编辑器删除：移入工具箱回收站（_safe_file 已限制在工作区白名单内，可安全撤销）。"""
    tb.ensure_dirs()
    rid = _dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    bucket = tb.TRASH_DIR / rid
    bucket.mkdir(parents=True, exist_ok=True)
    dst = bucket / path.name
    n = 1
    while dst.exists():
        dst = bucket / ("%s (%d)%s" % (path.stem, n, path.suffix))
        n += 1
    os.replace(str(path), str(dst))
    idx = tb.trash_load()
    idx["records"].append({"id": rid, "src": str(path), "trash": str(dst), "is_dir": False,
                           "size": dst.stat().st_size if dst.exists() else 0,
                           "plugin": PLUGIN, "note": "editor delete",
                           "ts": tb.now_str(), "restored": False})
    tb.trash_save(idx)
    return rid


def create_router():
    from fastapi import APIRouter, HTTPException
    from typing import Optional
    from fastapi import Query

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    # ==================== 原有便签接口（保持不变） ====================
    @r.get("/env")
    def env():
        return {"plugin": PLUGIN, "version": META["version"],
                "colors": list(COLORS), "report_dir": str(REPORT_DIR),
                "note": "数据保存在 data/toolbox/notes_data.json；需登录访问",
                "editor": {"version": EDITOR_VERSION,
                           "roots": [str(x) for x in _editor_roots()],
                           "extensions": sorted(EDIT_EXTENSIONS),
                           "max_file_bytes": MAX_FILE_BYTES}}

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

    # ==================== 轻代码编辑器（VS Code Lite） ====================
    @r.get("/tree")
    def editor_tree(path: Optional[str] = Query(None, description="目录绝对路径；缺省返回全部工作区根")):
        """只读列出工作区根目录或某个目录的直接子项（目录 + 文本/代码文件）。"""
        if not path:
            items = []
            for root in _editor_roots():
                if not root.is_dir():
                    continue
                d = _list_dir(root)
                items.append({"name": root.name, "path": str(root), "dirs": d["dirs"],
                              "files": d["files"], "count": d["count"]})
            return {"roots": items, "allowed_roots": [str(x) for x in _editor_roots()]}
        try:
            p = _safe_dir(path)
        except (ValueError, PermissionError) as e:
            raise HTTPException(400, str(e))
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))
        d = _list_dir(p)
        d["allowed_roots"] = [str(x) for x in _editor_roots()]
        return d

    @r.get("/file")
    def editor_file(path: str = Query(..., description="文件绝对路径")):
        """读取文本/代码文件内容（自动识别 UTF-8 / GBK）。"""
        try:
            p = _safe_file(path)
        except (ValueError, PermissionError) as e:
            raise HTTPException(400, str(e))
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))
        if p.stat().st_size > MAX_FILE_BYTES:
            raise HTTPException(400, "文件超过 %d KB，编辑器不支持大文件" % (MAX_FILE_BYTES // 1024))
        try:
            text, enc = tb.read_text_smart(p, limit=MAX_FILE_BYTES)
        except OSError as e:
            raise HTTPException(400, "读取失败：%s" % e)
        meta = _file_meta(p)
        meta.update({"content": text, "encoding": enc, "lines": len(text.splitlines()) + (1 if text.endswith("\n") else 0)})
        return meta

    @r.post("/file/save")
    async def editor_save(request: Request):
        tb.require_session(request)
        b = await _body(request)
        try:
            p = _safe_file(str(b.get("path") or ""))
        except (ValueError, PermissionError) as e:
            raise HTTPException(400, str(e))
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))
        content = str(b.get("content") or "")
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise HTTPException(400, "内容超过 %d KB" % (MAX_FILE_BYTES // 1024))
        expect = b.get("mtime")
        cur_mtime = int(p.stat().st_mtime * 1000)
        if expect is not None and str(expect).isdigit() and int(expect) != cur_mtime:
            raise HTTPException(409, "文件已被外部修改，请先点击「重新加载」避免覆盖")
        backup = _backup(p)
        try:
            _atomic_write(p, content)
        except OSError as e:
            raise HTTPException(400, "保存失败：%s" % e)
        meta = _file_meta(p)
        meta.update({"ok": True, "backup": backup, "lines": len(content.splitlines())})
        tb.audit(PLUGIN, "editor_save", path=str(p), chars=len(content), backup=backup)
        return meta

    @r.post("/file/create")
    async def editor_create(request: Request):
        tb.require_session(request)
        b = await _body(request)
        try:
            p = _safe_file(str(b.get("path") or ""), must_exist=False)
        except (ValueError, PermissionError) as e:
            raise HTTPException(400, str(e))
        if p.exists():
            raise HTTPException(409, "同名文件已存在")
        content = str(b.get("content") or "")
        try:
            _atomic_write(p, content)
        except OSError as e:
            raise HTTPException(400, "新建失败：%s" % e)
        meta = _file_meta(p)
        meta.update({"ok": True})
        tb.audit(PLUGIN, "editor_create", path=str(p))
        return meta

    @r.post("/file/rename")
    async def editor_rename(request: Request):
        tb.require_session(request)
        b = await _body(request)
        try:
            p = _safe_file(str(b.get("path") or ""))
        except (ValueError, PermissionError) as e:
            raise HTTPException(400, str(e))
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))
        new_name = str(b.get("new_name") or "").strip()
        if not new_name or "/" in new_name or "\\" in new_name or new_name in (".", ".."):
            raise HTTPException(400, "新文件名不合法")
        dst = p.with_name(new_name)
        try:
            _safe_file(str(dst), must_exist=False)
        except (ValueError, PermissionError) as e:
            raise HTTPException(400, str(e))
        if dst.exists():
            raise HTTPException(409, "目标文件已存在")
        try:
            p.rename(dst)
        except OSError as e:
            raise HTTPException(400, "重命名失败：%s" % e)
        tb.audit(PLUGIN, "editor_rename", src=str(p), dst=str(dst))
        return {"ok": True, "path": str(dst), "name": dst.name}

    @r.post("/file/delete")
    async def editor_delete(request: Request):
        tb.require_session(request)
        b = await _body(request)
        try:
            p = _safe_file(str(b.get("path") or ""))
        except (ValueError, PermissionError) as e:
            raise HTTPException(400, str(e))
        except FileNotFoundError as e:
            raise HTTPException(404, str(e))
        try:
            rid = _editor_trash(p)
        except Exception as e:
            raise HTTPException(400, "删除失败：%s" % e)
        tb.audit(PLUGIN, "editor_delete", path=str(p), trash_id=rid)
        return {"ok": True, "path": str(p), "trash_id": rid,
                "message": "已移入工具箱回收站（可在归档/回收站恢复）"}

    @r.get("/search")
    def editor_search(q: str = Query(..., description="搜索文本"),
                      root: Optional[str] = Query(None, description="可选：限定工作区根目录")):
        """在允许的工作区中做轻量全文搜索（大小写不敏感，按文件数/命中数限流）。"""
        needle = q.strip().lower()
        if not needle:
            return {"hits": [], "count": 0, "scanned": 0}
        try:
            bases = [_safe_dir(root)] if root else _editor_roots()
        except (ValueError, PermissionError, FileNotFoundError):
            raise HTTPException(400, "搜索根目录不合法")
        hits, scanned = [], 0
        for base in bases:
            files, _dirs, _stats = tb.walk_files(base, exts=EDIT_EXTENSIONS,
                                                 max_files=MAX_SEARCH_FILES, max_depth=8,
                                                 time_budget=4.0)
            for f in files:
                if scanned >= MAX_SEARCH_FILES or len(hits) >= MAX_SEARCH_HITS:
                    break
                if f.stat().st_size > MAX_FILE_BYTES:
                    continue
                scanned += 1
                try:
                    text, _enc = tb.read_text_smart(f, limit=MAX_FILE_BYTES)
                except OSError:
                    continue
                for i, line in enumerate(text.splitlines(), 1):
                    if needle in line.lower():
                        hits.append({"path": str(f), "rel": _rel(f), "line": i,
                                     "text": line.strip()[:240]})
                        if len(hits) >= MAX_SEARCH_HITS:
                            break
        return {"hits": hits, "count": len(hits), "scanned": scanned}

    @r.post("/roots")
    async def editor_add_root(request: Request):
        tb.require_session(request)
        b = await _body(request)
        p = tb.norm_path(str(b.get("path") or "").strip().strip('"').strip("'"))
        if not p.is_absolute() or not p.is_dir():
            raise HTTPException(400, "请填写存在的绝对路径")
        s = str(p).rstrip("\\/").lower()
        if len(s) <= 3 or any(s == pre or s.startswith(pre + "\\") for pre in tb._DANGEROUS_PREFIXES):
            raise HTTPException(400, "安全拦截：系统关键目录不能作为工作区")
        if p.name.lower() in ("node_modules", ".git", ".venv", "venv"):
            raise HTTPException(400, "该目录不适合作为工作区")
        data = _editor_data()
        roots = [str(x) for x in (data.get("roots") or []) if isinstance(x, str)]
        if str(p) not in roots and os.path.normcase(str(p)) not in [os.path.normcase(x) for x in roots]:
            roots.append(str(p))
            data["roots"] = roots
            tb.Store(EDITOR_STORE, default={"roots": []}).save(data)
            tb.audit(PLUGIN, "editor_add_root", path=str(p))
        return {"ok": True, "roots": [str(x) for x in _editor_roots()]}

    @r.delete("/roots")
    async def editor_remove_root(request: Request):
        tb.require_session(request)
        b = await _body(request)
        target = str(b.get("path") or "")
        data = _editor_data()
        roots = [str(x) for x in (data.get("roots") or []) if isinstance(x, str)]
        data["roots"] = [x for x in roots if os.path.normcase(x) != os.path.normcase(target)]
        tb.Store(EDITOR_STORE, default={"roots": []}).save(data)
        tb.audit(PLUGIN, "editor_remove_root", path=target)
        return {"ok": True, "roots": [str(x) for x in _editor_roots()]}

    return r


if __name__ == "__main__":
    print("notes + code editor plugin ok")
