from __future__ import annotations

"""WebLauncher · 主 API 路由"""
import logging
import os
import subprocess
import threading

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import auth, scanner
from .config import (CONFIG_PATH, load_config, save_config,
                     get_scan_roots, normalize_roots, DEFAULT_PORT)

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


class LoginBody(BaseModel):
    username: str
    password: str


class RescanBody(BaseModel):
    roots: Optional[List[str]] = None
    force: bool = True


class RootsBody(BaseModel):
    scan_roots: List[str]


class AppsBody(BaseModel):
    apps: List[dict]


class PasswordBody(BaseModel):
    old_password: str
    new_password: str


class DriveRootBody(BaseModel):
    drive: str


class LaunchBody(BaseModel):
    app_id: str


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
def api_apps(request: Request):
    lan_guard(request)
    cfg = _get_cfg()
    apps = cfg.get("apps", [])
    roots = get_scan_roots(cfg)
    per_root = []
    for root in roots:
        count = sum(1 for a in apps if os.path.normpath(a.get("root", "")) == os.path.normpath(root))
        per_root.append({"root": root, "exists": os.path.isdir(root), "count": count})
    new_drives = scanner.detect_new_roots(cfg)
    return {
        "apps": apps,
        "scan_roots": roots,
        "per_root": per_root,
        "new_drives": new_drives,
        "categories": scanner.CATEGORIES,
        "category_emoji": scanner.CATEGORY_EMOJI,
        "category_gradient": scanner.CATEGORY_GRADIENT,
    }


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
        cfg["apps"] = scanner.merge_apps(cfg.get("apps"), scanned)
        save_config(cfg)
    logger.info("重扫完成：%s", per_root)
    return {"ok": True, "per_root": per_root, "count": len(cfg["apps"])}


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


def _launch_app(app: dict, cfg: dict, ip: str):
    exe = app.get("exe") or ""
    roots = get_scan_roots(cfg)
    if app.get("kind") == "folder" or not exe:
        return _open_folder(app, cfg, ip)
    if not os.path.isfile(exe):
        return False, "主程序文件不存在（可能已被移动或删除）"
    if not scanner.is_inside_any(exe, roots):
        logger.warning("拒绝启动越界路径：%s (来自 %s)", exe, ip)
        return False, "安全拦截：程序路径不在允许的扫描目录内"
    try:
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
    if not d or not os.path.isdir(d):
        return False, "文件夹不存在"
    if not scanner.is_inside_any(d, get_scan_roots(cfg)):
        return False, "安全拦截：目录不在允许范围内"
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
