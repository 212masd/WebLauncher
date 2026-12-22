"""toolbox-diff · 文本对比台（WebLauncher 原生插件）

按行 / 词 / 字符对比两段文本或两个文件，输出差异分段、统计与 unified diff，
可导出 HTML / Markdown 报告。只读文件，不修改任何内容。
"""
from __future__ import annotations

import datetime as _dt
import difflib
import html
import re
import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-diff"
REPORT_DIR = tb.DATA_DIR / "reports"
MAX_TEXT = 500000
MAX_FILE = 5 * 1024 * 1024
MAX_SEGMENTS = 3000
MODES = ("line", "word", "char")

META = {
    "title": "文本对比台",
    "description": "行/词/字符级差异对比，支持两段文本或两个文件，统计与 unified diff，导出 HTML/Markdown",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🆚",
}


def tokenize(text: str, mode: str) -> list:
    if mode == "line":
        return text.splitlines()
    if mode == "word":
        return re.findall(r"\S+|\s+", text)
    return list(text)


def compare_text(left: str, right: str, mode: str = "line",
                 ignore_case: bool = False, ignore_ws: bool = False) -> dict:
    if mode not in MODES:
        mode = "line"
    a = tokenize(left, mode)
    b = tokenize(right, mode)
    ka = [x.lower() for x in a] if ignore_case else list(a)
    kb = [x.lower() for x in b] if ignore_case else list(b)
    if ignore_ws:
        ka = [re.sub(r"\s+", " ", x).strip() for x in ka]
        kb = [re.sub(r"\s+", " ", x).strip() for x in kb]

    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    opcodes = sm.get_opcodes()
    segments = []
    stats = {"equal": 0, "delete": 0, "insert": 0, "replace": 0, "segments": len(opcodes)}
    truncated = False
    for tag, i1, i2, j1, j2 in opcodes:
        stats[tag] = stats.get(tag, 0) + max(i2 - i1, j2 - j1)
        if len(segments) >= MAX_SEGMENTS:
            truncated = True
            continue
        if mode == "line":
            left_part = "\n".join(a[i1:i2])
            right_part = "\n".join(b[j1:j2])
        else:
            left_part = "".join(a[i1:i2])
            right_part = "".join(b[j1:j2])
        segments.append({"tag": tag, "left": left_part, "right": right_part,
                         "left_range": [i1, i2], "right_range": [j1, j2]})

    unified = ""
    if mode == "line":
        unified = "\n".join(difflib.unified_diff(a, b, fromfile="左", tofile="右", lineterm=""))
        unified = unified[:300000]
    return {"mode": mode, "stats": stats, "segments": segments,
            "truncated": truncated, "unified": unified,
            "similarity": round(sm.ratio() * 100, 2),
            "left_tokens": len(a), "right_tokens": len(b)}


def read_file_text(path: Path) -> dict:
    raw = path.read_bytes()
    if len(raw) > MAX_FILE:
        raise ValueError("文件超过 %d MB，请先截取" % (MAX_FILE // (1024 * 1024)))
    text, enc = tb.read_text_smart(path, limit=MAX_FILE)
    return {"text": text[:MAX_TEXT], "encoding": enc, "size": len(raw),
            "truncated": len(text) > MAX_TEXT}


def create_router():
    from fastapi import APIRouter, HTTPException

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _compare(b: dict) -> dict:
        left = b.get("left")
        right = b.get("right")
        if not isinstance(left, str) or not isinstance(right, str):
            raise HTTPException(400, "left / right 必须是字符串")
        if len(left) > MAX_TEXT or len(right) > MAX_TEXT:
            raise HTTPException(400, "文本过长（上限 %d 字符）" % MAX_TEXT)
        return compare_text(left, right, str(b.get("mode") or "line"),
                            bool(b.get("ignore_case")), bool(b.get("ignore_ws")))

    @r.get("/env")
    def env():
        return {"plugin": PLUGIN, "version": META["version"], "modes": list(MODES),
                "max_text": MAX_TEXT, "max_file_mb": MAX_FILE // (1024 * 1024),
                "report_dir": str(REPORT_DIR), "note": "只读文件，不修改任何内容"}

    @r.post("/read")
    async def read(request: Request):
        tb.require_session(request)
        b = await _body(request)
        path_s = str(b.get("path", "")).strip()
        if not path_s:
            raise HTTPException(400, "请填写文件绝对路径")
        path, err = tb.check_target(path_s, must_exist=True, allow_dangerous=True)
        if err:
            raise HTTPException(400, err)
        if not path.is_file():
            raise HTTPException(400, "请选择文件")
        try:
            return read_file_text(path)
        except (ValueError, OSError) as e:
            raise HTTPException(400, str(e))

    @r.post("/compare")
    async def compare(request: Request):
        tb.require_session(request)
        result = _compare(await _body(request))
        tb.audit(PLUGIN, "compare", mode=result["mode"], similarity=result["similarity"])
        return result

    @r.post("/compare-files")
    async def compare_files(request: Request):
        tb.require_session(request)
        b = await _body(request)
        lp = str(b.get("left_path", "")).strip()
        rp = str(b.get("right_path", "")).strip()
        if not lp or not rp:
            raise HTTPException(400, "请填写左右两个文件路径")
        left_path, err = tb.check_target(lp, must_exist=True, allow_dangerous=True)
        if err:
            raise HTTPException(400, err)
        right_path, err = tb.check_target(rp, must_exist=True, allow_dangerous=True)
        if err:
            raise HTTPException(400, err)
        try:
            left, _enc1 = tb.read_text_smart(left_path, limit=MAX_FILE)
            right, _enc2 = tb.read_text_smart(right_path, limit=MAX_FILE)
        except OSError as e:
            raise HTTPException(400, "读取失败：%s" % e)
        payload = dict(b)
        payload["left"] = left[:MAX_TEXT]
        payload["right"] = right[:MAX_TEXT]
        result = _compare(payload)
        result["left_path"] = lp
        result["right_path"] = rp
        tb.audit(PLUGIN, "compare_files", left=lp, right=rp,
                 similarity=result["similarity"])
        return result

    @r.post("/export")
    async def export(request: Request):
        tb.require_session(request)
        b = await _body(request)
        result = _compare(b)
        fmt = str(b.get("format") or "html").lower()
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        if fmt == "md":
            target = REPORT_DIR / ("diff_%s.md" % stamp)
            lines = ["# 文本对比报告", "", "- 模式：%s，相似度：%s%%" % (
                result["mode"], result["similarity"]), "", "```diff", result["unified"], "```", ""]
            target.write_text("\n".join(lines), encoding="utf-8")
        else:
            target = REPORT_DIR / ("diff_%s.html" % stamp)
            rows = []
            for seg in result["segments"]:
                cls = {"equal": "eq", "delete": "del", "insert": "ins", "replace": "rep"}.get(seg["tag"], "eq")
                rows.append('<tr class="%s"><td>%s</td><td>%s</td></tr>' % (
                    cls, html.escape(seg["left"]).replace("\n", "<br>"),
                    html.escape(seg["right"]).replace("\n", "<br>")))
            page = ("<!DOCTYPE html><meta charset='utf-8'><title>文本对比报告</title>"
                    "<style>body{font-family:sans-serif;padding:20px}table{border-collapse:collapse;width:100%%}"
                    "td{border:1px solid #ddd;padding:6px;vertical-align:top;font-family:Consolas,monospace;font-size:12px;white-space:pre-wrap}"
                    ".eq{background:#fff}.del{background:#ffecec}.ins{background:#eaffea}.rep{background:#fff8e1}</style>"
                    "<h2>文本对比报告</h2><p>模式：%s，相似度：%s%%</p><table>%s</table>" % (
                        result["mode"], result["similarity"], "".join(rows)))
            target.write_text(page, encoding="utf-8")
        tb.audit(PLUGIN, "export", path=str(target), format=fmt)
        return {"ok": True, "path": str(target), "format": fmt}

    return r


if __name__ == "__main__":
    res = compare_text("hello\nworld\nfoo\n", "hello\nthere\nfoo\n", "line")
    print(res["stats"], res["similarity"])
    print(res["unified"])
