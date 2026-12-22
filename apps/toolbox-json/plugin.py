"""toolbox-json · JSON 工作台（WebLauncher 原生插件）

校验 / 格式化 / 压缩 JSON，统计结构（节点、深度、类型分布、重复键），可保存格式化结果到
data/toolbox/reports/。读取文件时只读，不修改源文件。
"""
from __future__ import annotations

import datetime as _dt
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

PLUGIN = "toolbox-json"
REPORT_DIR = tb.DATA_DIR / "reports"
MAX_CHARS = 5 * 1024 * 1024
MAX_OUTPUT = 300000

META = {
    "title": "JSON 工作台",
    "description": "校验/格式化/压缩 JSON，统计节点、深度、类型分布与重复键，结果可保存到 reports（只读源文件）",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🧾",
}


def parse_json(text: str):
    """返回 (data, error, duplicate_keys)。error 为 None 表示成功。"""
    duplicates = []

    def hook(pairs):
        seen = set()
        for k, _v in pairs:
            if k in seen:
                duplicates.append(k)
            seen.add(k)
        return dict(pairs)

    try:
        data = json.loads(text, object_pairs_hook=hook)
    except json.JSONDecodeError as e:
        return None, {"msg": e.msg, "line": e.lineno, "column": e.colno,
                      "pos": e.pos}, duplicates[:100]
    except Exception as e:  # noqa: BLE001
        return None, {"msg": str(e), "line": 0, "column": 0, "pos": 0}, duplicates[:100]
    return data, None, duplicates[:100]


def collect_stats(data) -> dict:
    counts = {"objects": 0, "arrays": 0, "strings": 0, "numbers": 0,
              "booleans": 0, "nulls": 0, "keys": 0}
    max_depth = 0
    nodes = 0
    stack = [(data, 1)]
    while stack:
        node, depth = stack.pop()
        nodes += 1
        max_depth = max(max_depth, depth)
        if isinstance(node, dict):
            counts["objects"] += 1
            counts["keys"] += len(node)
            for v in node.values():
                stack.append((v, depth + 1))
        elif isinstance(node, list):
            counts["arrays"] += 1
            for v in node:
                stack.append((v, depth + 1))
        elif isinstance(node, str):
            counts["strings"] += 1
        elif isinstance(node, bool):
            counts["booleans"] += 1
        elif node is None:
            counts["nulls"] += 1
        elif isinstance(node, (int, float)):
            counts["numbers"] += 1
    root_type = ("object" if isinstance(data, dict) else
                 "array" if isinstance(data, list) else
                 "string" if isinstance(data, str) else
                 "number" if isinstance(data, (int, float)) and not isinstance(data, bool) else
                 "boolean" if isinstance(data, bool) else "null")
    return {"nodes": nodes, "max_depth": max_depth, "root_type": root_type,
            "types": counts,
            "top_keys": list(data.keys())[:50] if isinstance(data, dict) else [],
            "array_length": len(data) if isinstance(data, list) else None}


def _limit(text: str) -> tuple:
    return text[:MAX_OUTPUT], len(text) > MAX_OUTPUT


def create_router():
    from fastapi import APIRouter, HTTPException

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _get_text(b: dict) -> tuple:
        text = b.get("text")
        if isinstance(text, str) and text.strip():
            return text, "text"
        path_s = str(b.get("path") or "").strip()
        if path_s:
            path, err = tb.check_target(path_s, must_exist=True, allow_dangerous=True)
            if err:
                raise HTTPException(400, err)
            if not path.is_file():
                raise HTTPException(400, "请选择 JSON 文件")
            try:
                raw = path.read_bytes()
            except OSError as e:
                raise HTTPException(400, "读取失败：%s" % e)
            if len(raw) > MAX_CHARS:
                raise HTTPException(400, "文件超过 %d MB，请先拆分" % (MAX_CHARS // (1024 * 1024)))
            return tb.read_text_smart(path, limit=MAX_CHARS)[0], str(path)
        raise HTTPException(400, "请粘贴 JSON 文本或填写文件路径")

    @r.get("/env")
    def env():
        return {"plugin": PLUGIN, "version": META["version"],
                "max_mb": MAX_CHARS // (1024 * 1024), "report_dir": str(REPORT_DIR),
                "note": "只读源文件；保存只写到 data/toolbox/reports"}

    @r.post("/analyze")
    async def analyze(request: Request):
        tb.require_session(request)
        b = await _body(request)
        text, source = _get_text(b)
        if len(text) > MAX_CHARS:
            raise HTTPException(400, "文本超过 %d MB，请先拆分" % (MAX_CHARS // (1024 * 1024)))
        data, error, duplicates = parse_json(text)
        if error:
            return {"ok": False, "source": source, "error": error,
                    "chars": len(text)}
        stats = collect_stats(data)
        pretty = json.dumps(data, ensure_ascii=False, indent=2)
        compact = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        pretty_out, pretty_trunc = _limit(pretty)
        compact_out, compact_trunc = _limit(compact)
        tb.audit(PLUGIN, "analyze", source=source, chars=len(text),
                 nodes=stats["nodes"])
        return {"ok": True, "source": source, "chars": len(text),
                "stats": stats, "duplicate_keys": duplicates,
                "pretty": pretty_out, "pretty_truncated": pretty_trunc,
                "compact": compact_out, "compact_truncated": compact_trunc,
                "generated": tb.now_str()}

    @r.post("/format")
    async def format_json(request: Request):
        tb.require_session(request)
        b = await _body(request)
        text, source = _get_text(b)
        data, error, duplicates = parse_json(text)
        if error:
            return {"ok": False, "error": error, "duplicates": duplicates}
        indent = b.get("indent", 2)
        try:
            indent = max(0, min(int(indent), 8))
        except (TypeError, ValueError):
            indent = 2
        sort_keys = bool(b.get("sort_keys", False))
        out = json.dumps(data, ensure_ascii=False, indent=indent or None,
                         sort_keys=sort_keys)
        out, truncated = _limit(out)
        tb.audit(PLUGIN, "format", source=source, indent=indent)
        return {"ok": True, "output": out, "truncated": truncated,
                "duplicates": duplicates}

    @r.post("/save")
    async def save(request: Request):
        tb.require_session(request)
        b = await _body(request)
        text = b.get("text")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(400, "没有可保存的内容，请先格式化")
        if len(text) > MAX_CHARS:
            raise HTTPException(400, "内容超过 %d MB，拒绝保存" % (MAX_CHARS // (1024 * 1024)))
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        name = str(b.get("filename") or "").strip()
        safe = "".join(ch for ch in name if ch.isalnum() or ch in ("-", "_", "."))[:60]
        if not safe:
            safe = "json_" + _dt.datetime.now().strftime("%Y%m%d_%H%M%S") + ".json"
        if not safe.lower().endswith(".json"):
            safe += ".json"
        target = REPORT_DIR / safe
        if target.exists():
            target = REPORT_DIR / (target.stem + "_" + _dt.datetime.now().strftime("%H%M%S") + ".json")
        target.write_text(text, encoding="utf-8")
        tb.audit(PLUGIN, "save", path=str(target), chars=len(text))
        return {"ok": True, "path": str(target)}

    return r


if __name__ == "__main__":
    sample = '{"a":1,"b":[true,null,"x"],"a":2}'
    data, err, dup = parse_json(sample)
    print(err, dup, collect_stats(data))
