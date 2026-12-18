"""WebLauncher 插件 · toolbox-clean 批量删除管家

把 tool-bat 的「按清单批量删 / 隔离 / 预览」工具改写成单端口原生 Web 插件：
- 预览：规则匹配（空目录 / 后缀 / 文件名通配 / 时长 / 大小 / 重复 / 清单文件），只读不改盘
- 应用：进回收站（本地 _trash_move，复用 core 的索引/路径闸/审计原语），可原样撤销，全量审计
- 彻底删除：不可撤销，需精确确认文本 + 二次勾选，且同一计划必须先走过 /apply（或 force=true）

安全基座复用 apps/_toolbox/core.py：require_session / check_target / is_dangerous /
walk_files / Store / JobRunner / audit / trash_restore / trash_purge / trash_list /
make_token / verify_token / human_size。
"""
from __future__ import annotations

import fnmatch
import os
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

# ------------------------------------------------------------------ 路径与导入
_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-clean"

META = {
    "title": "批量删除管家",
    "description": "按规则/清单批量预览、回收站隔离与彻底删除，可撤销、全程审计",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🗑️",
}

# ------------------------------------------------------------------ 状态
_store = tb.Store(PLUGIN, default={"plans": {}, "applied": {}})
_runner = tb.JobRunner(PLUGIN)

MAX_DETAIL = 200          # 预览明细最多返回条数
DEFAULT_LIMIT = 2000      # 命中项软上限，超过即截断并提示分批


# ================================================================== 纯函数
# ------------------------------------------------------------------ 工具小函数
def _to_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _norm_rules(rules):
    """归一化规则字典，输出全为 JSON 可序列化的基础类型。"""
    rules = rules or {}
    return {
        "empty_dirs": bool(rules.get("empty_dirs", False)),
        "exts": sorted(tb.parse_exts(rules.get("exts") or [])),
        "name_patterns": [
            str(p).strip() for p in (rules.get("name_patterns") or [])
            if str(p).strip()
        ],
        "older_than_days": _to_int(rules.get("older_than_days"), 0),
        "larger_than_mb": _to_float(rules.get("larger_than_mb"), 0.0),
        "duplicate": bool(rules.get("duplicate", False)),
        "list_file": str(rules.get("list_file") or "").strip(),
    }


def _read_list_file(path: Path) -> list:
    """读清单：一行一条绝对路径；# 注释、空行忽略；内部空格原样保留。"""
    text, _enc = tb.read_text_smart(path)
    out = []
    for line in text.splitlines():
        line = line.strip().strip('"').strip("'")
        if not line or line.startswith("#"):
            continue
        out.append(line)
    return out


def _dir_is_empty(d: Path) -> bool:
    """目录递归为空（无任何文件）才算空目录；不跟随符号链接。"""
    try:
        files, _dirs, _stats = tb.walk_files(d, max_files=1, time_budget=5)
        return len(files) == 0
    except OSError:
        return False


def _measure(p: Path):
    """返回 (字节数, 是否目录)。"""
    try:
        if p.is_dir():
            total = 0
            files, _d, _s = tb.walk_files(p, max_files=200000, time_budget=10)
            for f in files:
                try:
                    total += f.stat().st_size
                except OSError:
                    pass
            return total, True
        return p.stat().st_size, False
    except OSError:
        return 0, p.is_dir()


# ------------------------------------------------------------------ 预览计划
def build_plan(root, rules, limit=DEFAULT_LIMIT) -> dict:
    """扫描并生成删除计划（只读，不产生任何磁盘改动）。

    校验：根目录必须存在且不属于系统关键目录/盘符根/本程序目录。
    命中项超过 limit 截断；明细最多 MAX_DETAIL 条。
    """
    root_p, err = tb.check_target(root, must_exist=True)
    if err:
        raise ValueError(err)

    rules = _norm_rules(rules)
    try:
        limit_i = max(1, min(_to_int(limit, DEFAULT_LIMIT), 200000))
    except ValueError:
        limit_i = DEFAULT_LIMIT

    files, dirs, _stats = tb.walk_files(root_p, max_files=200000, time_budget=25)

    now = time.time()
    age_days = rules["older_than_days"]
    size_limit = rules["larger_than_mb"] * 1024 * 1024

    # 重复文件分组：(文件名小写, 大小)；组内多于 1 个即全部标记 duplicate
    dup_groups = {}
    for f in files:
        try:
            st = f.stat()
        except OSError:
            continue
        dup_groups.setdefault((f.name.lower(), st.st_size), []).append(f)
    dup_keys = {k for k, v in dup_groups.items() if len(v) > 1}

    items = []
    breakdown = {
        "empty_dirs": 0, "exts": 0, "name_patterns": 0,
        "older_than_days": 0, "larger_than_mb": 0,
        "duplicate": 0, "list_file": 0,
    }

    def _add(path, name, size, is_dir, reasons, error=""):
        for r in reasons:
            breakdown[r] += 1
        items.append({
            "path": str(path), "name": name, "size": int(size),
            "is_dir": bool(is_dir), "reasons": reasons, "error": error,
        })

    # 1) 规则命中的文件
    for f in files:
        try:
            st = f.stat()
        except OSError:
            continue
        reasons = []
        ext = f.suffix.lower()
        if rules["exts"] and ext in rules["exts"]:
            reasons.append("exts")
        if rules["name_patterns"] and any(
            fnmatch.fnmatch(f.name.lower(), pat.lower())
            for pat in rules["name_patterns"]
        ):
            reasons.append("name_patterns")
        if age_days > 0 and (now - st.st_mtime) > age_days * 86400:
            reasons.append("older_than_days")
        if size_limit > 0 and st.st_size > size_limit:
            reasons.append("larger_than_mb")
        if rules["duplicate"] and (f.name.lower(), st.st_size) in dup_keys:
            reasons.append("duplicate")
        if not reasons:
            continue
        _add(f, f.name, st.st_size, False, reasons)

    # 2) 空目录
    if rules["empty_dirs"]:
        for d in dirs:
            if d.is_symlink():
                continue
            if _dir_is_empty(d):
                _add(d, d.name, 0, True, ["empty_dirs"])

    # 3) 显式清单文件（一行一个路径，逐条过路径闸）
    if rules["list_file"]:
        lf, lerr = tb.check_target(rules["list_file"], must_exist=True)
        if lerr:
            raise ValueError(lerr)
        for raw in _read_list_file(lf):
            p, perr = tb.check_target(raw, must_exist=True)
            if perr:
                _add(raw, Path(raw).name, 0, False, ["list_file"], perr)
                continue
            if p.is_symlink():
                continue
            size, is_dir = _measure(p)
            _add(p, p.name, size, is_dir, ["list_file"])

    total = len(items)
    truncated = total > limit_i
    note = ""
    if truncated:
        note = "命中项超过 %d 项已截断，请缩小范围或分批预览" % limit_i

    total_size = 0
    for it in items:
        total_size += int(it["size"])

    plan_id = uuid.uuid4().hex[:12]
    plan = {
        "plan_id": plan_id,
        "root": str(root_p),
        "rules": rules,
        "total": total,
        "total_size": total_size,
        "breakdown": breakdown,
        "truncated": truncated,
        "note": note,
        "items": items[:MAX_DETAIL],
        "all_items": [
            {"path": i["path"], "is_dir": i["is_dir"], "size": i["size"]}
            for i in items
        ],
        "created": tb.now_str(),
    }
    token = tb.make_token(PLUGIN, plan)
    plan["token"] = token

    data = _store.load()
    data.setdefault("plans", {})[plan_id] = plan
    _store.save(data)

    return {
        "plan_id": plan_id,
        "token": token,
        "items": plan["items"],
        "total": total,
        "total_size": total_size,
        "total_size_human": tb.human_size(total_size),
        "breakdown": breakdown,
        "truncated": truncated,
        "note": note,
    }


# ------------------------------------------------------------------ 应用（进回收站）
# ------------------------------------------------------------------ 回收站（本地搬移）
_trash_lock = threading.Lock()


def _trash_move(path: Path, note: str = "") -> dict:
    """把文件/目录移入回收站（复用 core 的索引/路径闸/审计原语）。

    说明：core.trash_move 内部 `audit(plugin, ..., **rec)` 会让 rec 里的
    `plugin` 键与位置参数重复而抛 TypeError；本插件按同等语义本地实现搬移，
    审计只传明确字段，避免触发该缺陷。restore / purge / list 仍走核心函数。
    """
    tb.ensure_dirs()
    src = tb.norm_path(str(path))
    if not src.exists():
        raise FileNotFoundError("源不存在：%s" % src)
    if tb.is_dangerous(src):
        raise PermissionError("安全拦截：%s 属于系统/程序关键目录" % src)

    rid = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    bucket = tb.TRASH_DIR / rid
    bucket.mkdir(parents=True, exist_ok=True)
    dst = bucket / src.name
    n = 1
    while dst.exists():
        dst = bucket / ("%s (%d)%s" % (src.stem, n, src.suffix))
        n += 1

    size = 0
    try:
        if src.is_dir():
            files, _d, _s = tb.walk_files(src, max_files=2000000, time_budget=30)
            for f in files:
                try:
                    size += f.stat().st_size
                except OSError:
                    pass
        else:
            size = src.stat().st_size
    except Exception:
        pass

    try:
        os.replace(str(src), str(dst))
    except OSError:
        if src.is_dir():
            shutil.move(str(src), str(dst))
        else:
            shutil.copy2(str(src), str(dst))
            src.unlink()

    rec = {"id": rid, "src": str(src), "trash": str(dst),
           "is_dir": dst.is_dir(), "size": size, "plugin": PLUGIN,
           "note": note, "ts": tb.now_str(), "restored": False}
    with _trash_lock:
        data = tb.trash_load()
        data["records"].append(rec)
        tb.trash_save(data)
    tb.audit(PLUGIN, "trash_move", id=rid, src=str(src), size=size, note=note)
    return rec


def _apply_job(job) -> dict:
    """后台作业：把计划内目标逐项移入回收站；失败项记录后继续其余。"""
    data = _store.load()
    plan = data["plans"][job.meta["plan_id"]]
    targets = plan.get("all_items", [])
    ok, fail, skipped = 0, 0, 0
    errors = []
    moved = []

    job.progress(total=len(targets), message="正在移入回收站")
    for idx, t in enumerate(targets, 1):
        job.check_cancel()
        p, err = tb.check_target(t["path"], must_exist=True)
        if err:
            skipped += 1
            errors.append({"path": t["path"], "error": err})
            continue
        if p.is_symlink():
            skipped += 1
            continue
        try:
            rec = _trash_move(p, note="%s 规则清理" % plan["root"])
            ok += 1
            moved.append(rec)
        except (OSError, PermissionError) as e:
            fail += 1
            errors.append({"path": str(p), "error": "%s: %s" % (type(e).__name__, e)})
        job.progress(done=idx)

    data = _store.load()
    data.setdefault("applied", {})[plan["token"]] = {
        "plan_id": plan["plan_id"],
        "count": ok,
        "ts": tb.now_str(),
        "trash_ids": [r["id"] for r in moved],
    }
    data["plans"][plan["plan_id"]] = plan
    _store.save(data)

    tb.audit(PLUGIN, "apply", plan_id=plan["plan_id"],
             ok=ok, fail=fail, skipped=skipped)
    return {
        "ok": ok, "fail": fail, "skipped": skipped,
        "errors": errors, "trash_ids": [r["id"] for r in moved],
    }


def _canonical_plan(plan: dict) -> dict:
    """去掉令牌字段后再做令牌哈希，避免自引用导致校验不一致。"""
    return {k: v for k, v in plan.items() if k != "token"}


def apply_plan(plan_id, token, confirm) -> dict:
    """校验确认文本与令牌后提交后台作业。确认文本不对时直接抛错，不碰磁盘。"""
    data = _store.load()
    plan = data.get("plans", {}).get(plan_id)
    if not plan:
        raise ValueError("计划不存在或已过期，请重新预览")
    if confirm != "确认删除":
        raise ValueError("确认文本必须精确填写「确认删除」；本次未改动任何文件")
    if not tb.verify_token(PLUGIN, _canonical_plan(plan), token):
        raise ValueError("令牌与计划不匹配，请重新预览")

    return _runner.submit("apply", _apply_job,
                          meta={"plan_id": plan["plan_id"], "count": len(plan.get("all_items", []))})


# ------------------------------------------------------------------ 彻底删除
def purge_plan(plan_id, token, confirm, hard_confirm, force=False) -> dict:
    """彻底删除计划内已进回收站的记录（不可撤销）。

    前置：confirm == "彻底删除"；hard_confirm 必须为 true；
    同一计划必须先走过 /apply（applied 中存在该令牌），否则需明确 force=true。
    """
    data = _store.load()
    plan = data.get("plans", {}).get(plan_id)
    if not plan:
        raise ValueError("计划不存在或已过期，请重新预览")
    if confirm != "彻底删除":
        raise ValueError("确认文本必须精确填写「彻底删除」；本次未改动任何文件")
    if hard_confirm is not True:
        raise ValueError("彻底删除必须勾选二次确认（hard_confirm=true）；本次未改动任何文件")
    if not tb.verify_token(PLUGIN, _canonical_plan(plan), token):
        raise ValueError("令牌与计划不匹配，请重新预览")

    applied = data.get("applied", {})
    if token not in applied and not force:
        raise ValueError("该计划尚未执行回收站隔离（/apply），不能直接彻底删除；"
                         "如确需强制请传 force=true")

    plan_paths = {t["path"] for t in plan.get("all_items", [])}
    records = [
        r for r in tb.trash_load()["records"]
        if r.get("plugin") == PLUGIN and r["src"] in plan_paths and not r.get("restored")
    ]
    purged = []
    errors = []
    for rec in records:
        ok, msg = tb.trash_purge(rec["id"])
        if ok:
            purged.append(rec["id"])
        else:
            errors.append({"id": rec["id"], "error": msg})

    tb.audit(PLUGIN, "purge", plan_id=plan_id, purged=len(purged), force=bool(force))
    return {"purged": len(purged), "errors": errors}


# ------------------------------------------------------------------ 回收站操作
def list_trash() -> list:
    return tb.trash_list(limit=300)


def restore_trash(rid: str) -> dict:
    if not rid:
        raise ValueError("缺少回收站记录 id")
    ok, msg = tb.trash_restore(rid)
    if not ok:
        raise ValueError(msg)
    return {"ok": True, "message": msg}


def purge_trash(rid: str) -> dict:
    if not rid:
        raise ValueError("缺少回收站记录 id")
    ok, msg = tb.trash_purge(rid)
    if not ok:
        raise ValueError(msg)
    tb.audit(PLUGIN, "trash_purge", id=rid)
    return {"ok": True, "message": msg}


# ------------------------------------------------------------------ 环境信息
def env_info() -> dict:
    recs = tb.trash_list(limit=10000)
    total = sum(int(r.get("size") or 0) for r in recs)
    return {
        "trash_dir": str(tb.TRASH_DIR),
        "trash_used": total,
        "trash_used_human": tb.human_size(total),
        "trash_count": len(recs),
        "dangerous_prefixes": list(tb._DANGEROUS_PREFIXES),
        "skipped_dirs": sorted(tb.SKIP_DIRS),
        "note": "系统关键目录、盘符根、本程序目录一律拒绝；遍历时不跟随符号链接，"
                "跳过 $RECYCLE.BIN、System Volume Information 等噪音目录。",
    }


# ================================================================== 路由（薄封装）
async def _json(request) -> dict:
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


def create_router():
    from fastapi import APIRouter, HTTPException, Request

    r = APIRouter()

    @r.post("/preview")
    async def preview(request: Request):
        tb.require_session(request)          # 只读但会暴露目录结构，仍需登录
        body = await _json(request)
        try:
            return build_plan(body.get("root"), body.get("rules") or {},
                              body.get("limit") or DEFAULT_LIMIT)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @r.post("/apply")
    async def apply(request: Request):
        tb.require_session(request)
        body = await _json(request)
        try:
            return apply_plan(body.get("plan_id"), body.get("token"),
                              body.get("confirm"))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @r.post("/purge")
    async def purge(request: Request):
        tb.require_session(request)
        body = await _json(request)
        try:
            return purge_plan(body.get("plan_id"), body.get("token"),
                              body.get("confirm"), body.get("hard_confirm"),
                              bool(body.get("force")))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @r.get("/job/{job_id}")
    def job(job_id: str):
        snap = _runner.get(job_id)
        if not snap:
            raise HTTPException(status_code=404, detail="作业不存在")
        return snap

    @r.get("/jobs")
    def jobs():
        return {"jobs": _runner.list(limit=20)}

    @r.get("/trash")
    def trash():
        return {"records": list_trash()}

    @r.post("/trash/restore")
    async def trash_restore(request: Request):
        tb.require_session(request)
        body = await _json(request)
        try:
            return restore_trash(body.get("id"))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @r.post("/trash/purge")
    async def trash_purge(request: Request):
        tb.require_session(request)
        body = await _json(request)
        try:
            return purge_trash(body.get("id"))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @r.get("/audit")
    def audit_tail(limit: int = 50):
        return {"records": tb.audit_tail(limit=min(_to_int(limit, 50), 500))}

    @r.get("/env")
    def env():
        return env_info()

    return r
