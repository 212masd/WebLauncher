"""toolbox-secret · 口令工坊（WebLauncher 原生插件）

用 secrets 生成高强度随机密码 / 口令短语，并评估密码强度与常见风险。
生成的密码只在本次响应中返回，不落盘、不写审计明文、不记录到日志。
"""
from __future__ import annotations

import math
import secrets
import string
import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-secret"
MAX_LENGTH = 128
MAX_COUNT = 50
AMBIGUOUS = set("O0Il1|`'\"")
SYMBOLS = "!@#$%^&*()-_=+[]{};:,.?/"

WORDS = (
    "apple river cloud stone light happy green music tiger ocean sugar piano "
    "window garden silver rocket coffee planet orange purple yellow forest "
    "bridge candle dragon flower guitar island jacket kettle ladder magnet "
    "needle object pencil quartz rabbit saddle temple umbrella valley wallet "
    "yonder zephyr anchor basket camera dolphin eagle falcon glacier hammer "
    "igloo jungle koala lemon meadow nectar olive parrot quiver rainbow "
    "sunset turtle violin wizard xylophone yogurt zebra amber bronze copper "
    "dawn dusk ember frost honey ivory jade krypton lunar meteor north orbit "
    "pearl quiet royal solar thunder urban violet wave xenon young zenith"
).split()

COMMON = {
    "123456", "password", "12345678", "qwerty", "123456789", "12345", "1234",
    "111111", "1234567", "dragon", "123123", "baseball", "abc123", "football",
    "monkey", "letmein", "shadow", "master", "666666", "qwertyuiop", "123321",
    "passw0rd", "admin", "welcome", "iloveyou", "sunshine", "princess",
}

META = {
    "title": "口令工坊",
    "description": "secrets 生成高强度密码/口令短语，评估熵与破解耗时、常见风险；生成结果不落盘",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🔑",
}


def _pools(upper: bool, lower: bool, digits: bool, symbols: bool,
           exclude_ambiguous: bool) -> list:
    pools = []
    if upper:
        pools.append(string.ascii_uppercase)
    if lower:
        pools.append(string.ascii_lowercase)
    if digits:
        pools.append(string.digits)
    if symbols:
        pools.append(SYMBOLS)
    if exclude_ambiguous:
        pools = ["".join(ch for ch in p if ch not in AMBIGUOUS) for p in pools]
    return [p for p in pools if p]


def generate_passwords(length: int = 20, count: int = 5, upper: bool = True,
                       lower: bool = True, digits: bool = True, symbols: bool = True,
                       exclude_ambiguous: bool = True) -> list:
    length = max(4, min(int(length or 20), MAX_LENGTH))
    count = max(1, min(int(count or 5), MAX_COUNT))
    pools = _pools(upper, lower, digits, symbols, exclude_ambiguous)
    if not pools:
        raise ValueError("至少选择一类字符")
    if length < len(pools):
        raise ValueError("长度至少为 %d 才能包含所有已选字符类" % len(pools))
    pool = "".join(pools)
    rng = secrets.SystemRandom()
    out = []
    for _ in range(count):
        chars = [rng.choice(p) for p in pools]
        while len(chars) < length:
            chars.append(rng.choice(pool))
        rng.shuffle(chars)
        out.append("".join(chars[:length]))
    return out


def generate_passphrase(words: int = 4, sep: str = "-", capitalize: bool = True,
                        number: bool = True) -> dict:
    words = max(3, min(int(words or 4), 10))
    sep = (sep or "-")[:3]
    rng = secrets.SystemRandom()
    picked = [rng.choice(WORDS) for _ in range(words)]
    if capitalize:
        picked = [w.capitalize() for w in picked]
    tail = str(rng.randint(10, 99)) if number else ""
    phrase = sep.join(picked) + (sep + tail if tail else "")
    return {"phrase": phrase, "words": words,
            "entropy": round(words * math.log2(len(WORDS)), 2)}


def format_seconds(sec: float) -> str:
    if sec < 1:
        return "不到 1 秒"
    units = [("年", 31557600), ("天", 86400), ("小时", 3600), ("分钟", 60), ("秒", 1)]
    for name, size in units:
        if sec >= size:
            n = sec / size
            if n > 1e12:
                return "超过 1 万亿年"
            return "约 %.1f %s" % (n, name)
    return "不到 1 秒"


def strength(password: str) -> dict:
    if not isinstance(password, str) or password == "":
        return {"ok": False, "error": "密码不能为空"}
    if len(password) > 512:
        password = password[:512]
    pool = 0
    if any(ch in string.ascii_lowercase for ch in password):
        pool += 26
    if any(ch in string.ascii_uppercase for ch in password):
        pool += 26
    if any(ch in string.digits for ch in password):
        pool += 10
    if any(ch not in string.ascii_letters + string.digits for ch in password):
        pool += len(SYMBOLS)
    entropy = round(len(password) * math.log2(pool), 2) if pool else 0.0
    combos = 2 ** min(entropy, 1024)
    seconds = combos / 2 / 1e10          # 按每秒 100 亿次离线猜测估算
    warnings = []
    low = password.lower()
    if len(password) < 8:
        warnings.append("长度不足 8 位")
    if len(password) < 12:
        warnings.append("长度不足 12 位，建议更长")
    if pool and len(set(password)) <= 3:
        warnings.append("字符种类过少，容易被字典攻击")
    if low in COMMON:
        warnings.append("命中常见弱口令名单")
    for seq in ("1234", "abcd", "qwer", "asdf", "0000", "1111", "password", "admin"):
        if seq in low:
            warnings.append("包含常见序列/单词：%s" % seq)
            break
    if any(password[i] == password[i + 1] == password[i + 2] for i in range(len(password) - 2)):
        warnings.append("包含连续重复字符")
    if password.isdigit():
        warnings.append("纯数字密码")
    level = "很弱"
    if entropy >= 80 and len(password) >= 12:
        level = "很强"
    elif entropy >= 60 and len(password) >= 10:
        level = "强"
    elif entropy >= 40:
        level = "中等"
    elif entropy >= 25:
        level = "偏弱"
    return {"ok": True, "length": len(password), "pool": pool,
            "entropy": entropy, "level": level,
            "crack_time": format_seconds(seconds),
            "warnings": warnings}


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
                "max_length": MAX_LENGTH, "max_count": MAX_COUNT,
                "symbols": SYMBOLS,
                "note": "使用 secrets 生成；结果只在响应中返回，不落盘、不记录明文"}

    @r.post("/generate")
    async def generate(request: Request):
        tb.require_session(request)
        b = await _body(request)
        try:
            passwords = generate_passwords(
                b.get("length", 20), b.get("count", 5),
                bool(b.get("upper", True)), bool(b.get("lower", True)),
                bool(b.get("digits", True)), bool(b.get("symbols", True)),
                bool(b.get("exclude_ambiguous", True)))
        except ValueError as e:
            raise HTTPException(400, str(e))
        # 审计只记录元数据，绝不记录密码明文
        tb.audit(PLUGIN, "generate", count=len(passwords),
                 length=int(b.get("length", 20) or 20))
        return {"ok": True, "passwords": passwords, "count": len(passwords),
                "length": int(b.get("length", 20) or 20)}

    @r.post("/passphrase")
    async def passphrase(request: Request):
        tb.require_session(request)
        b = await _body(request)
        try:
            result = generate_passphrase(b.get("words", 4), str(b.get("sep") or "-"),
                                         bool(b.get("capitalize", True)),
                                         bool(b.get("number", True)))
        except ValueError as e:
            raise HTTPException(400, str(e))
        tb.audit(PLUGIN, "passphrase", words=int(b.get("words", 4) or 4))
        return {"ok": True, **result}

    @r.post("/strength")
    async def check_strength(request: Request):
        tb.require_session(request)
        b = await _body(request)
        result = strength(b.get("password"))
        if not result.get("ok"):
            raise HTTPException(400, result.get("error", "无效密码"))
        tb.audit(PLUGIN, "strength", length=result["length"], level=result["level"])
        return result

    return r


if __name__ == "__main__":
    print(generate_passwords(20, 3))
    print(generate_passphrase())
    print(strength("abc123"))
    print(strength("V7!qPz#2mN8@rT4k"))
