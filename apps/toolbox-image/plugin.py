"""toolbox-image · 图片资产盘点（WebLauncher 原生插件）

只读解析 PNG/JPEG/GIF/BMP/WEBP 文件头，统计尺寸、像素量、格式分布与损坏文件，
标记超大图（≥50MP）并导出 CSV/Markdown。不生成缩略图、不修改图片。
"""
from __future__ import annotations

import collections
import csv
import datetime as _dt
import struct
import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-image"
REPORT_DIR = tb.DATA_DIR / "reports"
CACHE_STORE = "image_last_scan"
MAX_FILES = 20000
HUGE_MP = 50.0

META = {
    "title": "图片资产盘点",
    "description": "只读解析 PNG/JPEG/GIF/BMP/WEBP 尺寸与像素量，统计格式分布、损坏与超大图，导出 CSV/MD",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🖼️",
}


def image_size(raw: bytes):
    """返回 (format, width, height)；无法识别返回 (None, None, None)。"""
    try:
        if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
            w, h = struct.unpack(">II", raw[16:24])
            return "PNG", w, h
        if raw[:6] in (b"GIF87a", b"GIF89a") and len(raw) >= 10:
            w, h = struct.unpack("<HH", raw[6:10])
            return "GIF", w, h
        if raw[:2] == b"BM" and len(raw) >= 26:
            w, h = struct.unpack("<ii", raw[18:26])
            return "BMP", abs(w), abs(h)
        if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" and len(raw) >= 30:
            fmt = raw[12:16]
            if fmt == b"VP8 ":
                w, h = struct.unpack("<HH", raw[26:30])
                return "WEBP", w & 0x3FFF, h & 0x3FFF
            if fmt == b"VP8L":
                bits = int.from_bytes(raw[21:25], "little")
                return "WEBP", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if fmt == b"VP8X":
                w = int.from_bytes(raw[24:27], "little") + 1
                h = int.from_bytes(raw[27:30], "little") + 1
                return "WEBP", w, h
        if raw[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(raw):
                if raw[i] != 0xFF:
                    i += 1
                    continue
                marker = raw[i + 1]
                if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                length = struct.unpack(">H", raw[i + 2:i + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                              0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", raw[i + 5:i + 9])
                    return "JPEG", w, h
                i += 2 + length
            return "JPEG", None, None
    except (struct.error, IndexError, ValueError):
        return None, None, None
    return None, None, None


def scan_root(root: Path, max_files: int = MAX_FILES) -> dict:
    max_files = max(1, min(int(max_files or MAX_FILES), 100000))
    files, _dirs, stats = tb.walk_files(root, exts=tb.IMAGE_EXTS, max_files=max_files,
                                        time_budget=30.0)
    rows = []
    by_format = collections.Counter()
    for f in files:
        try:
            st = f.stat()
            raw = f.read_bytes()[:65536]
        except OSError:
            continue
        fmt, w, h = image_size(raw)
        corrupt = fmt is None or not w or not h
        mp = round((w * h) / 1000000.0, 3) if (w and h) else 0
        by_format[fmt or "无法识别"] += 1
        rows.append({
            "path": str(f), "name": f.name, "size": st.st_size,
            "size_human": tb.human_size(st.st_size),
            "mtime": _dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "format": fmt or "无法识别", "width": w or 0, "height": h or 0,
            "megapixels": mp, "corrupt": corrupt, "huge": mp >= HUGE_MP,
        })
    rows.sort(key=lambda r: (-r["megapixels"], -r["size"]))
    total = sum(r["size"] for r in rows)
    return {
        "root": str(root), "rows": rows,
        "summary": {
            "files": len(rows), "total_size": total,
            "total_size_human": tb.human_size(total),
            "by_format": dict(by_format),
            "corrupt": sum(1 for r in rows if r["corrupt"]),
            "huge": sum(1 for r in rows if r["huge"]),
            "avg_mp": round(sum(r["megapixels"] for r in rows) / len(rows), 3) if rows else 0,
            "max_mp": max((r["megapixels"] for r in rows), default=0),
            "truncated": bool(stats.get("truncated")), "elapsed": stats.get("elapsed", 0),
        },
        "generated": tb.now_str(),
    }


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
                "exts": sorted(tb.IMAGE_EXTS), "max_files": MAX_FILES,
                "huge_mp": HUGE_MP, "report_dir": str(REPORT_DIR),
                "note": "只读解析文件头：不会生成缩略图或修改图片"}

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        root_s = str(b.get("root", "")).strip()
        if not root_s:
            raise HTTPException(400, "请填写目录绝对路径")
        root, err = tb.check_target(root_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        if not root.is_dir():
            raise HTTPException(400, "请选择一个目录")
        result = scan_root(root, b.get("max_files", MAX_FILES))
        tb.Store(CACHE_STORE).save(result)
        tb.audit(PLUGIN, "scan", root=str(root), files=result["summary"]["files"])
        return result

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        cache = tb.Store(CACHE_STORE).load()
        rows = cache.get("rows") or []
        if not rows:
            raise HTTPException(400, "还没有可导出的扫描结果，请先扫描")
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        md_path = REPORT_DIR / ("images_%s.md" % stamp)
        csv_path = REPORT_DIR / ("images_%s.csv" % stamp)
        s = cache.get("summary", {})
        lines = ["# 图片资产盘点报告", "", "- 生成时间：%s" % cache.get("generated", ""),
                 "- 扫描目录：`%s`" % cache.get("root", ""),
                 "- 图片：%d，总大小：%s，损坏：%d，超大图（≥%sMP）：%d" % (
                     s.get("files", 0), s.get("total_size_human", "0 B"),
                     s.get("corrupt", 0), HUGE_MP, s.get("huge", 0)),
                 "", "## 格式分布", ""]
        for fmt, n in sorted(s.get("by_format", {}).items(), key=lambda kv: -kv[1]):
            lines.append("- %s：%d" % (fmt, n))
        lines += ["", "## 明细", "", "| 文件 | 格式 | 尺寸 | 像素 | 大小 | 状态 |",
                  "| --- | --- | --- | ---: | ---: | --- |"]
        for r in rows[:5000]:
            state = "损坏/无法识别" if r["corrupt"] else ("超大图" if r["huge"] else "正常")
            lines.append("| `%s` | %s | %dx%d | %.2f MP | %s | %s |" % (
                r["path"], r["format"], r["width"], r["height"], r["megapixels"],
                r["size_human"], state))
        md_path.write_text("\n".join(lines), encoding="utf-8")
        with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["路径", "格式", "宽", "高", "百万像素", "大小", "修改时间", "状态"])
            for r in rows:
                state = "损坏" if r["corrupt"] else ("超大" if r["huge"] else "正常")
                w.writerow([r["path"], r["format"], r["width"], r["height"],
                            r["megapixels"], r["size"], r["mtime"], state])
        tb.audit(PLUGIN, "export", md=str(md_path), csv=str(csv_path))
        return {"ok": True, "md": str(md_path), "csv": str(csv_path)}

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        png = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + struct.pack(">II", 800, 600) + b"\x00" * 16)
        (p / "a.png").write_bytes(png)
        print(scan_root(p)["summary"])
