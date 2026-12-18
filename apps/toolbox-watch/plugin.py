from __future__ import annotations

"""WebLauncher · toolbox-watch 目录监视 / 阈值告警插件

由旧脚本 tool-bat/01_1019检索监视目录视频/video_monitor.py 改写而来：
旧版达到阈值会启动 BAT 子进程；本插件遵循"单端口、无外放"原则，
**只做告警与生成清单，绝不执行任何 bat / 命令 / 常驻子进程**。

能力：
- 规则持久化到 Store "watch_rules"，事件持久化到 Store "watch_events"
- 后台 daemon 线程每 30 秒巡检一次启用规则（按各规则 interval_sec 判断到期）
- 状态变化才写事件；首次检查建立 baseline 事件
- 报告清单输出到 D:\\WebLauncher\\data\\toolbox\\reports\\
"""

import logging
import re
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").exists():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

logger = logging.getLogger("weblauncher.toolbox.watch")

PLUGIN_NAME = "toolbox-watch"
RULES_STORE = "watch_rules"
EVENTS_STORE = "watch_events"
REPORT_DIR = tb.DATA_DIR / "reports"

WATCH_INTERVAL = 30          # 后台线程轮询周期（秒）
MIN_INTERVAL = 30            # 单条规则最小检查间隔
MAX_EVENTS = 500            # 事件库保留上限

META = {
    "title": "目录监视 · 阈值告警",
    "description": "监视目录体积/文件数，达阈值只告警并生成清单报告，绝不启动 BAT 或常驻子进程",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "👁️",
}

_ALLOWED_MODES = ("above", "below")
_ALLOWED_ACTIONS = ("alert", "report")

# 默认视频扩展名集合（与旧脚本 / core.VIDEO_EXTS 对齐）
DEFAULT_VIDEO_EXTS = sorted(tb.VIDEO_EXTS)

_rules_store = tb.Store(RULES_STORE, default={"rules": []})
_events_store = tb.Store(EVENTS_STORE, default={"events": []})

_lock = threading.Lock()
_stop_event = threading.Event()
_worker_started = False


# ------------------------------------------------------------------ 规则校验
def _normalize_exts(exts) -> list:
    """'mp4,mkv' / ['.MP4'] -> ['.mkv', '.mp4']（小写、去重、排序）"""
    out = set()
    if isinstance(exts, (list, tuple, set)):
        seq = list(exts)
    else:
        seq = re.split(r"[,;\s]+", str(exts or ""))
    for e in seq:
        e = str(e).strip().lower().lstrip("*").lstrip(".")
        if e:
            out.add("." + e)
    return sorted(out)


def validate_rule(raw, index: int):
    """校验一条规则。返回 (clean_rule, error)；error 非空即非法。"""
    if not isinstance(raw, dict):
        return None, "第 %d 条规则不是对象" % (index + 1)

    name = str(raw.get("name") or "").strip()
    dir_text = str(raw.get("dir") or "").strip().strip('"').strip("'")
    if not name:
        return None, "第 %d 条规则缺少名称" % (index + 1)
    if not dir_text:
        return None, "规则「%s」目录为空" % name

    path, err = tb.check_target(dir_text, must_exist=True, allow_dangerous=False)
    if err:
        return None, "规则「%s」：%s" % (name, err)
    if not path.is_dir():
        return None, "规则「%s」：不是目录：%s" % (name, path)

    try:
        threshold = int(raw.get("threshold"))
    except (TypeError, ValueError):
        return None, "规则「%s」阈值必须为整数" % name
    if threshold <= 0:
        return None, "规则「%s」阈值必须大于 0" % name

    try:
        interval = int(raw.get("interval_sec"))
    except (TypeError, ValueError):
        return None, "规则「%s」检查间隔必须为整数" % name
    if interval < MIN_INTERVAL:
        return None, "规则「%s」检查间隔不能小于 %d 秒" % (name, MIN_INTERVAL)

    mode = str(raw.get("mode") or "above").lower()
    if mode not in _ALLOWED_MODES:
        return None, "规则「%s」模式只能是 above / below" % name

    action = str(raw.get("action") or "alert").lower()
    if action not in _ALLOWED_ACTIONS:
        return None, "规则「%s」动作只能是 alert / report" % name

    exts = _normalize_exts(raw.get("exts") or [])
    enabled = bool(raw.get("enabled", True))
    rid = str(raw.get("id") or "").strip() or uuid.uuid4().hex[:10]
    note = str(raw.get("note") or "")

    rule = {
        "id": rid,
        "name": name,
        "dir": str(path),
        "exts": exts,
        "threshold": threshold,
        "mode": mode,
        "action": action,
        "interval_sec": interval,
        "enabled": enabled,
        "note": note,
        # 运行时快照（不参与保存校验）
        "count": None,
        "state": "normal",
        "last_check": "",
        "last_check_ts": 0.0,
    }
    return rule, ""


# ------------------------------------------------------------------ 计数与判定
def _count_dir(rule: dict) -> int:
    """递归统计目录下匹配扩展名的文件数；目录不存在返回 -1。"""
    exts = rule["exts"] or DEFAULT_VIDEO_EXTS
    root = tb.Path(rule["dir"])
    if not root.exists():
        return -1
    files, _dirs, _stats = tb.walk_files(
        root, exts=exts, max_files=200000, max_depth=12)
    return len(files)


def evaluate_state(rule: dict, count: int) -> str:
    """按模式与阈值判定状态：normal / above / below。"""
    if count < 0:
        return "normal"
    if rule["mode"] == "above":
        return "above" if count >= rule["threshold"] else "normal"
    return "below" if count <= rule["threshold"] else "normal"


def _message(rule: dict, state: str, prev_state: str, count: int) -> str:
    if state != "normal" and prev_state in ("", "normal"):
        if rule["mode"] == "above":
            return "数量达到上限：%d ≥ 阈值 %d" % (count, rule["threshold"])
        return "数量低于下限：%d ≤ 阈值 %d" % (count, rule["threshold"])
    if state == "normal" and prev_state != "normal":
        return "数量回落：%d，已解除 %s 状态" % (count, prev_state)
    return "状态保持：%d / %d（%s）" % (count, rule["threshold"], state)


def _append_event(rule: dict, state: str, count: int, message: str,
                  kind: str = "") -> dict:
    ev = {
        "ts": tb.now_str(),
        "rule_id": rule["id"],
        "name": rule["name"],
        "dir": rule["dir"],
        "count": count,
        "threshold": rule["threshold"],
        "state": state,
        "message": message,
        "kind": kind,
    }
    data = _events_store.load()
    events = data.get("events", []) if isinstance(data, dict) else []
    events.append(ev)
    if len(events) > MAX_EVENTS:
        events = events[-MAX_EVENTS:]
    _events_store.save({"events": events})
    return ev


# ------------------------------------------------------------------ 纯业务逻辑
def check_rule(rule: dict, record_event: bool = True) -> dict:
    """检查单条规则，返回 {count, threshold, state, changed, event}。

    纯函数式业务逻辑：不做登录态判断；仅在状态变化或首次基线时写事件。
    异常由调用方（路由 / 后台线程）兜底，本函数内部不吞目录遍历错误。
    """
    count = _count_dir(rule)
    prev_state = rule.get("state") or "normal"
    prev_baseline = not rule.get("last_check")
    state = evaluate_state(rule, count)
    changed = state != prev_state
    event = None

    if record_event:
        if prev_baseline:
            shown = str(count) if count >= 0 else "目录缺失"
            msg = "基线建立：当前 %s 个 / 阈值 %d" % (shown, rule["threshold"])
            event = _append_event(rule, state, count, msg, kind="baseline")
        elif changed:
            event = _append_event(
                rule, state, count, _message(rule, state, prev_state, count),
                kind="change")

    rule["count"] = count
    rule["state"] = state
    rule["last_check"] = tb.now_str()
    rule["last_check_ts"] = time.time()
    return {
        "count": count,
        "threshold": rule["threshold"],
        "state": state,
        "changed": changed,
        "event": event,
    }


# ------------------------------------------------------------------ 规则读写
def _load_rules() -> list:
    data = _rules_store.load()
    if isinstance(data, dict) and isinstance(data.get("rules"), list):
        return data["rules"]
    return []


def _save_rules(rules: list) -> None:
    with _lock:
        _rules_store.save({"rules": rules})


# ------------------------------------------------------------------ 报告清单
def _safe_slug(text: str) -> str:
    s = re.sub(r"[^\w一-龥-]+", "_", str(text)).strip("_")
    return s[:40] or "rule"


def _write_report(rule: dict) -> Path:
    """生成目录清单 txt：每行完整路径 + 人类可读大小。返回文件绝对路径。"""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    exts = rule["exts"] or DEFAULT_VIDEO_EXTS
    root = tb.Path(rule["dir"])
    files, _dirs, _stats = tb.walk_files(
        root, exts=exts, max_files=200000, max_depth=12)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = _safe_slug(rule["name"])
    out = REPORT_DIR / ("watch_%s_%s.txt" % (slug, ts))

    lines = [
        "# 目录清单 · %s" % rule["name"],
        "# 目录：%s" % rule["dir"],
        "# 生成时间：%s" % tb.now_str(),
        "# 文件数：%d" % len(files),
        "",
    ]
    total = 0
    for f in files:
        try:
            size = f.stat().st_size
        except OSError:
            size = 0
        total += size
        lines.append("%s\t%s" % (f, tb.human_size(size)))
    lines.append("")
    lines.append("# 合计：%d 个文件，%s" % (len(files), tb.human_size(total)))
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


# ------------------------------------------------------------------ 后台巡检线程
def _worker_loop() -> None:
    """daemon 巡检：每 30 秒一轮，按 interval_sec 判断各规则是否到期。

    任何异常都记日志后继续，绝不能打崩宿主进程。
    """
    while not _stop_event.wait(WATCH_INTERVAL):
        try:
            rules = _load_rules()
            now = time.time()
            for rule in rules:
                try:
                    if not rule.get("enabled", True):
                        continue
                    last_ts = float(rule.get("last_check_ts") or 0)
                    interval = float(rule.get("interval_sec") or MIN_INTERVAL)
                    if now - last_ts < interval:
                        continue
                    check_rule(rule)
                except Exception as e:
                    logger.warning("[%s] 后台检查规则 %s 失败：%s",
                                   PLUGIN_NAME, rule.get("id"), e)
            _save_rules(rules)
        except Exception as e:
            logger.warning("[%s] 后台监视循环异常：%s", PLUGIN_NAME, e)


def _ensure_worker() -> None:
    global _worker_started
    if _worker_started:
        return
    _worker_started = True
    t = threading.Thread(target=_worker_loop, name="tb-watch-worker", daemon=True)
    t.start()


_ensure_worker()


# ------------------------------------------------------------------ 路由
def create_router():
    from fastapi import APIRouter, HTTPException, Request

    r = APIRouter()

    @r.get("/rules")
    def list_rules():
        return {"rules": _load_rules()}

    @r.post("/rules/save")
    async def save_rules(request: Request):
        tb.require_session(request)
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="请求体不是合法 JSON")
        raw_rules = body.get("rules") if isinstance(body, dict) else None
        if not isinstance(raw_rules, list) or not raw_rules:
            raise HTTPException(status_code=400, detail="规则列表为空：至少需要一条规则")

        cleaned = []
        for i, raw in enumerate(raw_rules):
            rule, err = validate_rule(raw, i)
            if err:
                # 任一规则非法：400 且不改状态库
                raise HTTPException(status_code=400, detail=err)
            cleaned.append(rule)

        _save_rules(cleaned)
        tb.audit(PLUGIN_NAME, "rules_save", count=len(cleaned),
                 ids=[x["id"] for x in cleaned])
        return {"ok": True, "count": len(cleaned), "rules": cleaned}

    @r.post("/check")
    async def check_one(request: Request):
        tb.require_session(request)
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="请求体不是合法 JSON")
        rid = str(body.get("id") or "").strip()
        rules = _load_rules()
        rule = next((x for x in rules if x["id"] == rid), None)
        if rule is None:
            raise HTTPException(status_code=404, detail="规则不存在：%s" % rid)
        result = check_rule(rule)
        _save_rules(rules)
        return result

    @r.post("/check-all")
    async def check_all(request: Request):
        tb.require_session(request)
        rules = _load_rules()
        results = []
        for rule in rules:
            try:
                results.append(check_rule(rule))
            except Exception as e:
                results.append({"id": rule["id"],
                                "error": "%s: %s" % (type(e).__name__, e)})
        _save_rules(rules)
        return {"checked": len(results), "results": results}

    @r.get("/events")
    def list_events(limit: int = 50):
        try:
            limit = max(1, min(200, int(limit)))
        except Exception:
            limit = 50
        data = _events_store.load()
        events = data.get("events", []) if isinstance(data, dict) else []
        return {"events": list(reversed(events[-limit:]))}

    @r.post("/report")
    async def make_report(request: Request):
        tb.require_session(request)
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="请求体不是合法 JSON")
        rid = str(body.get("id") or "").strip()
        rules = _load_rules()
        rule = next((x for x in rules if x["id"] == rid), None)
        if rule is None:
            raise HTTPException(status_code=404, detail="规则不存在：%s" % rid)
        path = _write_report(rule)
        tb.audit(PLUGIN_NAME, "report_generate", id=rid, path=str(path),
                 name=rule["name"])
        return {"ok": True, "path": str(path), "rule": rule["name"]}

    @r.get("/env")
    def env():
        return {
            "policy": "只告警与生成清单；不执行任何 bat / 命令 / 常驻子进程",
            "default_exts": DEFAULT_VIDEO_EXTS,
            "modes": list(_ALLOWED_MODES),
            "actions": list(_ALLOWED_ACTIONS),
            "min_interval_sec": MIN_INTERVAL,
            "worker_interval_sec": WATCH_INTERVAL,
        }

    return r
