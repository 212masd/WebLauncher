"""toolbox-regex · 正则试验台（WebLauncher 原生插件）

后端 Python re 引擎：匹配、分组、替换预览、错误定位。纯计算，不读写文件、不联网。
输入长度与匹配数量都有上限，避免误粘贴超大文本拖慢服务。
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-regex"
MAX_TEXT = 200000
MAX_PATTERN = 2000
MAX_MATCHES = 1000
FLAG_MAP = {"i": re.IGNORECASE, "m": re.MULTILINE, "s": re.DOTALL, "x": re.VERBOSE}

META = {
    "title": "正则试验台",
    "description": "Python re 匹配/分组/替换预览，支持 i m s x 标志与错误定位；纯计算，不读写文件",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🪄",
}


def compile_pattern(pattern: str, flags: str):
    bits = 0
    for ch in str(flags or ""):
        if ch in FLAG_MAP:
            bits |= FLAG_MAP[ch]
    return re.compile(pattern, bits)


def test_pattern(pattern: str, text: str, flags: str = "", max_matches: int = MAX_MATCHES) -> dict:
    started = time.time()
    try:
        rx = compile_pattern(pattern, flags)
    except re.error as e:
        return {"ok": False, "error": {"msg": e.msg, "pos": getattr(e, "pos", 0)},
                "matches": [], "count": 0}
    max_matches = max(1, min(int(max_matches or MAX_MATCHES), MAX_MATCHES))
    matches = []
    truncated = False
    for m in rx.finditer(text):
        named = m.groupdict()
        matches.append({
            "start": m.start(), "end": m.end(), "text": m.group(0),
            "groups": list(m.groups()),
            "named": {k: v for k, v in named.items()},
            "line": text.count("\n", 0, m.start()) + 1,
        })
        if len(matches) >= max_matches:
            truncated = True
            break
    return {"ok": True, "matches": matches, "count": len(matches),
            "truncated": truncated, "elapsed_ms": round((time.time() - started) * 1000, 2),
            "group_count": rx.groups}


def replace_pattern(pattern: str, replacement: str, text: str, flags: str = "",
                    count: int = 0) -> dict:
    try:
        rx = compile_pattern(pattern, flags)
    except re.error as e:
        return {"ok": False, "error": {"msg": e.msg, "pos": getattr(e, "pos", 0)}}
    count = max(0, min(int(count or 0), 100000))
    try:
        output, n = rx.subn(replacement, text, count=count)
    except re.error as e:
        return {"ok": False, "error": {"msg": e.msg, "pos": getattr(e, "pos", 0)}}
    return {"ok": True, "output": output[:300000], "replaced": n,
            "truncated": len(output) > 300000}


def create_router():
    from fastapi import APIRouter, HTTPException

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _inputs(b: dict) -> tuple:
        pattern = b.get("pattern")
        text = b.get("text")
        if not isinstance(pattern, str) or not pattern:
            raise HTTPException(400, "请填写正则表达式")
        if len(pattern) > MAX_PATTERN:
            raise HTTPException(400, "正则表达式过长（上限 %d 字符）" % MAX_PATTERN)
        if not isinstance(text, str):
            text = ""
        if len(text) > MAX_TEXT:
            raise HTTPException(400, "文本过长（上限 %d 字符），请先截取" % MAX_TEXT)
        return pattern, text, str(b.get("flags") or "")

    @r.get("/env")
    def env():
        return {"plugin": PLUGIN, "version": META["version"],
                "flags": {"i": "忽略大小写", "m": "多行", "s": "点号匹配换行", "x": "忽略空白与注释"},
                "max_text": MAX_TEXT, "max_matches": MAX_MATCHES,
                "note": "纯计算：不读写文件、不联网"}

    @r.post("/test")
    async def test(request: Request):
        tb.require_session(request)
        b = await _body(request)
        pattern, text, flags = _inputs(b)
        result = test_pattern(pattern, text, flags, b.get("max_matches", MAX_MATCHES))
        tb.audit(PLUGIN, "test", pattern=pattern[:80], count=result.get("count", 0),
                 ok=result["ok"])
        return result

    @r.post("/replace")
    async def replace(request: Request):
        tb.require_session(request)
        b = await _body(request)
        pattern, text, flags = _inputs(b)
        replacement = b.get("replacement")
        if not isinstance(replacement, str):
            replacement = ""
        result = replace_pattern(pattern, replacement, text, flags, b.get("count", 0))
        tb.audit(PLUGIN, "replace", pattern=pattern[:80], replaced=result.get("replaced", 0),
                 ok=result["ok"])
        return result

    @r.get("/examples")
    def examples():
        return {"examples": [
            {"title": "邮箱", "pattern": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "flags": ""},
            {"title": "IPv4", "pattern": r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "flags": ""},
            {"title": "日期 YYYY-MM-DD", "pattern": r"\b(\d{4})-(\d{2})-(\d{2})\b", "flags": ""},
            {"title": "HTML 标签", "pattern": r"<([a-zA-Z][\w-]*)(?:\s[^>]*)?>", "flags": ""},
            {"title": "重复单词", "pattern": r"\b(\w+)\s+\1\b", "flags": "i"},
            {"title": "中文", "pattern": r"[\u4e00-\u9fff]+", "flags": ""},
        ]}

    return r


if __name__ == "__main__":
    sample = "联系 a@b.com 或 c@d.cn；日期 2026-12-19。"
    print(test_pattern(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", sample)["count"])
    print(replace_pattern(r"(\d{4})-(\d{2})-(\d{2})", r"\3/\2/\1", sample)["output"])
    print(test_pattern(r"(", sample)["error"])
