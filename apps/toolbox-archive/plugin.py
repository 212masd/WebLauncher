"""toolbox-archive · 压缩包安检（WebLauncher 原生插件）

只读检查 ZIP / TAR / GZ / BZ2 / XZ：条目数、展开大小、压缩率、加密标记与可疑路径
（绝对路径、盘符、.. 穿越）。支持查看条目与安全解压（确认 + 路径穿越防护 + 默认不覆盖）。
7z / RAR 标准库无法解析，只做识别提示。
"""
from __future__ import annotations

import bz2
import datetime as _dt
import gzip
import lzma
import re
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-archive"
REPORT_DIR = tb.DATA_DIR / "reports"
MAX_ARCHIVES = 500
MAX_ENTRIES = 50000
MAX_LIST = 3000
MAX_EXTRACT_ENTRIES = 20000
MAX_EXTRACT_BYTES = 4 * 1024 * 1024 * 1024
ARCHIVE_EXTS = {".zip", ".jar", ".whl", ".apk", ".tar", ".tgz", ".gz", ".bz2", ".xz", ".7z", ".rar"}

META = {
    "title": "压缩包安检",
    "description": "只读检查 ZIP/TAR/GZ/BZ2/XZ 条目、展开大小、压缩率、加密与可疑路径；确认后安全解压",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🗜️",
}


def detect_kind(name: str) -> str:
    low = name.lower()
    if low.endswith((".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".tar")):
        return "tar"
    if low.endswith((".zip", ".jar", ".whl", ".apk")):
        return "zip"
    if low.endswith(".gz"):
        return "gzip"
    if low.endswith(".bz2"):
        return "bz2"
    if low.endswith(".xz"):
        return "xz"
    if low.endswith((".7z", ".rar")):
        return "unsupported"
    return "unknown"


def suspicious_reasons(name: str) -> list:
    n = (name or "").replace("\\", "/")
    out = []
    if n.startswith("/"):
        out.append("绝对路径")
    if re.match(r"^[A-Za-z]:", n):
        out.append("盘符路径")
    if any(p == ".." for p in n.split("/")):
        out.append("路径穿越")
    if "\x00" in n:
        out.append("空字符")
    return out


def inspect_archive(path: Path) -> dict:
    kind = detect_kind(path.name)
    row = {
        "path": str(path), "name": path.name, "kind": kind,
        "size": 0, "size_human": "", "entries": 0, "uncompressed": 0,
        "uncompressed_human": "", "compressed": 0, "ratio": 0.0,
        "encrypted": False, "suspicious": 0, "suspicious_items": [],
        "supported": kind in ("zip", "tar", "gzip", "bz2", "xz"),
        "note": "", "error": "",
    }
    try:
        st = path.stat()
        row["size"] = st.st_size
        row["size_human"] = tb.human_size(st.st_size)
        row["mtime"] = _dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except OSError as e:
        row["error"] = str(e)
        return row

    try:
        if kind == "zip":
            with zipfile.ZipFile(path) as zf:
                infos = zf.infolist()
                row["entries"] = len(infos)
                row["uncompressed"] = sum(i.file_size for i in infos)
                row["compressed"] = sum(i.compress_size for i in infos)
                row["encrypted"] = any(i.flag_bits & 0x1 for i in infos)
                bad = []
                for i in infos[:MAX_ENTRIES]:
                    reasons = suspicious_reasons(i.filename)
                    if reasons:
                        bad.append({"name": i.filename, "reasons": reasons})
                row["suspicious"] = len(bad)
                row["suspicious_items"] = bad[:50]
        elif kind == "tar":
            with tarfile.open(path, "r:*") as tf:
                total = 0
                count = 0
                bad = []
                encrypted = False
                for m in tf:
                    count += 1
                    if m.isfile():
                        total += m.size
                    if m.issym() or m.islnk():
                        encrypted = True
                    reasons = suspicious_reasons(m.name)
                    if reasons:
                        bad.append({"name": m.name, "reasons": reasons})
                    if count >= MAX_ENTRIES:
                        row["note"] = "条目超过 %d，已截断" % MAX_ENTRIES
                        break
                row["entries"] = count
                row["uncompressed"] = total
                row["compressed"] = row["size"]
                row["suspicious"] = len(bad)
                row["suspicious_items"] = bad[:50]
                row["encrypted"] = encrypted
                if encrypted:
                    row["note"] = (row["note"] + "；含符号链接").strip("；")
        elif kind in ("gzip", "bz2", "xz"):
            opener = {"gzip": gzip.open, "bz2": bz2.open, "xz": lzma.open}[kind]
            total = 0
            with opener(path, "rb") as f:
                while True:
                    chunk = f.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > 64 * 1024 * 1024:
                        row["note"] = "展开大小超过 64 MB，仅统计到此"
                        break
            row["entries"] = 1
            row["uncompressed"] = total
            row["compressed"] = row["size"]
        elif kind == "unsupported":
            row["error"] = "标准库不支持 .7z/.rar，请用 7-Zip 等工具检查"
        else:
            row["error"] = "未知压缩格式"
    except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError, lzma.LZMAError) as e:
        row["error"] = "%s: %s" % (type(e).__name__, e)
    if row["uncompressed"]:
        row["uncompressed_human"] = tb.human_size(row["uncompressed"])
        if row["compressed"]:
            row["ratio"] = round(row["uncompressed"] / float(row["compressed"]), 2)
    return row


def scan_target(target: Path, max_files: int = MAX_ARCHIVES) -> dict:
    if target.is_file():
        files = [target]
    else:
        files, _dirs, stats = tb.walk_files(target, exts=ARCHIVE_EXTS,
                                            max_files=max(1, min(int(max_files or MAX_ARCHIVES), 2000)),
                                            time_budget=40.0)
    rows = [inspect_archive(f) for f in files]
    rows.sort(key=lambda r: (-(r.get("suspicious") or 0), -(r.get("size") or 0)))
    return {
        "target": str(target), "rows": rows,
        "summary": {
            "archives": len(rows),
            "supported": sum(1 for r in rows if r["supported"]),
            "errors": sum(1 for r in rows if r["error"]),
            "encrypted": sum(1 for r in rows if r["encrypted"]),
            "suspicious": sum(r["suspicious"] for r in rows),
            "uncompressed": sum(r["uncompressed"] for r in rows),
            "uncompressed_human": tb.human_size(sum(r["uncompressed"] for r in rows)),
            "truncated": bool(stats.get("truncated")) if not target.is_file() else False,
        },
        "generated": tb.now_str(),
    }


def list_entries(path: Path, limit: int = MAX_LIST) -> dict:
    kind = detect_kind(path.name)
    limit = max(1, min(int(limit or MAX_LIST), MAX_LIST))
    entries = []
    if kind == "zip":
        with zipfile.ZipFile(path) as zf:
            for i in zf.infolist()[:limit]:
                entries.append({"name": i.filename, "size": i.file_size,
                                "compressed": i.compress_size,
                                "encrypted": bool(i.flag_bits & 0x1),
                                "suspicious": suspicious_reasons(i.filename),
                                "is_dir": i.is_dir()})
    elif kind == "tar":
        with tarfile.open(path, "r:*") as tf:
            count = 0
            for m in tf:
                entries.append({"name": m.name, "size": m.size, "compressed": None,
                                "encrypted": False, "suspicious": suspicious_reasons(m.name),
                                "is_dir": m.isdir(), "link": m.issym() or m.islnk()})
                count += 1
                if count >= limit:
                    break
    elif kind in ("gzip", "bz2", "xz"):
        entries.append({"name": path.name, "size": None, "compressed": path.stat().st_size,
                        "encrypted": False, "suspicious": [], "is_dir": False})
    else:
        raise ValueError("该格式不支持查看条目")
    return {"path": str(path), "kind": kind, "entries": entries, "count": len(entries)}


def safe_member(rel: str) -> str:
    rel = (rel or "").replace("\\", "/").lstrip("/")
    if not rel or rel.startswith("../") or "/../" in rel or re.match(r"^[A-Za-z]:", rel):
        raise ValueError("不安全的相对路径：%s" % rel)
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError("不安全的相对路径：%s" % rel)
    return "/".join(parts)


def extract_archive(path: Path, target: Path, overwrite: bool = False) -> dict:
    kind = detect_kind(path.name)
    target.mkdir(parents=True, exist_ok=True)
    restored = skipped = 0
    errors = []
    total = 0
    if kind == "zip":
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            for info in infos[:MAX_EXTRACT_ENTRIES]:
                try:
                    rel = safe_member(info.filename)
                except ValueError as e:
                    errors.append(str(e))
                    continue
                dst = target / rel
                if not tb.is_inside(dst, target):
                    errors.append("越界路径：%s" % rel)
                    continue
                if info.is_dir():
                    dst.mkdir(parents=True, exist_ok=True)
                    continue
                if dst.exists() and not overwrite:
                    skipped += 1
                    continue
                if total + info.file_size > MAX_EXTRACT_BYTES:
                    errors.append("展开大小超过上限，已停止")
                    break
                try:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, dst.open("wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    restored += 1
                    total += info.file_size
                except Exception as e:  # noqa: BLE001
                    errors.append("%s：%s" % (rel, e))
    elif kind == "tar":
        with tarfile.open(path, "r:*") as tf:
            count = 0
            for m in tf:
                count += 1
                if count > MAX_EXTRACT_ENTRIES:
                    errors.append("条目超过上限，已停止")
                    break
                try:
                    rel = safe_member(m.name)
                except ValueError as e:
                    errors.append(str(e))
                    continue
                dst = target / rel
                if not tb.is_inside(dst, target):
                    errors.append("越界路径：%s" % rel)
                    continue
                if m.isdir():
                    dst.mkdir(parents=True, exist_ok=True)
                    continue
                if not m.isfile():
                    continue
                if dst.exists() and not overwrite:
                    skipped += 1
                    continue
                if total + m.size > MAX_EXTRACT_BYTES:
                    errors.append("展开大小超过上限，已停止")
                    break
                try:
                    src = tf.extractfile(m)
                    if src is None:
                        continue
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with src, dst.open("wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    restored += 1
                    total += m.size
                except Exception as e:  # noqa: BLE001
                    errors.append("%s：%s" % (rel, e))
    else:
        raise ValueError("该格式不支持解压（仅支持 zip/tar）")
    return {"ok": not errors, "restored": restored, "skipped": skipped,
            "failed": len(errors), "errors": errors[:50], "target": str(target),
            "bytes": total, "bytes_human": tb.human_size(total)}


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
                "exts": sorted(ARCHIVE_EXTS), "max_entries": MAX_ENTRIES,
                "max_extract_bytes": MAX_EXTRACT_BYTES,
                "note": "7z/RAR 仅识别；解压前会校验路径穿越，默认不覆盖"}

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        target_s = str(b.get("path", "")).strip()
        if not target_s:
            raise HTTPException(400, "请填写压缩包或目录的绝对路径")
        target, err = tb.check_target(target_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        result = scan_target(target, b.get("max_files", MAX_ARCHIVES))
        tb.audit(PLUGIN, "scan", target=str(target),
                 archives=result["summary"]["archives"],
                 suspicious=result["summary"]["suspicious"])
        return result

    @r.post("/list")
    async def list_entries_route(request: Request):
        tb.require_session(request)
        b = await _body(request)
        path_s = str(b.get("path", "")).strip()
        if not path_s:
            raise HTTPException(400, "请填写压缩包路径")
        path, err = tb.check_target(path_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        if not path.is_file():
            raise HTTPException(400, "请选择压缩包文件")
        try:
            return list_entries(path, b.get("limit", MAX_LIST))
        except (OSError, ValueError, zipfile.BadZipFile, tarfile.TarError) as e:
            raise HTTPException(400, "读取失败：%s" % e)

    @r.post("/extract")
    async def extract(request: Request):
        tb.require_session(request)
        b = await _body(request)
        if str(b.get("confirm", "")) != "确认解压":
            raise HTTPException(400, "需输入确认文本「确认解压」才能继续")
        path_s = str(b.get("path", "")).strip()
        target_s = str(b.get("target", "")).strip()
        if not path_s or not target_s:
            raise HTTPException(400, "请填写压缩包路径和目标目录")
        path, err = tb.check_target(path_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        target, err = tb.check_target(target_s, must_exist=False)
        if err:
            raise HTTPException(400, err)
        try:
            result = extract_archive(path, target, bool(b.get("overwrite", False)))
        except (OSError, ValueError, zipfile.BadZipFile, tarfile.TarError) as e:
            raise HTTPException(400, "解压失败：%s" % e)
        tb.audit(PLUGIN, "extract", path=str(path), target=str(target),
                 restored=result["restored"], skipped=result["skipped"])
        return result

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        z = p / "demo.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("a.txt", "hello")
            zf.writestr("../evil.txt", "bad")
        print(inspect_archive(z))
        print(list_entries(z))
