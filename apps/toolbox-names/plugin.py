"""toolbox-names · 文件名体检（WebLauncher 原生插件）

只读扫描文件名：Windows 非法字符、保留名、尾点/尾空格、超长、同目录大小写重名等，
给出分级建议并导出 CSV/Markdown。不会改名、不会改动任何文件。
"""
from __future__ import annotations

import csv
import datetime as _dt
import sys
from collections import Counter, defaultdict
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-names"
REPORT_DIR = tb.DATA_DIR / "reports"
CACHE_STORE = "names_last_scan"
MAX_FILES = 50000
INVALID_CHARS = set('<>:"/\\|?*')
RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} | {"lpt%d" % i for i in range(1, 10)}

ISSUE_LABELS = {
    "ILLEGAL_CHAR": ("非法字符", "error"),
    "TRAILING_DOT_SPACE": ("尾点/尾空格", "error"),
    "RESERVED_NAME": ("Windows 保留名", "error"),
    "NAME_TOO_LONG": ("文件名超长", "error"),
    "PATH_TOO_LONG": ("完整路径超长", "error"),
    "DUP_CASE": ("同目录大小写重名", "error"),
    "LEADING_SPACE": ("开头空格", "warn"),
    "DOUBLE_SPACE": ("连续空格", "warn"),
    "CONTROL_CHAR": ("控制字符", "error"),
    "DOT_PREFIX": ("点开头（隐藏）", "info"),
    "NON_ASCII": ("含非 ASCII 字符", "info"),
    "TRAILING_UNDERSCORE": ("下划线结尾", "info"),
}

META = {
    "title": "文件名体检",
    "description": "只读检查 Windows 非法字符、保留名、尾点空格、超长路径与同目录大小写重名，导出 CSV/Markdown",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🪪",
}


def audit_name(path: Path) -> list:
    name = path.name
    issues = []
    if any(ch in INVALID_CHARS or ord(ch) < 32 for ch in name):
        issues.append("ILLEGAL_CHAR")
    if any(ord(ch) < 32 for ch in name):
        issues.append("CONTROL_CHAR")
    if name != name.rstrip(" ."):
        issues.append("TRAILING_DOT_SPACE")
    if name != name.lstrip():
        issues.append("LEADING_SPACE")
    if "  " in name:
        issues.append("DOUBLE_SPACE")
    stem = name.split(".")[0].lower()
    if stem in RESERVED:
        issues.append("RESERVED_NAME")
    if len(name) > 255:
        issues.append("NAME_TOO_LONG")
    try:
        if len(str(path)) > 259:
            issues.append("PATH_TOO_LONG")
    except OSError:
        pass
    if name.startswith("."):
        issues.append("DOT_PREFIX")
    if any(ord(ch) > 127 for ch in name):
        issues.append("NON_ASCII")
    if name.endswith("_"):
        issues.append("TRAILING_UNDERSCORE")
    return issues


def scan_root(root: Path, recursive: bool = True, max_files: int = MAX_FILES) -> dict:
    max_files = max(1, min(int(max_files or MAX_FILES), 500000))
    if root.is_file():
        files = [root]
        stats = {"truncated": False, "elapsed": 0.0}
    elif recursive:
        files, _dirs, stats = tb.walk_files(root, max_files=max_files, time_budget=25.0)
    else:
        files, stats = [], {"truncated": False, "elapsed": 0.0}
        try:
            for p in sorted(root.iterdir(), key=lambda x: x.name.lower()):
                if p.is_file():
                    files.append(p)
                    if len(files) >= max_files:
                        stats["truncated"] = True
                        break
        except OSError:
            pass

    rows = []
    by_code = Counter()
    for f in files:
        issues = audit_name(f)
        if not issues:
            continue
        try:
            size = f.stat().st_size
        except OSError:
            size = 0
        for code in issues:
            by_code[code] += 1
        rows.append({"path": str(f), "name": f.name, "dir": str(f.parent),
                     "size": size, "size_human": tb.human_size(size),
                     "issues": issues})

    # 同目录大小写重名
    groups = defaultdict(list)
    for f in files:
        groups[(str(f.parent).lower(), f.name.lower())].append(f)
    dup_paths = set()
    for items in groups.values():
        if len(items) > 1:
            for f in items:
                dup_paths.add(str(f))
    if dup_paths:
        index = {r["path"]: r for r in rows}
        for p in dup_paths:
            row = index.get(p)
            if row is None:
                row = {"path": p, "name": Path(p).name, "dir": str(Path(p).parent),
                       "size": 0, "size_human": "0 B", "issues": []}
                rows.append(row)
                index[p] = row
            if "DUP_CASE" not in row["issues"]:
                row["issues"].append("DUP_CASE")
                by_code["DUP_CASE"] += 1

    rows.sort(key=lambda r: (-len(r["issues"]), r["path"].lower()))
    errors = sum(1 for r in rows if any(ISSUE_LABELS.get(c, ("", "info"))[1] == "error" for c in r["issues"]))
    warns = sum(1 for r in rows if any(ISSUE_LABELS.get(c, ("", "info"))[1] == "warn" for c in r["issues"]))
    return {
        "root": str(root),
        "summary": {"scanned": len(files), "issue_files": len(rows),
                    "error_files": errors, "warn_files": warns,
                    "by_code": dict(by_code),
                    "truncated": bool(stats.get("truncated")),
                    "elapsed": stats.get("elapsed", 0)},
        "rows": rows[:5000],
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
                "labels": {k: v[0] for k, v in ISSUE_LABELS.items()},
                "levels": {k: v[1] for k, v in ISSUE_LABELS.items()},
                "report_dir": str(REPORT_DIR), "max_files": MAX_FILES,
                "note": "只读体检：不会改名或改动任何文件"}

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
        result = scan_root(root, bool(b.get("recursive", True)),
                           b.get("max_files", MAX_FILES))
        tb.Store(CACHE_STORE).save(result)
        tb.audit(PLUGIN, "scan", root=str(root), scanned=result["summary"]["scanned"],
                 issues=result["summary"]["issue_files"])
        return result

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        cache = tb.Store(CACHE_STORE).load()
        if not cache or not cache.get("rows"):
            raise HTTPException(400, "还没有可导出的体检结果，请先扫描")
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        md_path = REPORT_DIR / ("names_%s.md" % stamp)
        csv_path = REPORT_DIR / ("names_%s.csv" % stamp)
        s = cache.get("summary", {})
        lines = ["# 文件名体检报告", "", "- 生成时间：%s" % cache.get("generated", ""),
                 "- 扫描目录：`%s`" % cache.get("root", ""),
                 "- 扫描文件：%d，有问题：%d（错误 %d / 提醒 %d）" % (
                     s.get("scanned", 0), s.get("issue_files", 0),
                     s.get("error_files", 0), s.get("warn_files", 0)),
                 "", "## 问题分布", ""]
        for code, n in sorted(s.get("by_code", {}).items(), key=lambda kv: -kv[1]):
            lines.append("- `%s` %s：%d" % (code, ISSUE_LABELS.get(code, ("", ""))[0], n))
        lines += ["", "## 明细", "", "| 级别 | 文件 | 问题 |", "| --- | --- | --- |"]
        for row in cache.get("rows", []):
            level = "错误" if any(ISSUE_LABELS.get(c, ("", "info"))[1] == "error" for c in row["issues"]) else "提醒"
            lines.append("| %s | `%s` | %s |" % (
                level, row["path"], "、".join(ISSUE_LABELS.get(c, (c, ""))[0] for c in row["issues"])))
        lines += ["", "---", "", "由 WebLauncher · 文件名体检生成（只读报告）", ""]
        md_path.write_text("\n".join(lines), encoding="utf-8")
        with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["路径", "文件名", "目录", "大小", "问题码", "问题说明", "级别"])
            for row in cache.get("rows", []):
                levels = {ISSUE_LABELS.get(c, ("", "info"))[1] for c in row["issues"]}
                w.writerow([row["path"], row["name"], row["dir"], row["size"],
                            "|".join(row["issues"]),
                            "|".join(ISSUE_LABELS.get(c, (c, ""))[0] for c in row["issues"]),
                            "错误" if "error" in levels else ("提醒" if "warn" in levels else "提示")])
        tb.audit(PLUGIN, "export", md=str(md_path), csv=str(csv_path))
        return {"ok": True, "md": str(md_path), "csv": str(csv_path)}

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        for n in ("normal.txt", "a  b.md", ".hidden", "中文名.txt", "under_.txt"):
            (p / n).write_text("x", encoding="utf-8")
        print(scan_root(p)["summary"])
