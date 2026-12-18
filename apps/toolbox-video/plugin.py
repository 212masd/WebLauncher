from __future__ import annotations

"""WebLauncher 工具箱插件 · toolbox-video（视频库管家）

把 tool-bat 里的「视频归类 / 系列归拢 / 分片打包 / 清单与播放列表」那套
BAT+Python 工具改写成单端口原生 Web 插件：

- 先预览（plan）→ 拿到与计划内容绑定的 token → 确认后 apply 后台执行
- 移动优先 os.replace，跨盘回退 shutil.move；复制用 shutil.copy2；冲突自动改名不覆盖
- 每次 apply 写撤销记录（data/toolbox/video_undo.json），可逐条还原
- 复用 _toolbox 公共内核：登录态 / 路径闸 / 带预算遍历 / 作业 / 审计 / 令牌

纯业务逻辑（scan/plan_xxx/execute_plan/undo_record/build_report）全部写成纯函数，
路由只做薄封装，方便在不启动 HTTP 服务的情况下直接单测。
"""
import json
import os
import re
import shutil
import sys
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))
from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

PLUGIN_NAME = "toolbox-video"
META = {
    "title": "视频库管家",
    "description": "视频归类 / 系列归拢 / 分片打包 / 清单与播放列表，先预览后执行、可撤销",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🎬",
}

# ------------------------------------------------------------------ 常量
MAX_PLAN_ITEMS = 2000          # 单次计划上限，超过提示分批
BIG_DIR_THRESHOLD = 200        # 超过这么多文件视为“超大目录”
TOP_N_DIRS = 20
REPORT_DIR = tb.DATA_DIR / "reports"
SPLIT_PREFIX = "batch_"

# 集数识别正则（与 10黄果视频系列归拢Skill/config/归拢配置.json 对齐）
EP_PATTERN_STRINGS = [
    r"[Ss]\d{1,2}[Ee]\d{1,3}",
    r"第\s*[0-9０-９]+\s*[集话期部]?",
    r"[Ee][Pp]?\s*[0-9]{1,3}",
    r"(?<![0-9])[0-9]{1,3}\s*$",
]
EP_PATTERNS = [re.compile(p) for p in EP_PATTERN_STRINGS]

RE_SERVER_TS = re.compile(r"^\s*\[\d{4}\.\d{1,2}\.\d{1,2}_\d{1,2}\.\d{1,2}\]\s*")
RE_RAW_TS = re.compile(r"^\s*\[\d{4}-\d{1,2}-\d{1,2}[ _]\d{1,2}-\d{1,2}-\d{1,2}\]\s*")
RE_BRACKET = re.compile(r"^\s*\[[^\[\]]{1,60}\]\s*")
RE_QUALITY = re.compile(
    r"[_\s\-]*(\d{3,4}\s*[pP]?\s*高清?|4[kK]|2160[pP]|1080[pP]|720[pP]|480[pP]|"
    r"[Hh][Ee][Vv][Cc]|[Xx]26[45]|[Aa][Aa][Cc]|[Ff][Ll][Aa][Cc]|[Bb][Dd][Rr][Ii][Pp]|"
    r"[Ww][Ee][Bb][Rr][Ii][Pp]|[_-]fix|高清|超清|蓝光).*$"
)
ILLEGAL_FN = re.compile(r'[\\/:*?"<>|\r\n\t]')
_FULL = "０１２３４５６７８９"
_HALF = "0123456789"
_TRANS_DIGIT = str.maketrans(_FULL, _HALF)

# ------------------------------------------------------------------ 状态存储
_plans_store = tb.Store("toolbox-video-plans", default={"plans": {}})
_undo_store = tb.Store("video_undo", default={"records": []})
_runner = tb.JobRunner(PLUGIN_NAME)

_plans = {}  # plan_id -> entry（内存缓存，持久化在 plans_store）


def _load_plans() -> None:
    global _plans
    try:
        _plans = _plans_store.load().get("plans", {}) or {}
    except Exception:
        _plans = {}


def _save_plans() -> None:
    _plans_store.save({"plans": _plans})


_load_plans()


# ==================================================================
# 纯函数：文件名清洗 / 系列提取（可单测）
# ==================================================================
def _safe_folder(name: str, fallback: str = "未分类") -> str:
    name = ILLEGAL_FN.sub("_", str(name)).strip(" .")
    name = name[:80].strip()
    return name or fallback


def _clean_stem(stem: str) -> str:
    """剥掉时间戳前缀、方括号块、画质尾巴，归一空白。"""
    s = str(stem or "")
    s = RE_SERVER_TS.sub("", s)
    s = RE_RAW_TS.sub("", s)
    prev = None
    while prev != s:
        prev = s
        s = RE_BRACKET.sub("", s)
    s = RE_QUALITY.sub("", s)
    s = s.replace("　", " ")
    s = re.sub(r"\s+", " ", s)
    return s.strip(" _-—")


def extract_series(stem: str):
    """从文件名（不含扩展名）提取 (系列名, 集数文本或 None)。

    判定顺序与 grouper.py 一致：依次尝试配置里的集数正则，
    命中后把集数标记之前的部分作为系列名；都没命中则整段标题作为系列名。
    """
    s = _clean_stem(stem).translate(_TRANS_DIGIT)
    for pat in EP_PATTERNS:
        m = pat.search(s)
        if m:
            ep = m.group(0).strip()
            series = s[:m.start()].strip(" _-—:：，,、")
            return (series or s).strip(), ep
    return s.strip(), None


def _norm_key(name: str) -> str:
    if not name:
        return ""
    s = unicodedata.normalize("NFKC", str(name)).lower()
    s = re.sub(r"[\s　_\-—–·.,，。:：;；!！?？'\"“”‘’\[\]【】()（）]+", "", s)
    return s


def _file_size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _unique_dest(dst: Path) -> Path:
    """目标已存在时加 (1)/(2) 后缀，绝不覆盖。"""
    if not dst.exists():
        return dst
    stem, suffix = dst.stem, dst.suffix
    n = 1
    while True:
        cand = dst.with_name("%s (%d)%s" % (stem, n, suffix))
        if not cand.exists():
            return cand
        n += 1


# ==================================================================
# 纯函数：扫描统计
# ==================================================================
def scan_library(root: Path, exts=None, max_depth: int = 12) -> dict:
    files, dirs, stats = tb.walk_files(
        root, exts=exts, max_depth=max_depth, time_budget=25.0
    )

    total_size = 0
    ext_dist = {}
    first_level = {}
    dir_file_count = {}
    names = {}
    oldest = None
    newest = None

    for f in files:
        size = _file_size(f)
        total_size += size
        ext = f.suffix.lower()
        ext_dist[ext] = ext_dist.get(ext, 0) + 1
        try:
            rel = f.relative_to(root)
            top = rel.parts[0] if len(rel.parts) > 1 else "(根目录)"
        except ValueError:
            top = "(根目录)"
        first_level[top] = first_level.get(top, 0) + 1
        parent = str(f.parent)
        dir_file_count[parent] = dir_file_count.get(parent, 0) + 1
        names.setdefault(f.name, []).append(str(f))
        try:
            mt = f.stat().st_mtime
        except OSError:
            continue
        if oldest is None or mt < oldest[0]:
            oldest = (mt, f)
        if newest is None or mt > newest[0]:
            newest = (mt, f)

    ext_dist_sorted = sorted(ext_dist.items(), key=lambda kv: -kv[1])
    top_dirs = sorted(first_level.items(), key=lambda kv: -kv[1])[:TOP_N_DIRS]
    empty_dirs = [str(d) for d in dirs if dir_file_count.get(str(d), 0) == 0]
    big_dirs = [
        {"dir": k, "files": v}
        for k, v in sorted(dir_file_count.items(), key=lambda kv: -kv[1])
        if v > BIG_DIR_THRESHOLD
    ]
    dup_groups = [
        {"name": name, "count": len(paths), "paths": paths}
        for name, paths in names.items()
        if len(paths) > 1
    ]

    def _fmt(item):
        if not item:
            return None
        return {"time": datetime.fromtimestamp(item[0]).strftime("%Y-%m-%d %H:%M:%S"),
                "file": str(item[1])}

    return {
        "root": str(root),
        "video_count": len(files),
        "total_size": tb.human_size(total_size),
        "total_size_bytes": total_size,
        "ext_distribution": [{"ext": k, "count": v} for k, v in ext_dist_sorted],
        "top_dirs": [{"dir": k, "files": v} for k, v in top_dirs],
        "empty_dir_count": len(empty_dirs),
        "empty_dirs": empty_dirs[:200],
        "big_dirs": big_dirs[:50],
        "big_dir_threshold": BIG_DIR_THRESHOLD,
        "duplicate_name_groups": dup_groups,
        "oldest": _fmt(oldest),
        "newest": _fmt(newest),
        "scan_stats": stats,
    }


# ==================================================================
# 纯函数：三类预览计划
# ==================================================================
def _collect_videos(root: Path, exts=None):
    files, _, _ = tb.walk_files(root, exts=exts, time_budget=25.0)
    return sorted(files, key=lambda p: p.name)


def plan_classify(root: Path, keywords: list, mode: str) -> list:
    """关键词归类：文件名命中关键词 -> 归入 <root>\\<关键词>\\。"""
    kws = [str(k).strip() for k in (keywords or []) if str(k).strip()]
    safe_kws = {_safe_folder(k) for k in kws}
    items = []
    for f in _collect_videos(root):
        if f.parent.name in safe_kws:
            continue  # 已在对应归类目录里，避免反复搬运
        hit = next((kw for kw in kws if kw in f.name), None)
        if not hit:
            continue
        dst_dir = root / _safe_folder(hit)
        items.append({
            "src": str(f),
            "dst": str(dst_dir / f.name),
            "size": _file_size(f),
            "kind": "classify",
            "label": _safe_folder(hit),
        })
    return items


def plan_series(root: Path, mode: str) -> list:
    """系列归拢：识别 S01E02 / 第01集 / EP01 / _01_ / 纯数字结尾，按系列前缀建目录。"""
    items = []
    folders_seen = {}
    for f in _collect_videos(root):
        series, ep = extract_series(f.stem)
        if ep is None:
            continue  # 识别不出集数标记的散文件保持原位，不乱建目录
        folder = _safe_folder(series or "未分类")
        if f.parent.name == folder:
            continue  # 已在该系列目录里
        folders_seen.setdefault(_norm_key(series), folder)
        dst_dir = root / folder
        items.append({
            "src": str(f),
            "dst": str(dst_dir / f.name),
            "size": _file_size(f),
            "kind": "series",
            "label": folder,
            "episode": ep,
        })
    return items


def plan_split(root: Path, per_dir: int) -> list:
    """分片打包：每 N 个视频切进 batch_01 / batch_02 …。"""
    per_dir = int(per_dir or 20)
    if per_dir < 1:
        per_dir = 1
    files = _collect_videos(root)
    items = []
    for idx, f in enumerate(files):
        batch = idx // per_dir + 1
        folder = "%s%02d" % (SPLIT_PREFIX, batch)
        if f.parent.name == folder:
            continue
        dst_dir = root / folder
        items.append({
            "src": str(f),
            "dst": str(dst_dir / f.name),
            "size": _file_size(f),
            "kind": "split",
            "label": folder,
        })
    return items


# ==================================================================
# 纯函数：执行计划 / 撤销 / 报告
# ==================================================================
def _execute_plan(payload: dict, job=None) -> dict:
    """真正执行计划。move：os.replace 优先，跨盘回退 shutil.move；copy：shutil.copy2。

    返回汇总；同时生成一条撤销记录写入 video_undo.json。
    """
    items = payload.get("items", [])
    mode = payload.get("mode", "move")
    kind = payload.get("kind", "unknown")
    moves = []
    created_dirs = []
    moved = 0
    copied = 0
    skipped = 0
    errors = []

    total = len(items)
    for idx, it in enumerate(items):
        if job is not None:
            job.progress(done=idx, total=total, message="处理 %d/%d" % (idx + 1, total))
        src = Path(it["src"])
        dst = Path(it["dst"])
        if not src.exists():
            skipped += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.parent.exists():
            created_dirs.append(str(dst.parent))
        final_dst = _unique_dest(dst)
        try:
            if mode == "copy":
                shutil.copy2(str(src), str(final_dst))
                copied += 1
            else:
                try:
                    os.replace(str(src), str(final_dst))
                except OSError:
                    shutil.move(str(src), str(final_dst))
                moved += 1
            moves.append({"src": str(src), "dst": str(final_dst), "mode": mode})
        except Exception as e:  # 单条失败不拖垮整批
            skipped += 1
            errors.append({"src": str(src), "error": "%s: %s" % (type(e).__name__, e)})

    record = {
        "id": datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6],
        "ts": tb.now_str(),
        "kind": kind,
        "mode": mode,
        "root": payload.get("root", ""),
        "moves": moves,
        "created_dirs": created_dirs,
        "restored": False,
    }
    records = _undo_store.load().get("records", [])
    records.append(record)
    _undo_store.save({"records": records})

    tb.audit(PLUGIN_NAME, "apply", kind=kind, mode=mode,
              moved=moved, copied=copied, skipped=skipped, record_id=record["id"])

    return {
        "record_id": record["id"],
        "moved": moved,
        "copied": copied,
        "skipped": skipped,
        "errors": errors,
        "total": total,
    }


def _undo_record(rec: dict) -> tuple:
    """按移动记录逆序还原；清理本次新建且已空的目录。"""
    moves = list(reversed(rec.get("moves", [])))
    restored = 0
    for m in moves:
        cur = Path(m["dst"])
        orig = Path(m["src"])
        if not cur.exists():
            continue
        if m.get("mode") == "copy":
            # 复制模式撤销：把副本停放到插件隔离回收目录（不覆盖源、不彻底删除）
            trash_dir = tb.DATA_DIR / "_video_trash" / rec["id"]
            trash_dir.mkdir(parents=True, exist_ok=True)
            park = trash_dir / cur.name
            if park.exists():
                park = _unique_dest(park)
            try:
                os.replace(str(cur), str(park))
            except OSError:
                shutil.move(str(cur), str(park))
            restored += 1
            continue
        orig.parent.mkdir(parents=True, exist_ok=True)
        target = orig
        if orig.exists():
            target = _unique_dest(orig)
        try:
            try:
                os.replace(str(cur), str(target))
            except OSError:
                shutil.move(str(cur), str(target))
            restored += 1
        except Exception as e:
            return False, "还原失败：%s: %s" % (type(e).__name__, e)
    for d in reversed(rec.get("created_dirs", [])):
        dp = Path(d)
        try:
            if dp.is_dir() and not any(dp.iterdir()):
                dp.rmdir()
        except OSError:
            pass
    return True, "已还原 %d 个文件" % restored


def build_report(root: Path) -> dict:
    """在 data/toolbox/reports/ 生成 TXT 清单 + M3U 播放列表。"""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    files = _collect_videos(root)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    txt_path = REPORT_DIR / ("video_list_%s.txt" % stamp)
    m3u_path = REPORT_DIR / ("video_playlist_%s.m3u" % stamp)

    lines = [
        "# 视频清单 · 生成于 %s" % tb.now_str(),
        "# 目录：%s" % root,
        "# 视频数：%d" % len(files),
        "",
        "相对路径\t大小\t修改时间",
    ]
    m3u = ["#EXTM3U", "# 视频库管家生成 · %s" % tb.now_str(), "# 目录：%s" % root]
    for f in files:
        try:
            mt = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        except OSError:
            mt = ""
        rel = f.relative_to(root)
        lines.append("%s\t%s\t%s" % (rel, tb.human_size(_file_size(f)), mt))
        m3u.append("#EXTINF:-1,%s" % f.name)
        m3u.append(str(f))

    txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    m3u_path.write_text("\n".join(m3u) + "\n", encoding="utf-8")
    tb.audit(PLUGIN_NAME, "report", root=str(root), count=len(files),
             txt=str(txt_path), m3u=str(m3u_path))
    return {"txt": str(txt_path), "m3u": str(m3u_path), "count": len(files)}


def clean_empty_dirs(root: Path) -> dict:
    """清理空目录（只 rmdir 空壳，绝不删除有文件的目录）。"""
    _, dirs, _ = tb.walk_files(root, time_budget=25.0)
    removed = []
    for d in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        try:
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
                removed.append(str(d))
        except OSError:
            pass
    tb.audit(PLUGIN_NAME, "clean_empty_dirs", root=str(root), removed=len(removed))
    return {"removed": removed, "count": len(removed)}


# ==================================================================
# 计划登记 / 令牌
# ==================================================================
def _register_plan(kind: str, root: Path, mode: str, items: list) -> dict:
    payload = {"kind": kind, "root": str(root), "mode": mode, "items": items}
    token = tb.make_token(PLUGIN_NAME, payload)
    plan_id = uuid.uuid4().hex[:12]
    entry = {
        "plan_id": plan_id,
        "payload": payload,
        "token": token,
        "created": tb.now_str(),
        "applied": False,
    }
    _plans[plan_id] = entry
    _save_plans()
    return {
        "plan_id": plan_id,
        "token": token,
        "count": len(items),
        "mode": mode,
        "root": str(root),
        "items": items,
    }


def _load_config_scan_roots() -> list:
    try:
        cfg = json.loads(tb.CONFIG_PATH.read_text(encoding="utf-8"))
        roots = cfg.get("scan_roots") or []
        if not roots and cfg.get("scan_root"):
            roots = [cfg.get("scan_root")]
        return [str(r) for r in roots]
    except Exception:
        return []


# ==================================================================
# 路由
# ==================================================================
def create_router():
    from fastapi import APIRouter, HTTPException, Request

    r = APIRouter()

    def _check_root(root_str: str, must_exist: bool = True) -> Path:
        path, err = tb.check_target(root_str, must_exist=must_exist)
        if err:
            raise HTTPException(status_code=400, detail=err)
        return path

    async def _body(request: Request) -> dict:
        try:
            data = await request.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    # ---- 环境信息（只读）----
    @r.get("/env")
    def env():
        return {
            "plugin": PLUGIN_NAME,
            "video_exts": sorted(tb.VIDEO_EXTS),
            "scan_roots": _load_config_scan_roots(),
            "episode_patterns": EP_PATTERN_STRINGS,
            "max_plan_items": MAX_PLAN_ITEMS,
            "big_dir_threshold": BIG_DIR_THRESHOLD,
        }

    # ---- 扫描概览（只读）----
    @r.post("/scan")
    async def scan(request: Request):
        tb.require_session(request)          # 只读但会暴露目录结构，仍需登录
        body = await _body(request)
        root = _check_root(body.get("root", ""))
        exts = body.get("exts") or None
        max_depth = int(body.get("max_depth") or 12)
        return scan_library(root, exts=exts, max_depth=max_depth)

    # ---- 三类预览计划（写操作需登录）----
    @r.post("/plan/classify")
    async def plan_classify_route(request: Request):
        tb.require_session(request)
        body = await _body(request)
        root = _check_root(body.get("root", ""))
        keywords = body.get("keywords") or []
        mode = body.get("mode", "move")
        if mode not in ("move", "copy"):
            raise HTTPException(status_code=400, detail="mode 只能是 move 或 copy")
        items = plan_classify(root, keywords, mode)
        if len(items) > MAX_PLAN_ITEMS:
            raise HTTPException(status_code=400,
                                detail="计划共 %d 项，超过 %d 项上限，请分批处理"
                                       % (len(items), MAX_PLAN_ITEMS))
        return _register_plan("classify", root, mode, items)

    @r.post("/plan/series")
    async def plan_series_route(request: Request):
        tb.require_session(request)
        body = await _body(request)
        root = _check_root(body.get("root", ""))
        mode = body.get("mode", "move")
        if mode not in ("move", "copy"):
            raise HTTPException(status_code=400, detail="mode 只能是 move 或 copy")
        items = plan_series(root, mode)
        if len(items) > MAX_PLAN_ITEMS:
            raise HTTPException(status_code=400,
                                detail="计划共 %d 项，超过 %d 项上限，请分批处理"
                                       % (len(items), MAX_PLAN_ITEMS))
        return _register_plan("series", root, mode, items)

    @r.post("/plan/split")
    async def plan_split_route(request: Request):
        tb.require_session(request)
        body = await _body(request)
        root = _check_root(body.get("root", ""))
        mode = body.get("mode", "move")
        per_dir = int(body.get("per_dir") or 20)
        if mode not in ("move", "copy"):
            raise HTTPException(status_code=400, detail="mode 只能是 move 或 copy")
        items = plan_split(root, per_dir)
        if len(items) > MAX_PLAN_ITEMS:
            raise HTTPException(status_code=400,
                                detail="计划共 %d 项，超过 %d 项上限，请分批处理"
                                       % (len(items), MAX_PLAN_ITEMS))
        return _register_plan("split", root, mode, items)

    # ---- 执行计划（校验 token，后台作业）----
    @r.post("/apply")
    async def apply(request: Request):
        tb.require_session(request)
        body = await _body(request)
        plan_id = str(body.get("plan_id", ""))
        token = str(body.get("token", ""))
        entry = _plans.get(plan_id)
        if not entry:
            raise HTTPException(status_code=404, detail="计划不存在或已过期，请重新预览")
        if not tb.verify_token(PLUGIN_NAME, entry["payload"], token):
            raise HTTPException(status_code=400,
                                detail="计划内容已变更或令牌失效，请重新生成预览计划")
        payload = entry["payload"]
        job = _runner.submit(
            "apply",
            lambda j: _execute_plan(payload, j),
            meta={"kind": payload.get("kind"), "count": len(payload.get("items", []))},
        )
        entry["applied"] = True
        _save_plans()
        return {"job_id": job["id"], "plan_id": plan_id, "count": len(payload["items"])}

    @r.get("/job/{job_id}")
    def job_status(job_id: str):
        job = _runner.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="作业不存在")
        return job

    @r.get("/jobs")
    def jobs():
        return {"jobs": _runner.list(limit=20)}

    # ---- 撤销 ----
    @r.post("/undo")
    async def undo(request: Request):
        tb.require_session(request)
        body = await _body(request)
        record_id = str(body.get("record_id", ""))
        records = _undo_store.load().get("records", [])
        rec = next((x for x in records if x["id"] == record_id), None)
        if not rec:
            raise HTTPException(status_code=404, detail="撤销记录不存在")
        if rec.get("restored"):
            raise HTTPException(status_code=400, detail="该记录已撤销过")
        ok, msg = _undo_record(rec)
        if not ok:
            raise HTTPException(status_code=500, detail=msg)
        rec["restored"] = True
        rec["restored_at"] = tb.now_str()
        _undo_store.save({"records": records})
        tb.audit(PLUGIN_NAME, "undo", record_id=record_id)
        return {"ok": True, "message": msg, "record_id": record_id}

    @r.get("/undo-list")
    def undo_list():
        records = _undo_store.load().get("records", [])
        out = [
            {
                "id": x["id"], "ts": x.get("ts"), "kind": x.get("kind"),
                "mode": x.get("mode"), "root": x.get("root"),
                "moves": len(x.get("moves", [])), "restored": x.get("restored", False),
            }
            for x in reversed(records)
        ]
        return {"records": out}

    # ---- 生成清单 / 播放列表 ----
    @r.post("/report")
    async def report(request: Request):
        tb.require_session(request)
        body = await _body(request)
        root = _check_root(body.get("root", ""))
        return build_report(root)

    # ---- 空目录清理（独立接口，必须输入确认文本）----
    @r.post("/clean-empty-dirs")
    async def clean_dirs(request: Request):
        tb.require_session(request)
        body = await _body(request)
        confirm = str(body.get("confirm", ""))
        if confirm != "我确认清理空目录":
            raise HTTPException(status_code=400,
                                detail="需在确认框输入「我确认清理空目录」才能继续")
        root = _check_root(body.get("root", ""))
        return clean_empty_dirs(root)

    return r
