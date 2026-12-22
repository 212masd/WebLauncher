"""toolbox-cron · Cron 表达式解析器（WebLauncher 原生插件）

纯 Python 解析 5 段（分 时 日 月 周）或 6 段（秒 分 时 日 月 周）Cron 表达式，
支持 * / , - 与月份/星期英文缩写、@daily 等宏，计算接下来 N 次运行时间。
纯计算，不读写文件、不启动任何任务。
"""
from __future__ import annotations

import datetime as _dt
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

PLUGIN = "toolbox-cron"
MAX_NEXT = 20
MAX_ITER = 2000000

META = {
    "title": "Cron 解析器",
    "description": "解析 5/6 段 Cron 表达式，支持 */,- 与英文缩写、@daily 宏，计算接下来 N 次运行时间（纯计算）",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "⏰",
}

MONTHS = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
          "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}
DOWS = {"SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6}
MACROS = {
    "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0", "@daily": "0 0 * * *", "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}
WEEK_CN = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]


def _val(token: str, names) -> int:
    t = token.strip().upper()
    if names and t in names:
        return names[t]
    if not t.lstrip("+-").isdigit():
        raise ValueError("无法识别的值：%s" % token)
    return int(t)


def parse_field(text: str, lo: int, hi: int, names=None, is_dow: bool = False) -> set:
    text = (text or "").strip()
    if text in ("", "?", "*"):
        return set(range(lo, hi + 1))
    values = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise ValueError("存在空字段项")
        step = 1
        base = part
        has_step = False
        if "/" in part:
            base, step_s = part.split("/", 1)
            has_step = True
            try:
                step = int(step_s)
            except ValueError:
                raise ValueError("步长必须是整数：%s" % step_s)
            if step <= 0:
                raise ValueError("步长必须大于 0")
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = _val(a, names), _val(b, names)
        elif has_step:
            # 标准 Cron：5/10 表示从 5 开始每 10 个单位，直到上界
            start, end = _val(base, names), hi
        else:
            start = end = _val(base, names)
        if start < lo or end > hi or start > end:
            raise ValueError("超出范围：%s（允许 %d-%d）" % (part, lo, hi))
        for v in range(start, end + 1, step):
            values.add(0 if (is_dow and v == 7) else v)
    if is_dow:
        values = {0 if v == 7 else v for v in values}
    return values


def parse_cron(expr: str) -> dict:
    expr = (expr or "").strip()
    if not expr:
        raise ValueError("表达式不能为空")
    if expr.lower() in MACROS:
        expr = MACROS[expr.lower()]
    fields = expr.split()
    if len(fields) == 5:
        sec = None
        minute, hour, dom, month, dow = fields
    elif len(fields) == 6:
        sec, minute, hour, dom, month, dow = fields
    else:
        raise ValueError("需要 5 段（分 时 日 月 周）或 6 段（秒 分 时 日 月 周），当前 %d 段" % len(fields))
    parsed = {
        "second": parse_field(sec, 0, 59) if sec is not None else None,
        "minute": parse_field(minute, 0, 59),
        "hour": parse_field(hour, 0, 23),
        "dom": parse_field(dom, 1, 31),
        "month": parse_field(month, 1, 12, MONTHS),
        "dow": parse_field(dow, 0, 6, DOWS, is_dow=True),
    }
    parsed["_raw"] = {"second": sec, "minute": minute, "hour": hour,
                      "dom": dom, "month": month, "dow": dow}
    parsed["_dom_star"] = (dom or "").strip() in ("", "*", "?")
    parsed["_dow_star"] = (dow or "").strip() in ("", "*", "?")
    return parsed


def matches(dt: _dt.datetime, p: dict) -> bool:
    if p["second"] is not None and dt.second not in p["second"]:
        return False
    if dt.minute not in p["minute"] or dt.hour not in p["hour"]:
        return False
    if dt.month not in p["month"]:
        return False
    dom_ok = dt.day in p["dom"]
    dow_ok = ((dt.weekday() + 1) % 7) in p["dow"]
    if p["_dom_star"] and p["_dow_star"]:
        return True
    if p["_dom_star"]:
        return dow_ok
    if p["_dow_star"]:
        return dom_ok
    return dom_ok or dow_ok


def next_runs(p: dict, count: int = 5, start: _dt.datetime | None = None) -> list:
    count = max(1, min(int(count or 5), MAX_NEXT))
    now = start or _dt.datetime.now()
    if p["second"] is None:
        cur = (now + _dt.timedelta(minutes=1)).replace(second=0, microsecond=0)
        step = _dt.timedelta(minutes=1)
    else:
        cur = (now + _dt.timedelta(seconds=1)).replace(microsecond=0)
        step = _dt.timedelta(seconds=1)
    out = []
    for _ in range(MAX_ITER):
        if matches(cur, p):
            out.append(cur)
            if len(out) >= count:
                break
        cur += step
    return out


def describe(p: dict) -> str:
    raw = p["_raw"]
    if all(raw[k] in ("*", "?", None) for k in ("second", "minute", "hour", "dom", "month", "dow")):
        return "每分钟" if p["second"] is None else "每秒"
    bits = []
    sec = raw.get("second")
    if sec is not None:
        bits.append("秒 " + ("每秒" if sec in ("*", "?") else sec))
    minute = raw.get("minute")
    if minute == "*":
        bits.append("每分钟")
    elif minute and minute.startswith("*/"):
        bits.append("每 %s 分钟" % minute[2:])
    else:
        bits.append("分钟 " + str(minute))
    hour = raw.get("hour")
    if hour == "*":
        bits.append("每小时")
    elif hour and hour.startswith("*/"):
        bits.append("每 %s 小时" % hour[2:])
    else:
        bits.append("小时 " + str(hour))
    if raw.get("dom") not in ("*", "?"):
        bits.append("日 " + str(raw.get("dom")))
    if raw.get("month") not in ("*", "?"):
        bits.append("月 " + str(raw.get("month")))
    if raw.get("dow") not in ("*", "?"):
        bits.append("周 " + str(raw.get("dow")))
    return "；".join(bits) + "（本地时间）"


def field_table(p: dict) -> list:
    rows = []
    labels = [("second", "秒", 0, 59), ("minute", "分", 0, 59),
              ("hour", "时", 0, 23), ("dom", "日", 1, 31),
              ("month", "月", 1, 12), ("dow", "周", 0, 6)]
    for key, name, lo, hi in labels:
        values = p.get(key)
        if values is None:
            continue
        rows.append({"field": key, "name": name, "raw": p["_raw"].get(key),
                     "count": len(values),
                     "values": sorted(values)[:40],
                     "full": len(values) == (hi - lo + 1)})
    return rows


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
        return {"plugin": PLUGIN, "version": META["version"], "max_next": MAX_NEXT,
                "macros": MACROS,
                "note": "纯计算：不会注册或执行任何定时任务"}

    @r.post("/parse")
    async def parse(request: Request):
        tb.require_session(request)
        b = await _body(request)
        expr = str(b.get("expr", "")).strip()
        started = time.time()
        try:
            p = parse_cron(expr)
        except ValueError as e:
            return {"ok": False, "error": str(e), "expr": expr}
        runs = next_runs(p, b.get("count", 5))
        result = {
            "ok": True, "expr": expr, "description": describe(p),
            "fields": field_table(p),
            "next": [{"iso": d.strftime("%Y-%m-%d %H:%M:%S"),
                      "weekday": WEEK_CN[(d.weekday() + 1) % 7],
                      "in_seconds": int((d - _dt.datetime.now()).total_seconds())}
                     for d in runs],
            "elapsed_ms": round((time.time() - started) * 1000, 2),
            "note": "日与周同时受限时按标准 Cron 的「或」语义匹配",
        }
        tb.audit(PLUGIN, "parse", expr=expr[:120], ok=True)
        return result

    @r.get("/examples")
    def examples():
        return {"examples": [
            {"expr": "* * * * *", "title": "每分钟"},
            {"expr": "*/5 * * * *", "title": "每 5 分钟"},
            {"expr": "0 * * * *", "title": "每小时整点"},
            {"expr": "0 9 * * 1-5", "title": "工作日 09:00"},
            {"expr": "30 2 * * 0", "title": "每周日 02:30"},
            {"expr": "0 0 1 * *", "title": "每月 1 日 00:00"},
            {"expr": "0 0 1 1 *", "title": "每年 1 月 1 日"},
            {"expr": "0 0/15 8-18 * * ?", "title": "Quartz 6 段：工作日 8-18 点每 15 分"},
        ]}

    return r


if __name__ == "__main__":
    for e in ("*/5 * * * *", "0 9 * * 1-5", "@daily", "0 0/15 8-18 * * ?"):
        p = parse_cron(e)
        print(e, "->", describe(p), [x.strftime("%Y-%m-%d %H:%M:%S") for x in next_runs(p, 3)])
