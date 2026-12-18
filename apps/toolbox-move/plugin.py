"""toolbox-move · 媒体搬家 / 目录归位（预览-执行-撤销 三件套）

改写自 tool-bat 两个老 Skill：
  - 14媒体搬家管家Skill（move_media.py / policy.json）
  - 15软件目录归位Skill（software_grouper.py / 归位配置.json）

设计约定（对齐 apps/_toolbox/core.py）：
  - 业务逻辑为纯函数（build_plan / execute_plan / undo_record），路由只做薄封装；
  - 写操作一律 require_session；apply 校验计划令牌（token 与计划内容绑定）；
  - 冲突策略真实生效：rename 生成 "名字 (1).ext"，skip 不动，
    overwrite 覆盖前先 tb.trash_move 备份旧文件；
  - 目标目录不存在自动创建；跨盘移动由 shutil.move 回退；
  - 不允许把目录搬进它自己的子目录（源/目标相同或互相包含即报错）；
  - 全程审计落 data/toolbox/audit.jsonl。
"""
from __future__ import annotations

import os
import shutil
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():  # 暂存目录自检时的回退
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN = "toolbox-move"

META = {
    "title": "媒体搬家 / 目录归位",
    "description": "按类型 / 扩展名 / 日期 / 平铺把散落文件归位，预览-执行-撤销三件套，冲突可备份不丢文件",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "📦",
}

# ------------------------------------------------------------------ 归类维度
GROUPS = {
    "视频": tb.VIDEO_EXTS,
    "图片": tb.IMAGE_EXTS,
    "音频": tb.AUDIO_EXTS,
    "文档": tb.DOC_EXTS,
    "压缩包": tb.ARCHIVE_EXTS,
}

LAYOUTS = [
    {"id": "by_type", "name": "按类型", "hint": "视频 / 图片 / 音频 / 文档 / 压缩包 / 其他，保留相对层级"},
    {"id": "by_ext", "name": "按扩展名", "hint": "目标下按扩展名建子目录，保留相对层级"},
    {"id": "by_date", "name": "按日期", "hint": "按文件修改时间归入 年-月 目录"},
    {"id": "flat", "name": "平铺", "hint": "全部文件直接放进目标根目录"},
]

MODES = [
    {"id": "move", "name": "移动", "hint": "源位置文件搬走，目标不留原文件"},
    {"id": "copy", "name": "复制", "hint": "保留源文件，在目标生成副本"},
]

CONFLICTS = [
    {"id": "rename", "name": "重名改名", "hint": "生成 \"名字 (1).ext\"，不覆盖旧文件"},
    {"id": "skip", "name": "跳过", "hint": "目标已存在则不动，列入跳过清单"},
    {"id": "overwrite", "name": "覆盖", "hint": "旧文件先进回收站备份，再搬入新文件"},
]

# 内存中的计划令牌登记表：token -> plan（进程内有效，重启后旧计划需重新预览）
_plans_lock = threading.Lock()
_plans = {}

# 策略 / 撤销记录持久化库
_policy_store = tb.Store("move_policy", default={})
_undo_store = tb.Store("move_undo", default={"records": []})
_runner = tb.JobRunner(PLUGIN)


# ------------------------------------------------------------------ 纯函数
def _norm(p) -> Path:
    return Path(os.path.normcase(os.path.normpath(str(p))))


def _categorize(ext: str) -> str:
    ext = (ext or "").lower()
    for name, group in GROUPS.items():
        if ext in group:
            return name
    return "其他"


def _dest_for(src: Path, source_root: Path, target_root: Path, layout: str) -> Path:
    """按布局计算目标路径（不做重名处理）。"""
    rel = src.relative_to(source_root)
    if layout == "by_type":
        return target_root / _categorize(src.suffix) / rel
    if layout == "by_ext":
        ext_dir = src.suffix.lower().lstrip(".") or "无扩展名"
        return target_root / ext_dir / rel
    if layout == "by_date":
        try:
            mt = datetime.fromtimestamp(src.stat().st_mtime)
            ym = "%04d-%02d" % (mt.year, mt.month)
        except OSError:
            ym = "未知日期"
        return target_root / ym / src.name
    return target_root / src.name  # flat


def _unique_path(dst: Path, reserved: set) -> Path:
    """重名不覆盖：name.ext -> name (1).ext -> name (2).ext ..."""
    key = str(_norm(dst))
    if not dst.exists() and key not in reserved:
        return dst
    stem, suffix = dst.stem, dst.suffix
    i = 1
    while True:
        cand = dst.with_name("%s (%d)%s" % (stem, i, suffix))
        ckey = str(_norm(cand))
        if not cand.exists() and ckey not in reserved:
            reserved.add(ckey)
            return cand
        i += 1


def _validate(body: dict) -> tuple:
    """校验入参与路径闸，返回 (source_root, target_root, 规范后的 body)；失败抛 HTTPException。"""
    from fastapi import HTTPException

    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    source_root, err = tb.check_target(body.get("source_root"), must_exist=True)
    if err:
        raise HTTPException(status_code=400, detail="源目录：%s" % err)
    target_root, err = tb.check_target(body.get("target_root"), must_exist=False)
    if err:
        raise HTTPException(status_code=400, detail="目标目录：%s" % err)

    if _norm(target_root) == _norm(source_root):
        raise HTTPException(status_code=400, detail="源目录与目标目录不能是同一个位置")
    if tb.is_inside(target_root, source_root):
        raise HTTPException(
            status_code=400,
            detail="安全拦截：目标位于源目录内部，不允许把一个目录搬进它自己的子目录")
    if tb.is_inside(source_root, target_root):
        raise HTTPException(
            status_code=400,
            detail="安全拦截：源目录位于目标目录内部，会形成搬移循环，已拒绝")

    mode = body.get("mode", "move")
    layout = body.get("layout", "by_type")
    conflict = body.get("conflict", "rename")
    if mode not in ("move", "copy"):
        raise HTTPException(status_code=400, detail="mode 只能是 move / copy")
    if layout not in ("by_type", "by_ext", "by_date", "flat"):
        raise HTTPException(status_code=400, detail="layout 只能是 by_type / by_ext / by_date / flat")
    if conflict not in ("rename", "skip", "overwrite"):
        raise HTTPException(status_code=400, detail="conflict 只能是 rename / skip / overwrite")

    try:
        min_size_mb = float(body.get("min_size_mb") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="min_size_mb 必须是数字")
    try:
        max_files = int(body.get("max_files") or 200000)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="max_files 必须是整数")

    clean = {
        "source_root": str(source_root),
        "target_root": str(target_root),
        "mode": mode,
        "layout": layout,
        "conflict": conflict,
        "exts": sorted(tb.parse_exts(body.get("exts"))),
        "min_size_mb": min_size_mb,
        "max_files": max_files,
    }
    return source_root, target_root, clean


def build_plan(body: dict) -> dict:
    """扫描源目录，生成搬家计划（纯函数，不动磁盘）。

    返回：plan（含 items / stats / token）。
    """
    source_root, target_root, cfg = _validate(body)
    exts = set(cfg["exts"])
    min_bytes = cfg["min_size_mb"] * 1024 * 1024

    files, _dirs, walk_stats = tb.walk_files(
        source_root, exts=None, max_files=cfg["max_files"])

    items = []
    reserved = set()
    skipped = 0
    conflicts = 0
    planned_bytes = 0

    for src in files:
        if exts and src.suffix.lower() not in exts:
            continue
        try:
            size = src.stat().st_size
        except OSError:
            continue
        if size < min_bytes:
            continue
        # 已经落在目标目录里的，不再搬
        if tb.is_inside(src, target_root):
            skipped += 1
            continue

        dst = _dest_for(src, source_root, target_root, cfg["layout"])
        exists = dst.exists()
        if exists:
            conflicts += 1

        if cfg["conflict"] == "skip" and exists:
            action = "skip"
            skipped += 1
        elif cfg["conflict"] == "rename" and exists:
            dst = _unique_path(dst, reserved)
            action = "rename"
            planned_bytes += size
        elif cfg["conflict"] == "overwrite" and exists:
            action = "overwrite"
            planned_bytes += size
        else:
            action = "move" if cfg["mode"] == "move" else "copy"
            planned_bytes += size

        items.append({
            "src": str(src),
            "dst": str(dst),
            "size": size,
            "action": action,
            "category": _categorize(src.suffix),
        })

    plan = {
        "source_root": cfg["source_root"],
        "target_root": cfg["target_root"],
        "mode": cfg["mode"],
        "layout": cfg["layout"],
        "conflict": cfg["conflict"],
        "exts": cfg["exts"],
        "min_size_mb": cfg["min_size_mb"],
        "max_files": cfg["max_files"],
        "items": items,
        "stats": {
            "planned": sum(1 for it in items if it["action"] != "skip"),
            "skipped": skipped,
            "conflicts": conflicts,
            "total_bytes": planned_bytes,
            "scanned": walk_stats["files"],
            "truncated": walk_stats["truncated"],
        },
    }
    plan["token"] = tb.make_token(PLUGIN, plan)
    return plan


def _persist_undo_record(mode: str, items: list) -> str:
    """把一次成功执行的搬移写入撤销记录库，返回 record_id。"""
    rec_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    data = _undo_store.load()
    records = data.get("records") or []
    records.append({
        "record_id": rec_id,
        "ts": tb.now_str(),
        "mode": mode,
        "items": items,
        "restored": False,
    })
    data["records"] = records
    _undo_store.save(data)
    return rec_id


def _trash_move_safe(path, note: str = "") -> dict:
    """调用内核回收站备份，并绕过内核 audit 关键字撞名问题。

    内核 trash_move 在审计时把记录里的 ``plugin`` 键又作为关键字传一遍，
    会抛 ``TypeError: audit() got multiple values for argument 'plugin'``；
    此时文件与回收站索引都已落盘（索引写入先于审计），这里补写审计并取回记录。
    备份记录仍进入内核共享索引，可由内核 trash_restore 恢复。
    """
    src = tb.norm_path(str(path))
    try:
        return tb.trash_move(src, plugin=PLUGIN, note=note)
    except TypeError as e:
        if "multiple values" not in str(e):
            raise
        data = tb.trash_load()
        rec = None
        for r in reversed(data.get("records", [])):
            if r.get("src") == str(src):
                rec = r
                break
        tb.audit(PLUGIN, "trash_move", src=str(src), note=note,
                 workaround="core audit plugin-key collision", error=str(e))
        if rec is None:
            raise
        return rec


def execute_plan(job, plan: dict) -> dict:
    """后台线程执行计划；成功项写入撤销记录。job 带 done/total 进度。"""
    run_items = [it for it in plan["items"] if it["action"] != "skip"]
    total = len(run_items)
    done = 0
    records = []
    failed = []

    for it in run_items:
        job.progress(done=done, total=total,
                     message="处理中 %d/%d" % (done, total))
        src = Path(it["src"])
        dst = Path(it["dst"])
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if it["action"] == "overwrite" and dst.exists():
                # 覆盖前先把旧文件搬进回收站备份，绝不直接覆盖丢失
                _trash_move_safe(dst, "搬家覆盖前备份")
            if plan["mode"] == "copy":
                shutil.copy2(str(src), str(dst))
            else:
                shutil.move(str(src), str(dst))  # 跨盘由 shutil 回退为复制后删除
            records.append({"src": it["src"], "dst": it["dst"], "size": it["size"]})
        except Exception as e:  # 占用 / 权限 / 同名：记下并继续
            failed.append({"src": it["src"], "dst": it["dst"], "error": "%s: %s" % (type(e).__name__, e)})
            tb.audit(PLUGIN, "move_fail", src=it["src"], dst=it["dst"], error=str(e))
        done += 1
        job.progress(done=done, total=total)

    record_id = ""
    if records:
        record_id = _persist_undo_record(plan["mode"], records)

    tb.audit(PLUGIN, "apply", mode=plan["mode"], layout=plan["layout"],
             planned=total, done=len(records), failed=len(failed),
             record_id=record_id)
    return {
        "record_id": record_id,
        "planned": total,
        "done": len(records),
        "failed": len(failed),
        "skipped": plan["stats"]["skipped"],
        "failed_detail": failed,
    }


def undo_record(record_id: str) -> dict:
    """按撤销记录反向执行。

    move 的反向：把目标处的文件移回原位；
    copy 的反向：把副本移进回收站 tb.trash_move（不永久删除）。
    原位已有同名文件则跳过，不覆盖。
    """
    data = _undo_store.load()
    records = data.get("records") or []
    rec = next((r for r in records if r.get("record_id") == record_id), None)
    if not rec:
        return {"ok": False, "error": "撤销记录不存在：%s" % record_id,
                "restored": 0, "skipped": 0, "skipped_detail": []}
    if rec.get("restored"):
        return {"ok": False, "error": "该记录已撤销过，不可重复撤销",
                "restored": 0, "skipped": 0, "skipped_detail": []}

    restored = []
    skipped_detail = []
    for it in reversed(rec.get("items", [])):
        dst = Path(it["dst"])
        src = Path(it["src"])
        if not dst.exists():
            skipped_detail.append({"dst": it["dst"], "why": "目标文件已不存在（可能被手动挪走）"})
            continue
        if rec["mode"] == "copy":
            # 副本进回收站，可从回收站再次恢复
            _trash_move_safe(dst, "撤销复制：副本进回收站")
            restored.append({"src": it["src"], "dst": it["dst"]})
            continue
        if src.exists():
            skipped_detail.append({"dst": it["dst"], "why": "原位置已有同名文件，已跳过不覆盖"})
            continue
        src.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(dst), str(src))
            restored.append({"src": it["src"], "dst": it["dst"]})
        except Exception as e:
            skipped_detail.append({"dst": it["dst"], "why": "%s: %s" % (type(e).__name__, e)})

    rec["restored"] = True
    rec["restored_at"] = tb.now_str()
    _undo_store.save(data)
    tb.audit(PLUGIN, "undo", record_id=record_id, mode=rec["mode"],
             restored=len(restored), skipped=len(skipped_detail))
    return {"ok": True, "restored": len(restored), "skipped": len(skipped_detail),
            "skipped_detail": skipped_detail}


# ------------------------------------------------------------------ 路由薄封装
def create_router():
    from fastapi import APIRouter, Body, Request

    r = APIRouter()

    @r.get("/env")
    def env():
        """支持的归类维度、扩展名分组表、上次策略。"""
        ext_groups = {name: sorted(exts) for name, exts in GROUPS.items()}
        ext_groups["其他"] = []
        return {
            "layouts": LAYOUTS,
            "modes": MODES,
            "conflicts": CONFLICTS,
            "ext_groups": ext_groups,
            "last_policy": _policy_store.load(),
        }

    @r.get("/policy")
    def policy_get():
        return {"policy": _policy_store.load()}

    @r.post("/save-policy")
    def policy_save(request: Request, body: dict = Body(...)):
        tb.require_session(request)
        policy = body.get("policy") if isinstance(body, dict) else None
        if not isinstance(policy, dict):
            policy = body
        _policy_store.save(policy)
        tb.audit(PLUGIN, "save_policy", policy=policy)
        return {"ok": True, "policy": policy}

    @r.get("/pick-dirs")
    def pick_dirs():
        """config.json 的 scan_roots + 常见目录建议（只读，不校验存在性）。"""
        scan_roots = []
        try:
            cfg = tb.read_text_smart(tb.CONFIG_PATH)[0]
            import json
            data = json.loads(cfg)
            scan_roots = data.get("scan_roots") or []
            if data.get("scan_root"):
                scan_roots = [data["scan_root"]] + scan_roots
        except Exception:
            pass
        suggestions = [
            "D:\\exe", "D:\\222\\媒体搬家", "D:\\exe\\桌面宠物",
            "D:\\NO-Steamtool-steam\\steamapps\\common",
        ]
        return {"scan_roots": scan_roots, "suggestions": suggestions}

    @r.post("/preview")
    def preview(request: Request, body: dict = Body(...)):
        tb.require_session(request)
        plan = build_plan(body)
        with _plans_lock:
            _plans[plan["token"]] = plan
        tb.audit(PLUGIN, "preview", source_root=plan["source_root"],
                 target_root=plan["target_root"], layout=plan["layout"],
                 mode=plan["mode"], conflict=plan["conflict"],
                 **plan["stats"])
        return {
            "plan_id": plan["token"],
            "token": plan["token"],
            "source_root": plan["source_root"],
            "target_root": plan["target_root"],
            "mode": plan["mode"],
            "layout": plan["layout"],
            "conflict": plan["conflict"],
            "items": plan["items"],
            "stats": plan["stats"],
        }

    @r.post("/apply")
    def apply(request: Request, body: dict = Body(...)):
        from fastapi import HTTPException
        tb.require_session(request)
        token = (body or {}).get("token") or ""
        with _plans_lock:
            plan = _plans.get(token)
        if plan is None:
            raise HTTPException(status_code=400, detail="计划令牌无效或已过期，请重新预览")
        if not tb.verify_token(PLUGIN, {k: v for k, v in plan.items() if k != "token"}, token):
            raise HTTPException(status_code=400, detail="计划内容与令牌不匹配，请重新预览")
        snapshot = _runner.submit("move", lambda job: execute_plan(job, plan),
                                  meta={"layout": plan["layout"], "mode": plan["mode"],
                                        "planned": plan["stats"]["planned"]})
        tb.audit(PLUGIN, "apply_submit", job_id=snapshot["id"], token=token)
        return {"job_id": snapshot["id"], "job": snapshot}

    @r.get("/job/{job_id}")
    def job_get(job_id: str):
        snap = _runner.get(job_id)
        if snap is None:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="作业不存在或已被清理")
        return snap

    @r.get("/jobs")
    def jobs_list():
        return {"jobs": _runner.list(limit=30)}

    @r.post("/undo")
    def undo(request: Request, body: dict = Body(...)):
        tb.require_session(request)
        record_id = (body or {}).get("record_id") or ""
        if not record_id:
            from fastapi import HTTPException
            raise HTTPException(status_code=400, detail="缺少 record_id")
        result = undo_record(record_id)
        return result

    @r.get("/undo-list")
    def undo_list():
        data = _undo_store.load()
        records = data.get("records") or []
        out = []
        for rec in reversed(records):
            out.append({
                "record_id": rec.get("record_id"),
                "ts": rec.get("ts"),
                "mode": rec.get("mode"),
                "restored": bool(rec.get("restored")),
                "count": len(rec.get("items") or []),
                "items": rec.get("items") or [],
            })
        return {"records": out}

    return r
