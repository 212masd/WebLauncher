"""toolbox-backup · 目录快照备份（WebLauncher 原生插件）

把一个目录打包为 ZIP（含 manifest.json + 每个文件的 SHA-256），支持校验、按快照恢复、
删除快照。备份文件只写到 data/toolbox/backups/，不改动源目录。

安全约束：
- 恢复必须登录 + 确认文本「确认恢复」；默认不覆盖已存在文件；
- 恢复时拒绝绝对路径、.. 穿越、盘符路径；目标目录经过路径闸校验；
- 删除快照必须确认「确认删除备份」，且只允许删除 backups 目录内的文件。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import shutil
import sys
import time
import uuid
import zipfile
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-backup"
BACKUP_DIR = tb.DATA_DIR / "backups"
INDEX_STORE = "backup_index"
MAX_FILES_DEFAULT = 5000
MAX_MB_DEFAULT = 512
MAX_FILES_LIMIT = 20000
MAX_MB_LIMIT = 4096

META = {
    "title": "目录快照备份",
    "description": "目录打包为 ZIP + SHA-256 清单，支持校验、按快照恢复（默认不覆盖）、删除快照",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🧳",
}


def _index() -> tb.Store:
    return tb.Store(INDEX_STORE, default={"items": []})


def _zip_name() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    return BACKUP_DIR / ("backup_%s_%s.zip" % (stamp, uuid.uuid4().hex[:4]))


def create_backup(root: Path, note: str = "", include_exts: str = "",
                  exclude_dirs: str = "", max_files: int = MAX_FILES_DEFAULT,
                  max_mb: int = MAX_MB_DEFAULT) -> dict:
    max_files = max(1, min(int(max_files or MAX_FILES_DEFAULT), MAX_FILES_LIMIT))
    max_bytes = max(1, min(int(max_mb or MAX_MB_DEFAULT), MAX_MB_LIMIT)) * 1024 * 1024
    exts = tb.parse_exts(include_exts) if include_exts else None
    exclude = {x.strip().lower() for x in re.split(r"[,;]+", exclude_dirs or "") if x.strip()}
    files, _dirs, stats = tb.walk_files(root, exts=exts, max_files=max_files,
                                        time_budget=60.0)
    selected = []
    for f in files:
        try:
            rel = f.relative_to(root)
        except ValueError:
            continue
        if exclude and any(part.lower() in exclude for part in rel.parts[:-1]):
            continue
        selected.append((f, rel))

    zip_path = _zip_name()
    manifest = []
    total = 0
    truncated = bool(stats.get("truncated"))
    started = time.time()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for f, rel in selected:
            arc = "files/" + rel.as_posix()
            try:
                st = f.stat()
            except OSError:
                continue
            if total + st.st_size > max_bytes:
                # 不做半截文件：达到上限就停止，避免备份出被截断的文件
                truncated = True
                break
            h = hashlib.sha256()
            info = zipfile.ZipInfo(arc)
            info.compress_type = zipfile.ZIP_DEFLATED
            try:
                info.date_time = time.localtime(st.st_mtime)[:6]
            except (OSError, ValueError):
                info.date_time = time.localtime()[:6]
            written = 0
            try:
                with f.open("rb") as src, zf.open(info, "w") as dst:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        h.update(chunk)
                        dst.write(chunk)
                        written += len(chunk)
            except OSError:
                continue
            total += written
            manifest.append({"rel": rel.as_posix(), "size": written,
                             "mtime": _dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                             "sha256": h.hexdigest()})
        meta = {
            "tool": "WebLauncher toolbox-backup",
            "version": META["version"],
            "created": tb.now_str(),
            "root": str(root),
            "note": note,
            "files": manifest,
            "file_count": len(manifest),
            "total_bytes": total,
            "truncated": truncated,
            "walk_stats": stats,
        }
        zf.writestr("manifest.json", json.dumps(meta, ensure_ascii=False, indent=2))

    item = {
        "id": zip_path.stem.replace("backup_", ""),
        "zip": str(zip_path),
        "root": str(root),
        "note": note,
        "created": tb.now_str(),
        "files": len(manifest),
        "bytes": total,
        "bytes_human": tb.human_size(total),
        "truncated": truncated,
        "zip_size": zip_path.stat().st_size,
        "verified": False,
        "verified_at": "",
        "elapsed": round(time.time() - started, 2),
    }
    store = _index()
    data = store.load()
    data.setdefault("items", []).append(item)
    store.save(data)
    tb.audit(PLUGIN, "create", zip=item["zip"], root=str(root), files=item["files"],
             bytes=total, truncated=truncated)
    return {"ok": True, "item": item}


def _load_manifest(zip_path: Path) -> dict:
    with zipfile.ZipFile(zip_path) as zf:
        try:
            raw = zf.read("manifest.json")
        except KeyError:
            raise ValueError("快照缺少 manifest.json，无法校验或恢复")
        return json.loads(raw.decode("utf-8"))


def verify_backup(item: dict) -> dict:
    zip_path = Path(item["zip"])
    if not zip_path.is_file():
        raise ValueError("快照文件不存在：%s" % zip_path)
    results = {"ok": 0, "missing": 0, "mismatch": 0, "errors": []}
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad:
            results["errors"].append("ZIP 内部损坏：%s" % bad)
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            raise ValueError("manifest.json 无法读取：%s" % e)
        for entry in (manifest.get("files") or [])[:MAX_FILES_LIMIT]:
            arc = "files/" + entry.get("rel", "")
            try:
                h = hashlib.sha256()
                with zf.open(arc) as f:
                    while True:
                        chunk = f.read(1024 * 1024)
                        if not chunk:
                            break
                        h.update(chunk)
                if h.hexdigest() == entry.get("sha256"):
                    results["ok"] += 1
                else:
                    results["mismatch"] += 1
                    if len(results["errors"]) < 50:
                        results["errors"].append("哈希不一致：%s" % entry.get("rel"))
            except KeyError:
                results["missing"] += 1
                if len(results["errors"]) < 50:
                    results["errors"].append("ZIP 缺少文件：%s" % entry.get("rel"))
    return results


def safe_member(rel: str) -> str:
    rel = (rel or "").replace("\\", "/").lstrip("/")
    if not rel or rel.startswith("../") or "/../" in rel or re.match(r"^[A-Za-z]:", rel):
        raise ValueError("不安全的相对路径：%s" % rel)
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError("不安全的相对路径：%s" % rel)
    return "/".join(parts)


def restore_backup(item: dict, target: Path, overwrite: bool = False) -> dict:
    zip_path = Path(item["zip"])
    if not zip_path.is_file():
        raise ValueError("快照文件不存在：%s" % zip_path)
    target.mkdir(parents=True, exist_ok=True)
    restored = skipped = 0
    errors = []
    with zipfile.ZipFile(zip_path) as zf:
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            raise ValueError("manifest.json 无法读取：%s" % e)
        for entry in (manifest.get("files") or [])[:MAX_FILES_LIMIT]:
            try:
                rel = safe_member(entry.get("rel", ""))
            except ValueError as e:
                errors.append(str(e))
                continue
            dst = target / rel
            if not tb.is_inside(dst, target):
                errors.append("越界路径：%s" % rel)
                continue
            if dst.exists() and not overwrite:
                skipped += 1
                continue
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                with zf.open("files/" + rel) as src, dst.open("wb") as out:
                    shutil.copyfileobj(src, out, 1024 * 1024)
                restored += 1
            except Exception as e:  # noqa: BLE001
                errors.append("%s：%s" % (rel, e))
    return {"ok": not errors, "restored": restored, "skipped": skipped,
            "failed": len(errors), "errors": errors[:50], "target": str(target)}


def create_router():
    from fastapi import APIRouter, HTTPException

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _find(item_id: str) -> dict:
        data = _index().load()
        item = next((x for x in data.get("items", []) if x.get("id") == item_id), None)
        if not item:
            raise HTTPException(404, "快照不存在")
        return item

    @r.get("/env")
    def env():
        return {"plugin": PLUGIN, "version": META["version"],
                "backup_dir": str(BACKUP_DIR), "max_files": MAX_FILES_DEFAULT,
                "max_mb": MAX_MB_DEFAULT,
                "note": "备份只写 data/toolbox/backups；恢复默认不覆盖已有文件"}

    @r.post("/create")
    async def create(request: Request):
        tb.require_session(request)
        b = await _body(request)
        root_s = str(b.get("root", "")).strip()
        if not root_s:
            raise HTTPException(400, "请填写要备份的目录绝对路径")
        root, err = tb.check_target(root_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        if not root.is_dir():
            raise HTTPException(400, "请选择一个目录")
        try:
            result = create_backup(root, str(b.get("note") or ""),
                                   str(b.get("include_exts") or ""),
                                   str(b.get("exclude_dirs") or ""),
                                   b.get("max_files", MAX_FILES_DEFAULT),
                                   b.get("max_mb", MAX_MB_DEFAULT))
        except (OSError, ValueError) as e:
            raise HTTPException(400, "备份失败：%s" % e)
        return result

    @r.post("/list")
    async def list_items(request: Request):
        tb.require_session(request)
        data = _index().load()
        items = []
        for x in reversed(data.get("items", [])):
            x = dict(x)
            x["exists"] = Path(x.get("zip", "")).is_file()
            items.append(x)
        return {"items": items}

    @r.post("/verify")
    async def verify(request: Request):
        tb.require_session(request)
        b = await _body(request)
        item = _find(str(b.get("id", "")))
        try:
            result = verify_backup(item)
        except (OSError, ValueError) as e:
            raise HTTPException(400, str(e))
        store = _index()
        data = store.load()
        for x in data.get("items", []):
            if x.get("id") == item["id"]:
                x["verified"] = result["mismatch"] == 0 and result["missing"] == 0
                x["verified_at"] = tb.now_str()
        store.save(data)
        tb.audit(PLUGIN, "verify", id=item["id"], ok=result["ok"],
                 mismatch=result["mismatch"], missing=result["missing"])
        return result

    @r.post("/restore")
    async def restore(request: Request):
        tb.require_session(request)
        b = await _body(request)
        if str(b.get("confirm", "")) != "确认恢复":
            raise HTTPException(400, "需输入确认文本「确认恢复」才能继续")
        item = _find(str(b.get("id", "")))
        target_s = str(b.get("target", "")).strip()
        if not target_s:
            raise HTTPException(400, "请填写恢复目标目录")
        target, err = tb.check_target(target_s, must_exist=False)
        if err:
            raise HTTPException(400, err)
        if target.exists() and not target.is_dir():
            raise HTTPException(400, "恢复目标必须是目录")
        try:
            result = restore_backup(item, target, bool(b.get("overwrite", False)))
        except (OSError, ValueError) as e:
            raise HTTPException(400, "恢复失败：%s" % e)
        tb.audit(PLUGIN, "restore", id=item["id"], target=str(target),
                 restored=result["restored"], skipped=result["skipped"])
        return result

    @r.post("/delete")
    async def delete(request: Request):
        tb.require_session(request)
        b = await _body(request)
        if str(b.get("confirm", "")) != "确认删除备份":
            raise HTTPException(400, "需输入确认文本「确认删除备份」才能继续")
        item = _find(str(b.get("id", "")))
        zip_path = Path(item["zip"]).resolve()
        try:
            zip_path.relative_to(BACKUP_DIR.resolve())
        except ValueError:
            raise HTTPException(400, "拒绝删除 backups 目录之外的文件")
        try:
            if zip_path.exists():
                zip_path.unlink()
        except OSError as e:
            raise HTTPException(500, "删除失败：%s" % e)
        store = _index()
        data = store.load()
        data["items"] = [x for x in data.get("items", []) if x.get("id") != item["id"]]
        store.save(data)
        tb.audit(PLUGIN, "delete", id=item["id"], zip=str(zip_path))
        return {"ok": True, "id": item["id"], "zip": str(zip_path)}

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        (p / "a.txt").write_text("hello backup", encoding="utf-8")
        (p / "sub").mkdir()
        (p / "sub" / "b.bin").write_bytes(b"x" * 2048)
        res = create_backup(p, note="self-test")
        print(res["item"])
        print(verify_backup(res["item"]))
