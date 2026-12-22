"""toolbox-csv · CSV 体检台（WebLauncher 原生插件）

只读解析 CSV/TSV：识别编码与分隔符、检查列数不一致/空值/重复行、给出列级统计与预览，
支持导出 Markdown / JSON 报告。不修改源文件。
"""
from __future__ import annotations

import collections
import csv
import datetime as _dt
import io
import json
import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-csv"
REPORT_DIR = tb.DATA_DIR / "reports"
CACHE_STORE = "csv_last_scan"
MAX_BYTES = 50 * 1024 * 1024
MAX_ROWS = 200000
DELIMS = ",;\t|"

META = {
    "title": "CSV 体检台",
    "description": "识别编码/分隔符，检查列数不一致、空值、重复行，列级统计与预览，导出 MD/JSON（只读）",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "📑",
}


def sniff_delimiter(text: str) -> str:
    sample = text[:16384]
    try:
        return csv.Sniffer().sniff(sample, delimiters=DELIMS).delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in DELIMS}
        best = max(counts, key=counts.get)
        return best if counts[best] > 0 else ","


def analyze_csv(path: Path, encoding: str = "auto", delimiter: str = "auto",
                has_header: bool = True, max_rows: int = MAX_ROWS) -> dict:
    max_rows = max(1, min(int(max_rows or MAX_ROWS), 1000000))
    raw = path.read_bytes()[:MAX_BYTES]
    if encoding and encoding != "auto":
        text = raw.decode(encoding, errors="replace")
        enc = encoding
    else:
        text, enc = None, "auto"
        for candidate in ("utf-8-sig", "utf-8", "gbk", "cp936"):
            try:
                text = raw.decode(candidate)
                enc = candidate
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = raw.decode("utf-8", errors="replace")
            enc = "utf-8(replace)"
    if delimiter and delimiter != "auto":
        delim = delimiter
    else:
        delim = sniff_delimiter(text)

    reader = csv.reader(io.StringIO(text), delimiter=delim)
    all_rows = []
    truncated = False
    for row in reader:
        all_rows.append(row)
        if len(all_rows) > max_rows + 1:
            truncated = True
            all_rows = all_rows[:max_rows + 1]
            break

    header = all_rows[0] if all_rows and has_header else []
    data_rows = all_rows[1:] if has_header else all_rows
    if not header:
        width = max((len(r) for r in data_rows), default=0)
        header = ["col_%d" % (i + 1) for i in range(width)]
    else:
        width = len(header)
        if data_rows:
            width = max(width, max(len(r) for r in data_rows))
        if width > len(header):
            header = header + ["col_%d" % (i + 1) for i in range(len(header), width)]

    inconsistent = 0
    empty_cells = 0
    row_counter = collections.Counter()
    col_empty = [0] * width
    col_top = [collections.Counter() for _ in range(width)]
    col_numeric = [0] * width
    col_nonempty = [0] * width
    col_min = [None] * width
    col_max = [None] * width
    col_sum = [0.0] * width
    col_maxlen = [0] * width

    for row in data_rows:
        if len(row) != width:
            inconsistent += 1
        row_counter[tuple(row)] += 1
        for i in range(width):
            val = row[i] if i < len(row) else ""
            if val == "":
                empty_cells += 1
                col_empty[i] += 1
                continue
            col_nonempty[i] += 1
            col_maxlen[i] = max(col_maxlen[i], len(val))
            col_top[i][val[:80]] += 1
            try:
                num = float(val.replace(",", "").strip())
                col_numeric[i] += 1
                col_sum[i] += num
                col_min[i] = num if col_min[i] is None else min(col_min[i], num)
                col_max[i] = num if col_max[i] is None else max(col_max[i], num)
            except ValueError:
                pass

    columns = []
    for i in range(width):
        nonempty = col_nonempty[i]
        numeric = col_numeric[i]
        col = {
            "index": i, "name": header[i] if i < len(header) else "col_%d" % (i + 1),
            "empty": col_empty[i], "nonempty": nonempty,
            "unique": len(col_top[i]), "max_length": col_maxlen[i],
            "top": [{"value": k, "count": v} for k, v in col_top[i].most_common(5)],
        }
        if nonempty and numeric >= max(1, int(nonempty * 0.8)):
            col["numeric"] = {"count": numeric, "min": col_min[i], "max": col_max[i],
                              "avg": round(col_sum[i] / numeric, 4)}
        columns.append(col)

    duplicates = sum(n - 1 for n in row_counter.values() if n > 1)
    return {
        "path": str(path), "size": len(raw), "size_human": tb.human_size(len(raw)),
        "encoding": enc, "delimiter": delim, "has_header": bool(has_header),
        "summary": {
            "rows": len(data_rows), "columns": width, "inconsistent": inconsistent,
            "empty_cells": empty_cells, "duplicate_rows": duplicates,
            "truncated": truncated, "bytes_read": len(raw),
        },
        "columns": columns,
        "preview": data_rows[:20],
        "header": header,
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
        return {"plugin": PLUGIN, "version": META["version"], "delims": list(DELIMS),
                "max_mb": MAX_BYTES // (1024 * 1024), "max_rows": MAX_ROWS,
                "report_dir": str(REPORT_DIR), "note": "只读分析：不会修改源文件"}

    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)
        b = await _body(request)
        path_s = str(b.get("path", "")).strip()
        if not path_s:
            raise HTTPException(400, "请填写 CSV 文件的绝对路径")
        path, err = tb.check_target(path_s, must_exist=True)
        if err:
            raise HTTPException(400, err)
        if not path.is_file():
            raise HTTPException(400, "请选择一个 CSV/TSV 文件")
        try:
            result = analyze_csv(path, str(b.get("encoding") or "auto"),
                                 str(b.get("delimiter") or "auto"),
                                 bool(b.get("has_header", True)),
                                 b.get("max_rows", MAX_ROWS))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, "解析失败：%s: %s" % (type(e).__name__, e))
        tb.Store(CACHE_STORE).save(result)
        tb.audit(PLUGIN, "scan", path=str(path), rows=result["summary"]["rows"],
                 columns=result["summary"]["columns"])
        return result

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        b = await _body(request)
        cache = tb.Store(CACHE_STORE).load()
        if not cache or not cache.get("path"):
            raise HTTPException(400, "还没有可导出的结果，请先扫描")
        fmt = str(b.get("format") or "md").lower()
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        if fmt == "json":
            target = REPORT_DIR / ("csv_report_%s.json" % stamp)
            target.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            target = REPORT_DIR / ("csv_report_%s.md" % stamp)
            s = cache.get("summary", {})
            lines = ["# CSV 体检报告", "", "- 文件：`%s`" % cache.get("path", ""),
                     "- 编码：%s，分隔符：`%s`，表头：%s" % (
                         cache.get("encoding"), cache.get("delimiter"),
                         "有" if cache.get("has_header") else "无"),
                     "- 数据行：%d，列数：%d，列数不一致：%d，空单元格：%d，重复行：%d" % (
                         s.get("rows", 0), s.get("columns", 0), s.get("inconsistent", 0),
                         s.get("empty_cells", 0), s.get("duplicate_rows", 0)),
                     "", "## 列统计", "", "| # | 列名 | 非空 | 空值 | 唯一值 | 最长 | Top 值 |",
                     "| ---: | --- | ---: | ---: | ---: | ---: | --- |"]
            for col in cache.get("columns", []):
                top = "；".join("%s(%d)" % (x["value"], x["count"]) for x in col.get("top", []))
                lines.append("| %d | %s | %d | %d | %d | %d | %s |" % (
                    col["index"] + 1, col["name"], col["nonempty"], col["empty"],
                    col["unique"], col["max_length"], top))
            lines += ["", "## 预览（前 20 行）", ""]
            header = cache.get("header") or []
            lines.append("| " + " | ".join(str(x) for x in header) + " |")
            lines.append("|" + " --- |" * len(header))
            for row in cache.get("preview", []):
                lines.append("| " + " | ".join(str(x).replace("|", "\\|") for x in row) + " |")
            lines += ["", "---", "", "由 WebLauncher · CSV 体检台生成（只读报告）", ""]
            target.write_text("\n".join(lines), encoding="utf-8")
        tb.audit(PLUGIN, "export", path=str(target), format=fmt)
        return {"ok": True, "path": str(target), "format": fmt}

    return r


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "demo.csv"
        p.write_text("name,age,city\nAlice,30,SH\nBob,,BJ\nBob,,BJ\n", encoding="utf-8")
        res = analyze_csv(p)
        print(res["summary"], res["columns"][1])
