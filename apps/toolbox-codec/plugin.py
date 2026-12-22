"""toolbox-codec · 编解码百宝箱（WebLauncher 原生插件）

Base64 / Base64URL / URL / Hex / HTML 实体 / Unicode 转义 / ROT13 / 哈希 / JWT 解码。
纯计算，不读写文件、不联网；输入长度有上限。
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import html
import json
import sys
from pathlib import Path
from urllib.parse import quote, unquote

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-codec"
MAX_TEXT = 200000

OPS = [
    {"id": "base64_encode", "group": "Base64", "label": "Base64 编码"},
    {"id": "base64_decode", "group": "Base64", "label": "Base64 解码"},
    {"id": "base64url_encode", "group": "Base64", "label": "Base64URL 编码"},
    {"id": "base64url_decode", "group": "Base64", "label": "Base64URL 解码"},
    {"id": "url_encode", "group": "URL", "label": "URL 编码"},
    {"id": "url_decode", "group": "URL", "label": "URL 解码"},
    {"id": "hex_encode", "group": "Hex", "label": "Hex 编码"},
    {"id": "hex_decode", "group": "Hex", "label": "Hex 解码"},
    {"id": "html_encode", "group": "HTML", "label": "HTML 实体编码"},
    {"id": "html_decode", "group": "HTML", "label": "HTML 实体解码"},
    {"id": "unicode_escape", "group": "Unicode", "label": "Unicode 转义"},
    {"id": "unicode_unescape", "group": "Unicode", "label": "Unicode 反转义"},
    {"id": "rot13", "group": "其他", "label": "ROT13"},
    {"id": "md5", "group": "哈希", "label": "MD5"},
    {"id": "sha1", "group": "哈希", "label": "SHA-1"},
    {"id": "sha256", "group": "哈希", "label": "SHA-256"},
    {"id": "jwt_decode", "group": "其他", "label": "JWT 解码（不验签）"},
]
OP_IDS = {x["id"] for x in OPS}

META = {
    "title": "编解码百宝箱",
    "description": "Base64/URL/Hex/HTML/Unicode/ROT13/哈希/JWT 解码，纯计算、不读写文件",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🧰",
}


def _b64decode(text: str, urlsafe: bool = False) -> bytes:
    s = "".join(text.split())
    s += "=" * (-len(s) % 4)
    try:
        return (base64.urlsafe_b64decode(s) if urlsafe else base64.b64decode(s, validate=True))
    except (binascii.Error, ValueError) as e:
        raise ValueError("Base64 解码失败：%s" % e)


def convert(op: str, text: str) -> dict:
    if op not in OP_IDS:
        raise ValueError("不支持的操作：%s" % op)
    if len(text) > MAX_TEXT:
        raise ValueError("输入过长（上限 %d 字符）" % MAX_TEXT)
    note = ""
    if op == "base64_encode":
        out = base64.b64encode(text.encode("utf-8")).decode("ascii")
    elif op == "base64_decode":
        raw = _b64decode(text)
        try:
            out = raw.decode("utf-8")
        except UnicodeDecodeError:
            out = raw.hex()
            note = "解码结果不是 UTF-8 文本，已显示 Hex"
    elif op == "base64url_encode":
        out = base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")
    elif op == "base64url_decode":
        raw = _b64decode(text, urlsafe=True)
        try:
            out = raw.decode("utf-8")
        except UnicodeDecodeError:
            out = raw.hex()
            note = "解码结果不是 UTF-8 文本，已显示 Hex"
    elif op == "url_encode":
        out = quote(text, safe="")
    elif op == "url_decode":
        out = unquote(text)
    elif op == "hex_encode":
        out = text.encode("utf-8").hex()
    elif op == "hex_decode":
        s = "".join(text.split()).replace("0x", "").replace("0X", "")
        try:
            raw = bytes.fromhex(s)
        except ValueError as e:
            raise ValueError("Hex 解码失败：%s" % e)
        try:
            out = raw.decode("utf-8")
        except UnicodeDecodeError:
            out = raw.decode("utf-8", errors="replace")
            note = "解码结果包含非 UTF-8 字节，已用替换符显示"
    elif op == "html_encode":
        out = html.escape(text, quote=True)
    elif op == "html_decode":
        out = html.unescape(text)
    elif op == "unicode_escape":
        out = text.encode("unicode_escape").decode("ascii")
    elif op == "unicode_unescape":
        try:
            out = codecs.decode(text.encode("utf-8"), "unicode_escape")
        except Exception as e:  # noqa: BLE001
            raise ValueError("Unicode 反转义失败：%s" % e)
    elif op == "rot13":
        out = codecs.encode(text, "rot13")
    elif op in ("md5", "sha1", "sha256"):
        out = hashlib.new(op, text.encode("utf-8")).hexdigest()
        note = "对 UTF-8 编码后的文本计算"
    elif op == "jwt_decode":
        parts = text.strip().split(".")
        if len(parts) < 2:
            raise ValueError("JWT 至少需要 header.payload 两段")
        decoded = {}
        for name, seg in zip(("header", "payload"), parts[:2]):
            raw = _b64decode(seg, urlsafe=True)
            try:
                decoded[name] = json.loads(raw.decode("utf-8"))
            except Exception:  # noqa: BLE001
                decoded[name] = raw.decode("utf-8", errors="replace")
        out = json.dumps(decoded, ensure_ascii=False, indent=2)
        note = "仅解码，未验证签名；请勿把敏感 token 粘贴到不可信环境"
    else:
        raise ValueError("不支持的操作：%s" % op)
    return {"ok": True, "op": op, "output": out[:500000],
            "truncated": len(out) > 500000, "note": note}


def create_router():
    from fastapi import APIRouter, HTTPException

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @r.get("/ops")
    def ops():
        return {"ops": OPS, "max_text": MAX_TEXT}

    @r.get("/env")
    def env():
        return {"plugin": PLUGIN, "version": META["version"],
                "ops": [x["id"] for x in OPS], "max_text": MAX_TEXT,
                "note": "纯计算：不读写文件、不联网"}

    @r.post("/convert")
    async def do_convert(request: Request):
        tb.require_session(request)
        b = await _body(request)
        op = str(b.get("op") or "")
        text = b.get("text")
        if not isinstance(text, str):
            text = ""
        try:
            result = convert(op, text)
        except ValueError as e:
            raise HTTPException(400, str(e))
        tb.audit(PLUGIN, "convert", op=op, length=len(text))
        return result

    return r


if __name__ == "__main__":
    print(convert("base64_encode", "你好 WebLauncher"))
    print(convert("base64_decode", "5L2g5aW9IFdlYkxhdW5jaGVy"))
    print(convert("url_encode", "a b/中"))
    print(convert("unicode_unescape", "\\u4f60\\u597d"))
    print(convert("sha256", "abc"))
