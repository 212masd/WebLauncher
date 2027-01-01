from __future__ import annotations

"""WebLauncher · 主 API 路由"""
import asyncio
import json
import logging
import os
import subprocess
import threading
import time

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from . import auth, scanner, taxonomy
from . import anchor as _anchor
from .config import (CONFIG_PATH, load_config, save_config,
                     get_scan_roots, normalize_roots, DEFAULT_PORT)
from .contract import (AppCreateBody, AppPatchBody, AppsBody, DriveRootBody,
                       ImportBatchBody, ImportOneBody, LaunchBody, LoginBody,
                       OpenPathBody, PasswordBody, RelocateBody, RescanBody,
                       RootsBody)
from .match import normalize_query, match_app as match_app_name

logger = logging.getLogger("weblauncher.api")

cfg_lock = threading.Lock()


def _get_cfg():
    return load_config()


def require_auth(request: Request):
    cfg = _get_cfg()
    token = request.cookies.get("wl_session")
    session = auth.get_session(token)
    if not session:
        raise HTTPException(401, "未登录或会话已过期")
    return session


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def lan_guard(request: Request, response_or_none=None):
    cfg = _get_cfg()
    if cfg.get("lan_only", True) and not auth.is_private_ip(client_ip(request)):
        raise HTTPException(403, "仅允许局域网访问")


router = APIRouter(dependencies=[])

# 请求体模型统一放在 weblauncher/contract.py（接口宪法），此处不再重复定义。


IMPORT_MAX_PER_DIR = 200      # 单个目录行递归时最多收录的 exe 数
IMPORT_MAX_LINES = 500        # 单次批量清单最多行数


# ---------------- 登录 ----------------
@router.post("/api/login")
def api_login(body: LoginBody, request: Request, response: Response):
    lan_guard(request)
    ip = client_ip(request)
    if not auth.login_check(ip):
        raise HTTPException(429, "失败次数过多，请 60 秒后再试")
    cfg = _get_cfg()
    if not auth.check_login(cfg, body.username, body.password):
        auth.login_record_fail(ip)
        logger.warning("登录失败 ip=%s", ip)
        raise HTTPException(401, "用户名或密码错误")
    auth.login_clear(ip)
    token = auth.create_session(cfg["username"], cfg.get("session_ttl_hours", 12))
    response.set_cookie("wl_session", token, httponly=True,
                        samesite="lax", max_age=12 * 3600)
    return {"ok": True}


@router.post("/api/logout")
def api_logout(request: Request, response: Response):
    auth.destroy_session(request.cookies.get("wl_session"))
    response.delete_cookie("wl_session")
    return {"ok": True}


@router.get("/api/me")
def api_me(request: Request):
    cfg = _get_cfg()
    token = request.cookies.get("wl_session")
    session = auth.get_session(token)
    return {
        "authed": session is not None,
        "username": cfg.get("username"),
        "lan_only": cfg.get("lan_only", True),
        "lan_ips": lan_ips(),
        "port": cfg.get("port", DEFAULT_PORT),
    }


# ---------------- 实时变更推送（SSE） ----------------
def _config_stamp() -> tuple[int, int]:
    """配置文件的 (mtime_ns, size)；任何写操作都会改变它，跨线程/跨进程都可靠。"""
    try:
        st = CONFIG_PATH.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return 0, 0


@router.get("/api/events")
async def api_events(request: Request):
    """Server-Sent Events：config.json 一有变化就推送 config 事件，前端据此秒级刷新列表。

    只发送变更版本号与时间戳，不发送任何应用数据/凭据；连接每 5 秒心跳保活。
    """
    lan_guard(request)
    last = _config_stamp()

    async def stream():
        nonlocal last
        try:
            yield 'event: ready\ndata: {"ok": true}\n\n'
        except (asyncio.CancelledError, GeneratorExit):
            return
        tick = 0
        while True:
            if await request.is_disconnected():
                break
            cur = _config_stamp()
            if cur != last:
                last = cur
                payload = json.dumps({"version": cur[0], "ts": time.strftime("%Y-%m-%d %H:%M:%S")},
                                     ensure_ascii=False)
                yield f"event: config\ndata: {payload}\n\n"
                tick = 0
            elif tick % 10 == 0:
                yield ": ping\n\n"
            tick += 1
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    })


def lan_ips() -> list[str]:
    ips = set()
    try:
        import socket
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ip = info[4][0]
            if auth.is_private_ip(ip):
                ips.add(ip)
    except Exception:
        pass
    if not ips:
        try:
            import socket as _s
            tmp = _s.socket(_s.AF_INET, _s.SOCK_DGRAM)
            tmp.connect(("223.5.5.5", 80))
            ips.add(tmp.getsockname()[0])
            tmp.close()
        except Exception:
            pass
    return sorted(ips)


# ---------------- 应用列表 / 扫描 ----------------
@router.get("/api/apps")
def api_apps(request: Request, q: Optional[str] = Query(None, description="按名称过滤（同前端 matchApp 规则）")):
    lan_guard(request)
    cfg = _get_cfg()
    apps = cfg.get("apps", [])
    roots = get_scan_roots(cfg)
    per_root = []
    for root in roots:
        count = sum(1 for a in apps if os.path.normpath(a.get("root", "")) == os.path.normpath(root))
        per_root.append({"root": root, "exists": os.path.isdir(root), "count": count})
    new_drives = scanner.detect_new_roots(cfg)
    total = len(apps)
    matched = apps
    if normalize_query(q):
        matched = [a for a in apps if match_app_name(a, q)]
    return {
        "apps": taxonomy.enrich_apps(matched),
        "total": total,
        "count": len(matched),
        "q": normalize_query(q),
        "scan_roots": roots,
        "per_root": per_root,
        "new_drives": new_drives,
        "stale_count": sum(1 for a in apps if a.get("stale")),
        "categories": scanner.CATEGORIES,
        "category_emoji": scanner.CATEGORY_EMOJI,
        "category_gradient": scanner.CATEGORY_GRADIENT,
    }


@router.get("/api/taxonomy")
def api_taxonomy(request: Request):
    """双维度分类索引：按目录（扫描根 → 分组 → 实际目录）× 按功能标签。只读。"""
    lan_guard(request)
    cfg = _get_cfg()
    return taxonomy.build_taxonomy(cfg.get("apps", []))


def _find_app(cfg: dict, app_id: str) -> Optional[dict]:
    return next((a for a in cfg.get("apps", []) if a.get("id") == app_id), None)


@router.get("/api/apps/{app_id}")
def api_app_get(app_id: str, request: Request):
    """单条查询。"""
    lan_guard(request)
    require_auth(request)
    cfg = _get_cfg()
    app = _find_app(cfg, app_id)
    if not app:
        raise HTTPException(404, "未找到该应用")
    return taxonomy.enrich_apps([app])[0]


@router.post("/api/apps", status_code=201)
def api_app_create(body: AppCreateBody, request: Request):
    """新建单条（显式版 import-one）：exe 必须是已存在的 .exe 或包含主程序的目录。"""
    lan_guard(request)
    require_auth(request)
    raw = _norm_user_path(body.exe)
    if not raw:
        raise HTTPException(400, "请填写 EXE 的绝对路径")
    if os.path.isdir(raw):
        exe, _k = scanner.pick_main_exe(raw, os.path.basename(raw) or raw,
                                        {"max_depth": 3, "max_dirs": 300, "time": 3})
        if not exe:
            raise HTTPException(400, "该目录内没有识别出主程序，请直接填 exe 路径")
    else:
        exe = raw
    if not _anchor.is_launchable(exe):
        raise HTTPException(400, "只支持 .exe / .lnk / .url 文件")
    if not os.path.isfile(exe):
        raise HTTPException(400, f"文件不存在：{exe}")
    entry = _entry_from_exe(exe, (body.name or "").strip() or None, body.category)
    if body.icon:
        entry["icon"] = body.icon
    entry["enabled"] = bool(body.enabled)
    entry["pinned"] = bool(body.pinned)
    entry["favorite"] = bool(body.favorite)
    if body.tags is not None:
        tags = taxonomy.sanitize_tags(body.tags)
        if tags:
            entry["tags"] = tags
    res = _apply_import([entry], request)
    if res["added_count"] == 0:
        raise HTTPException(409, "该 EXE 已在列表中（可用 PATCH 修改对应条目）")
    return {"ok": True, "app": res["added"][0], "count": res["total"]}


@router.patch("/api/apps/{app_id}")
def api_app_patch(app_id: str, body: AppPatchBody, request: Request):
    """改单条：只允许 name / category / icon / enabled / pinned / favorite。"""
    lan_guard(request)
    require_auth(request)
    patch = {k: v for k, v in body.dict(exclude_unset=True).items() if v is not None}
    if not patch:
        raise HTTPException(400, "没有要修改的字段")
    if "category" in patch:
        known = set(scanner.CATEGORIES)
        known.update(a.get("category") for a in _get_cfg().get("apps", []) if a.get("category"))
        if patch["category"] not in known:
            raise HTTPException(400, f"未知分类：{patch['category']}")
    if "name" in patch:
        patch["name"] = str(patch["name"]).strip()
        if not patch["name"]:
            raise HTTPException(400, "名称不能为空")
    if "tags" in patch:
        tags = taxonomy.sanitize_tags(patch.pop("tags"))
        patch["tags"] = tags
    with cfg_lock:
        cfg = _get_cfg()
        app = _find_app(cfg, app_id)
        if not app:
            raise HTTPException(404, "未找到该应用")
        app.update(patch)
        if "tags" in patch and not patch["tags"]:
            app.pop("tags", None)  # 清空显式标签 = 回到自动推断
        save_config(cfg)
    result = taxonomy.enrich_apps([app])[0]
    logger.info("修改应用 %s -> %s（来自 %s）", app_id, list(patch.keys()), client_ip(request))
    return {"ok": True, "app": result}


@router.delete("/api/apps/{app_id}")
def api_app_delete(app_id: str, request: Request):
    """删除单条：只从 config.json 移除，绝不删除磁盘文件。"""
    lan_guard(request)
    require_auth(request)
    with cfg_lock:
        cfg = _get_cfg()
        apps = cfg.get("apps", [])
        app = _find_app(cfg, app_id)
        if not app:
            raise HTTPException(404, "未找到该应用")
        cfg["apps"] = [a for a in apps if a.get("id") != app_id]
        save_config(cfg)
    logger.info("从列表移除 %s（未触碰磁盘，来自 %s）", app_id, client_ip(request))
    return {"ok": True, "removed": app_id, "deleted_files": False,
            "message": "已从列表移除，磁盘文件未做任何改动"}


@router.post("/api/rescan")
def api_rescan(body: RescanBody, request: Request):
    lan_guard(request)
    require_auth(request)
    cfg = _get_cfg()
    roots = normalize_roots(body.roots) if body.roots else get_scan_roots(cfg)
    scanned: list[dict] = []
    per_root = []
    for root in roots:
        if not os.path.isdir(root):
            per_root.append({"root": root, "exists": False, "count": 0})
            continue
        found = scanner.scan_root(root, force=body.force)
        per_root.append({"root": root, "exists": True, "count": len(found)})
        scanned.extend(found)
    with cfg_lock:
        cfg["apps"], stats = scanner.merge_apps_with_stats(cfg.get("apps"), scanned, roots)
        save_config(cfg)
    logger.info("重扫完成：%s，合并统计：%s", per_root, stats)
    return {"ok": True, "per_root": per_root, "count": len(cfg["apps"]), **stats}


@router.post("/api/scan-roots")
def api_scan_roots(body: RootsBody, request: Request):
    lan_guard(request)
    require_auth(request)
    roots = normalize_roots(body.scan_roots)
    if not roots:
        raise HTTPException(400, "扫描目录不能为空")
    with cfg_lock:
        cfg = _get_cfg()
        cfg["scan_roots"] = roots
        cfg["scan_root"] = roots[0]
        save_config(cfg)
    return {"ok": True, "scan_roots": roots}


@router.get("/api/drives")
def api_drives(request: Request):
    lan_guard(request)
    require_auth(request)
    cfg = _get_cfg()
    return {"drives": scanner.list_drives(),
            "new_drives": scanner.detect_new_roots(cfg),
            "scan_roots": get_scan_roots(cfg)}


@router.post("/api/drives/add-root")
def api_add_drive(body: DriveRootBody, request: Request):
    """把某个盘符（及其一个子目录）加入扫描根目录；只加盘符根，不自动狂扫。"""
    lan_guard(request)
    require_auth(request)
    drive = body.drive.strip().rstrip("\\/") + "\\"
    if not os.path.isdir(drive):
        raise HTTPException(400, f"盘符不存在：{drive}")
    with cfg_lock:
        cfg = _get_cfg()
        roots = get_scan_roots(cfg)
        if drive not in roots:
            roots.append(drive)
            cfg["scan_roots"] = roots
            save_config(cfg)
    return {"ok": True, "scan_roots": roots}


# ---------------- 导入应用（单条 EXE / 批量清单 / 目录） ----------------
def _norm_user_path(p: str) -> str:
    p = (p or "").strip().strip('"').strip("'")
    if not p:
        return ""
    p = os.path.expandvars(os.path.expanduser(p))
    return os.path.normpath(p)


def _entry_from_exe(exe: str, name: Optional[str] = None,
                    category: Optional[str] = None) -> dict:
    """把一个 EXE 绝对路径转成 apps 条目（与扫描器同构，custom=True 标记为用户导入）。"""
    exe = _norm_user_path(exe)
    d = os.path.dirname(exe)
    stem = os.path.splitext(os.path.basename(exe))[0]
    drive = os.path.splitdrive(d)[0] + "\\"
    kind = _anchor.kind_of(exe) or "folder"
    cat = category if category in scanner.CATEGORIES and category != "全部" else None
    return {
        "id": scanner.slugify(stem, 0),
        "name": name or scanner.beautify_name(stem),
        "root": drive if os.path.isdir(drive) else d,
        "dir": d,
        "exe": exe,
        "kind": kind,
        "category": cat or scanner.categorize(os.path.basename(d) + " " + stem),
        "icon": "",
        "enabled": True,
        "custom": True,
        "anchor": _anchor.make_anchor(exe, kind),
        "stale": False,
    }


def _scan_dir_exes(dirpath: str, limit: int) -> list[str]:
    """递归收集目录内 exe（限深度 4、限条数、跳过噪音目录）。"""
    out: list[str] = []
    base_depth = dirpath.rstrip("\\/").count(os.sep)
    for cur, dirs, files in os.walk(dirpath):
        if len(out) >= limit:
            break
        if cur.count(os.sep) - base_depth >= 4:
            dirs[:] = []
        dirs[:] = [x for x in dirs
                   if x.lower() not in scanner.SKIP_DIRS and not x.startswith("$")]
        for f in files:
            if len(out) >= limit:
                break
            if _anchor.kind_of(f):
                out.append(os.path.join(cur, f))
    return out


def _collect_paths(paths: list[str], recursive: bool):
    entries, skipped = [], []
    for raw in paths:
        p = _norm_user_path(raw)
        if not p:
            continue
        if os.path.isdir(p):
            if recursive:
                found = _scan_dir_exes(p, IMPORT_MAX_PER_DIR)
                if not found:
                    skipped.append({"path": p, "reason": "目录内没有 exe"})
                entries.extend(_entry_from_exe(f) for f in found)
            else:
                exe, _kind = scanner.pick_main_exe(
                    p, os.path.basename(p) or p,
                    {"max_depth": 3, "max_dirs": 300, "time": 3})
                if exe:
                    entries.append(_entry_from_exe(exe))
                else:
                    skipped.append({"path": p,
                                    "reason": "目录内未识别出主程序（可勾选递归，或直接填 exe 路径）"})
        elif os.path.isfile(p):
            if _anchor.is_launchable(p):
                entries.append(_entry_from_exe(p))
            else:
                skipped.append({"path": p, "reason": "不是 .exe / .lnk / .url 文件"})
        else:
            skipped.append({"path": p, "reason": "路径不存在"})
    return entries, skipped


def _apply_import(entries: list[dict], request: Request) -> dict:
    """按 exe 路径去重后写入 config.json，返回导入/重复明细。"""
    with cfg_lock:
        cfg = _get_cfg()
        apps = cfg.get("apps", [])
        seen = {os.path.normpath(a.get("exe", "")).lower()
                for a in apps if a.get("exe")}
        used_ids = {a.get("id") for a in apps}
        added, duplicates = [], []
        for e in entries:
            key = e["exe"].lower()
            if key in seen:
                duplicates.append(e["exe"])
                continue
            e["id"] = scanner._uniq(e["id"], used_ids)
            seen.add(key)
            apps.append(e)
            added.append(e)
        if added:
            cfg["apps"] = apps
            save_config(cfg)
        total = len(apps)
    logger.info("导入应用：新增 %s 条，重复 %s 条（来自 %s）",
                len(added), len(duplicates), client_ip(request))
    return {"ok": True,
            "added": [{"id": a["id"], "name": a["name"], "exe": a["exe"],
                       "category": a["category"]} for a in added],
            "added_count": len(added),
            "duplicates": duplicates,
            "duplicate_count": len(duplicates),
            "total": total}


@router.post("/api/import-one")
def api_import_one(body: ImportOneBody, request: Request):
    """单条导入：粘贴一个 EXE 的绝对路径。"""
    lan_guard(request)
    require_auth(request)
    exe = _norm_user_path(body.exe)
    if not exe:
        raise HTTPException(400, "请填写 EXE 的绝对路径")
    if not _anchor.is_launchable(exe):
        raise HTTPException(400, "只支持 .exe / .lnk / .url 文件（文件夹请走批量导入或扫描目录）")
    if not os.path.isfile(exe):
        raise HTTPException(400, f"文件不存在：{exe}")
    res = _apply_import([_entry_from_exe(exe, body.name, body.category)], request)
    if res["added_count"] == 0:
        raise HTTPException(409, "该 EXE 已在列表中，无需重复导入")
    return res


@router.post("/api/import-batch")
def api_import_batch(body: ImportBatchBody, request: Request):
    """批量导入：多行清单（每行一个 EXE 绝对路径或目录），可选递归。"""
    lan_guard(request)
    require_auth(request)
    lines = [ln.strip() for ln in (body.lines or "").replace("\r", "").split("\n")]
    paths = [ln for ln in lines if ln and not ln.startswith("#")]
    if not paths:
        raise HTTPException(400, "清单为空：每行填一个 EXE 绝对路径或目录")
    if len(paths) > IMPORT_MAX_LINES:
        raise HTTPException(400, f"单次最多 {IMPORT_MAX_LINES} 行，请分批导入")
    entries, skipped = _collect_paths(paths, body.recursive)
    if body.name_prefix:
        for e in entries:
            e["name"] = f"{body.name_prefix} {e['name']}"
    res = _apply_import(entries, request)
    res["skipped"] = skipped
    res["scanned_paths"] = len(paths)
    return res


# ---------------- 只读目录浏览（多窗格文件浏览器） ----------------
BROWSE_MAX_ITEMS = 400


def _inside_roots_ci(path: str, roots: list[str]) -> bool:
    """大小写不敏感的扫描根包含判断（Windows 下 D:\\exe 与 D:\\EXE 视为同一目录）。"""
    try:
        p = os.path.normcase(os.path.realpath(path))
        return any(p == os.path.normcase(os.path.realpath(r)) or
                   p.startswith(os.path.normcase(os.path.realpath(r)).rstrip("\\/") + os.sep)
                   for r in roots)
    except Exception:
        return False


@router.get("/api/browse")
def api_browse(request: Request,
               path: Optional[str] = Query(None, description="目录绝对路径；缺省为第一个扫描根")):
    """只读列出单个目录的直接子文件夹与可启动文件（.exe/.lnk/.url），严格限制在扫描根内。"""
    lan_guard(request)
    cfg = _get_cfg()
    roots = get_scan_roots(cfg)
    target = _norm_user_path(path) if path else ""
    if not target:
        target = next((r for r in roots if os.path.isdir(r)), roots[0] if roots else "")
    target = os.path.abspath(target)
    if not target or not _inside_roots_ci(target, roots):
        raise HTTPException(400, "安全拦截：目录不在允许的扫描范围内")
    if not os.path.isdir(target):
        raise HTTPException(400, f"目录不存在：{target}")
    dirs, exes = [], []
    try:
        with os.scandir(target) as it:
            for entry in it:
                if entry.name.lower() in scanner.SKIP_DIRS or entry.name.startswith("$"):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if len(dirs) < BROWSE_MAX_ITEMS:
                            dirs.append({"name": entry.name, "path": entry.path})
                    elif entry.is_file(follow_symlinks=False) and _anchor.kind_of(entry.name):
                        if len(exes) < BROWSE_MAX_ITEMS:
                            exes.append({"name": entry.name, "path": entry.path})
                except OSError:
                    continue
    except OSError as e:
        raise HTTPException(400, f"无法读取目录：{e}")
    dirs.sort(key=lambda x: x["name"].lower())
    exes.sort(key=lambda x: x["name"].lower())
    imported = {os.path.normcase(os.path.normpath(a.get("exe", ""))).lower(): a
                for a in cfg.get("apps", []) if a.get("exe")}
    items = []
    for e in exes:
        app = imported.get(os.path.normcase(os.path.normpath(e["path"])).lower())
        items.append({"name": e["name"], "path": e["path"],
                      "imported": app is not None,
                      "app_id": app.get("id") if app else None,
                      "app_name": app.get("name") if app else None})
    parent = os.path.dirname(target.rstrip("\\/"))
    if parent == target.rstrip("\\/"):
        parent = None
    return {"path": target, "parent": parent, "roots": roots,
            "dirs": dirs, "exes": items,
            "count": {"dirs": len(dirs), "exes": len(items)}}


# ---------------- 启动 / 打开文件夹 ----------------
@router.post("/api/launch")
def api_launch(body: LaunchBody, request: Request):
    lan_guard(request)
    require_auth(request)
    cfg = _get_cfg()
    app = next((a for a in cfg.get("apps", []) if a["id"] == body.app_id), None)
    if not app:
        raise HTTPException(404, "未找到该应用")
    ok, msg = _launch_app(app, cfg, client_ip(request))
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "message": msg}


@router.post("/api/open-folder")
def api_open_folder(body: LaunchBody, request: Request):
    lan_guard(request)
    require_auth(request)
    cfg = _get_cfg()
    app = next((a for a in cfg.get("apps", []) if a["id"] == body.app_id), None)
    if not app:
        raise HTTPException(404, "未找到该应用")
    ok, msg = _open_folder(app, cfg, client_ip(request))
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "message": msg}


@router.post("/api/open-path")
def api_open_path(body: OpenPathBody, request: Request):
    """按绝对路径打开本机文件管理器（文件可选中定位），绝不启动 EXE。"""
    lan_guard(request)
    require_auth(request)
    p = _norm_user_path(body.path)
    if not p:
        raise HTTPException(400, "路径不能为空")
    cfg = _get_cfg()
    roots = get_scan_roots(cfg)
    if os.path.isfile(p):
        folder = os.path.dirname(p)
    elif os.path.isdir(p):
        folder = p
    else:
        raise HTTPException(400, f"路径不存在：{p}")
    allowed = scanner.is_inside_any(folder, roots)
    if not allowed:
        # 用户导入的条目可能位于扫描根之外，允许打开其所在目录
        def _ci(x: str) -> str:
            return os.path.normcase(os.path.normpath(x or "")).lower()
        allowed = any(
            a.get("custom") and (_ci(a.get("exe")) == _ci(p) or _ci(a.get("dir")) == _ci(folder))
            for a in cfg.get("apps", [])
        )
    if not allowed:
        raise HTTPException(400, "安全拦截：目录不在允许的扫描范围内")
    try:
        if os.name == "nt":
            if body.reveal and os.path.isfile(p):
                subprocess.Popen(["explorer", "/select,", p], close_fds=True)
            else:
                os.startfile(folder)  # noqa
        else:
            subprocess.Popen(["xdg-open", folder], close_fds=True)
    except Exception as e:
        raise HTTPException(400, f"打开失败：{e}")
    logger.info("打开目录 [%s] (来自 %s)", folder, client_ip(request))
    return {"ok": True, "message": f"已在文件管理器中打开「{folder}」", "path": folder}


@router.post("/api/relocate")
def api_relocate(body: RelocateBody, request: Request):
    """失效条目重新定位：path 为空时按锚点自动查找，否则绑定到用户指定的新路径。"""
    lan_guard(request)
    require_auth(request)
    with cfg_lock:
        cfg = _get_cfg()
        app = _find_app(cfg, body.app_id)
        if not app:
            raise HTTPException(404, "未找到该应用")
        roots = get_scan_roots(cfg)
        new_path = _norm_user_path(body.path or "")
        if new_path:
            kind = _anchor.kind_of(new_path)
            if kind:
                if not os.path.isfile(new_path):
                    raise HTTPException(400, f"文件不存在：{new_path}")
            elif os.path.isdir(new_path):
                kind = "folder"
            else:
                raise HTTPException(400, "请填写存在的 .exe / .lnk / .url 文件或文件夹")
            if not scanner.is_inside_any(new_path, roots) and not app.get("custom"):
                raise HTTPException(400, "安全拦截：路径不在允许的扫描目录内")
            _anchor.apply_location(app, new_path, kind, roots)
            save_config(cfg)
            return {"ok": True, "app": app, "message": f"已重新定位到「{new_path}」"}
        if _anchor.relocate_entry(app, roots):
            save_config(cfg)
            return {"ok": True, "app": app, "message": f"已自动找回「{app.get('name')}」"}
        raise HTTPException(400, "自动定位未找到匹配项，请手动填写新路径")


def _launch_app(app: dict, cfg: dict, ip: str):
    exe = app.get("exe") or ""
    roots = get_scan_roots(cfg)
    if app.get("kind") == "folder" or not exe:
        return _open_folder(app, cfg, ip)
    if not os.path.isfile(exe):
        # 目录结构变动后，按稳定锚点实时找回，不依赖保存的旧绝对路径
        if _anchor.relocate_entry(app, roots) and os.path.isfile(app.get("exe") or ""):
            exe = app["exe"]
            save_config(cfg)
            logger.info("启动前自动重绑 [%s] -> %s", app.get("name"), exe)
        else:
            app["stale"] = True
            save_config(cfg)
            return False, "主程序已移动或删除（自动定位未找到），请点「重新定位」指定新路径"
    if not scanner.is_inside_any(exe, roots) and not app.get("custom"):
        logger.warning("拒绝启动越界路径：%s (来自 %s)", exe, ip)
        return False, "安全拦截：程序路径不在允许的扫描目录内（用户导入的条目除外）"
    try:
        if app.get("kind") in ("lnk", "url") or exe.lower().endswith((".lnk", ".url")):
            # 快捷方式交由 Shell 执行，保留参数、工作目录与提权语义
            if os.name == "nt":
                os.startfile(exe)  # noqa
            else:
                subprocess.Popen(["xdg-open", exe])
            logger.info("启动快捷方式 [%s] %s (来自 %s)", app.get("category"),
                        app.get("name"), ip)
            return True, f"已打开快捷方式「{app.get('name')}」"
        flags = 0
        if os.name == "nt":
            flags = 0x00000008 | 0x00000200  # DETACHED | NEW_PROCESS_GROUP
        p = subprocess.Popen([exe], cwd=os.path.dirname(exe), creationflags=flags,
                             close_fds=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        logger.info("启动 [%s] %s -> PID %s (来自 %s)", app.get("category"),
                    app.get("name"), p.pid, ip)
        return True, f"已启动「{app.get('name')}」"
    except Exception as e:
        return False, f"启动失败：{e}"


def _open_folder(app: dict, cfg: dict, ip: str):
    d = app.get("dir") or ""
    roots = get_scan_roots(cfg)
    if not d or not os.path.isdir(d):
        if _anchor.relocate_entry(app, roots) and os.path.isdir(app.get("dir") or ""):
            d = app["dir"]
            save_config(cfg)
            logger.info("打开目录前自动重绑 [%s] -> %s", app.get("name"), d)
        else:
            app["stale"] = True
            save_config(cfg)
            return False, "文件夹已移动或删除（自动定位未找到），请点「重新定位」"
    if not scanner.is_inside_any(d, get_scan_roots(cfg)) and not app.get("custom"):
        return False, "安全拦截：目录不在允许范围内（用户导入的条目除外）"
    try:
        if os.name == "nt":
            os.startfile(d)  # noqa
        else:
            subprocess.Popen(["xdg-open", d])
        return True, f"已打开「{app.get('name')}」所在文件夹"
    except Exception as e:
        return False, f"打开失败：{e}"


# ---------------- 管理条目 / 密码 ----------------
@router.post("/api/update-apps")
def api_update_apps(body: AppsBody, request: Request):
    lan_guard(request)
    require_auth(request)
    with cfg_lock:
        cfg = _get_cfg()
        cfg["apps"] = body.apps
        save_config(cfg)
    return {"ok": True, "count": len(body.apps)}


@router.post("/api/change-password")
def api_change_password(body: PasswordBody, request: Request):
    lan_guard(request)
    require_auth(request)
    with cfg_lock:
        cfg = _get_cfg()
        ok, msg = auth.change_password(cfg, body.old_password, body.new_password)
        if ok:
            save_config(cfg)
    if not ok:
        raise HTTPException(400, msg)
    return {"ok": True, "message": msg}
