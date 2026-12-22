"""toolbox-sizes · 磁盘占用透视（WebLauncher 原生插件）

只读扫描一个目录：统计总量、一级目录占用、扩展名分布、最大文件 TopN。
不修改、不移动、不删除任何文件；所有 POST 接口都要求登录态。

路由（网关把 /apps/toolbox-sizes/api/x 映射到本文件的 /x）：
  GET  /env      插件信息
  POST /scan     {root, max_files, top_n}
  POST /export   导出上次扫描的 Markdown + CSV 报告
"""
from __future__ import annotations

import csv
import datetime as _dt
import sys
from collections import Counter
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-sizes"
REPORT_DIR = tb.DATA_DIR / "reports"
CACHE_STORE = "sizes_last_scan"
MAX_FILES_DEFAULT = 200000
TOP_N_DEFAULT = 20

META = {
    "title": "磁盘占用透视",
    "description": "只读统计目录总量、一级目录占用、扩展名分布与最大文件 TopN，支持导出 Markdown/CSV",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "📐",
}


def _mtime(st) -> str:
    try:
        return _dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError):
        return ""


def scan_root(root: Path, max_files: int = MAX_FILES_DEFAULT,
              top_n: int = TOP_N_DEFAULT) -> dict:
    """遍历目录并聚合占用信息；返回可直接 JSON 化的结果。"""
    max_files = max(1, min(int(max_files or MAX_FILES_DEFAULT), 1000000))
    top_n = max(1, min(int(top_n or TOP_N_DEFAULT), 200))
    files, _dirs, stats = tb.walk_files(root, max_files=max_files, time_budget=30.0)

    total = 0
    ext_size = Counter()
    ext_count = Counter()
    bucket_size = Counter()
    bucket_count = Counter()
    top_files = []

    for f in files:
        try:
            st = f.stat()
        except OSError:
            continue
        size = st.st_size
        total += size
        ext = f.suffix.lower() or "(无扩展名)"
        ext_size[ext] += size
        ext_count[ext] += 1
        try:
            rel = f.relative_to(root)
            bucket = rel.parts[0] if len(rel.parts) > 1 else "(根目录文件)"
        except ValueError:
            bucket = "(目录外)"
        bucket_size[bucket] += size
        bucket_count[bucket] += 1
        top_files.append({
            "path": str(f),
            "size": size,
            "size_human": tb.human_size(size),
            "mtime": _mtime(st),
        })

    top_files.sort(key=lambda x: (-x["size"], x["path"]))
    buckets = [
        {"name": name, "size": size, "size_human": tb.human_size(size),
         "files": bucket_count[name]}
        for name, size in bucket_size.most_common()
    ]
    exts = [
        {"ext": ext, "size": size, "size_human": tb.human_size(size),
         "files": ext_count[ext]}
        for ext, size in ext_size.most_common()
    ]
    return {
        "root": str(root),
        "summary": {
            "files": len(files),
            "dirs": stats.get("dirs", 0),
            "total_size": total,
            "total_human": tb.human_size(total),
            "truncated": bool(stats.get("truncated")),
            "skipped": stats.get("skipped", 0),
            "elapsed": stats.get("elapsed", 0),
            "max_files": max_files,
        },
        "buckets": buckets,
        "exts": exts,
        "top_files": top_files[:top_n],
        "generated": tb.now_str(),
    }


def export_report(data: dict) -> dict:
    """把最近一次扫描写成 Markdown + CSV；返回文件路径。"""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    md_path = REPORT_DIR / ("sizes_%s.md" % stamp)
    csv_path = REPORT_DIR / ("sizes_%s.csv" % stamp)
    s = data.get("summary", {})

    lines = [
        "# 磁盘占用透视报告",
        "",
        "- 生成时间：%s" % data.get("generated", tb.now_str()),
        "- 扫描目录：`%s`" % data.get("root", ""),
        "- 文件数：%d，目录数：%d" % (s.get("files", 0), s.get("dirs", 0)),
        "- 总占用：%s（%d 字节）" % (s.get("total_human", "0 B"), s.get("total_size", 0)),
        "- 是否截断：%s，耗时：%ss" % ("是" if s.get("truncated") else "否", s.get("elapsed", 0)),
        "",
        "## 一级目录占用",
        "",
        "| 目录 | 占用 | 文件数 |",
        "| --- | ---: | ---: |",
    ]
    for row in data.get("buckets", [])[:60]:
        lines.append("| %s | %s | %d |" % (row["name"], row["size_human"], row["files"]))
    lines += ["", "## 扩展名分布", "", "| 扩展名 | 占用 | 文件数 |", "| --- | ---: | ---: |"]
    for row in data.get("exts", [])[:60]:
        lines.append("| %s | %s | %d |" % (row["ext"], row["size_human"], row["files"]))
    lines += ["", "## 最大文件 TopN", "", "| 文件 | 大小 | 修改时间 |", "| --- | ---: | --- |"]
    for row in data.get("top_files", []):
        lines.append("| `%s` | %s | %s |" % (row["path"], row["size_human"], row["mtime"]))
    lines += ["", "---", "", "由 WebLauncher · 磁盘占用透视生成（只读统计，未修改任何文件）", ""]
    md_path.write_text("\n".join(lines), encoding="utf-8")

    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["类型", "名称", "占用字节", "占用", "文件数", "修改时间"])
        for row in data.get("buckets", []):
            w.writerow(["目录", row["name"], row["size"], row["size_human"], row["files"], ""])
        for row in data.get("exts", []):
            w.writerow(["扩展名", row["ext"], row["size"], row["size_human"], row["files"], ""])
        for row in data.get("top_files", []):
            w.writerow(["文件", row["path"], row["size"], row["size_human"], "", row["mtime"]])
    return {"ok": True, "md": str(md_path), "csv": str(csv_path)}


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
        return {
            "plugin": PLUGIN,
            "version": META["version"],
            "data_dir": str(tb.DATA_DIR),
            "report_dir": str(REPORT_DIR),
            "max_files": MAX_FILES_DEFAULT,
            "note": "只读统计：不会修改、移动或删除任何文件",
        }

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        body = await _body(request)
        root_s = str(body.get("root", "")).strip()
        if not root_s:
            raise HTTPException(400, "请填写要扫描的目录绝对路径")
        root, err = tb.check_target(root_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        if not root.is_dir():
            raise HTTPException(400, "请选择一个目录，而不是文件")
        result = scan_root(root, body.get("max_files", MAX_FILES_DEFAULT),
                           body.get("top_n", TOP_N_DEFAULT))
        tb.Store(CACHE_STORE).save(result)
        tb.audit(PLUGIN, "scan", root=str(root), files=result["summary"]["files"],
                 total=result["summary"]["total_size"])
        return result

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        data = tb.Store(CACHE_STORE).load()
        if not data or not data.get("root"):
            raise HTTPException(400, "还没有可导出的扫描结果，请先扫描")
        paths = export_report(data)
        tb.audit(PLUGIN, "export", **paths)
        return paths

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        (p / "a.txt").write_text("x" * 100, encoding="utf-8")
        (p / "sub").mkdir()
        (p / "sub" / "b.bin").write_bytes(b"y" * 300)
        print(scan_root(p, top_n=5))
