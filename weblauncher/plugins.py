from __future__ import annotations

"""WebLauncher · 插件系统

每个插件是 apps/<name>/ 下的一个目录，内含 plugin.py，可选 static/ 目录：

    apps/sample-clock/plugin.py:
        META = {"title": "时钟", "description": "一个示例插件", "version": "1.0.0"}
        def create_router():
            from fastapi import APIRouter
            r = APIRouter()
            @r.get("/api/now")
            def now(): return {"now": ...}
            return r

宿主把插件挂载在 /apps/<name>/ 下：
- plugin.py 的路由（API）
- static/ 目录（前端，访问 /apps/<name>/ 即返回 static/index.html）

支持热加载：POST /api/admin/plugins/reload 重新发现插件；
后台线程每 10s 监听 apps/ 目录变化并自动刷新（不重启进程）。
"""
import importlib.util
import logging
import sys
import threading
import time
from contextlib import AsyncExitStack
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import BASE_DIR

logger = logging.getLogger("weblauncher.plugins")

APPS_DIR = BASE_DIR / "apps"

# name -> {"meta": dict, "router": APIRouter, "static": Path, "dir": Path, "error": str}
_registry: dict[str, dict] = {}
_registry_lock = threading.Lock()
_last_snapshot: dict[str, float] = {}

sys.path.insert(0, str(APPS_DIR))


def _load_plugin(dir_path: Path) -> dict:
    """加载单个插件目录，返回注册项；失败时带 error 信息，不影响其他插件。"""
    name = dir_path.name
    entry: dict = {"meta": {"title": name}, "router": None, "static": None,
                   "static_app": None, "all_paths": False, "dir": dir_path, "error": ""}
    plugin_py = dir_path / "plugin.py"
    try:
        if not plugin_py.exists():
            raise FileNotFoundError("缺少 plugin.py")
        mod_name = f"wl_plugin_{name}"
        spec = importlib.util.spec_from_file_location(mod_name, plugin_py)
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        spec.loader.exec_module(module)
        meta = getattr(module, "META", {}) or {}
        entry["meta"] = {
            "title": meta.get("title", name),
            "description": meta.get("description", ""),
            "version": meta.get("version", ""),
            "group": meta.get("group", ""),
            "icon": meta.get("icon", ""),
        }
        # mount_all: 插件接管 /apps/<name>/ 下所有路径（用于子进程托管 + 反向代理类插件）
        entry["all_paths"] = bool(meta.get("mount_all"))
        router = getattr(module, "create_router", None)
        if callable(router):
            r = router()
            if not isinstance(r, APIRouter):
                raise TypeError("create_router() 必须返回 fastapi.APIRouter")
            entry["router"] = r
        static_dir = dir_path / "static"
        if static_dir.is_dir():
            entry["static"] = static_dir
            entry["static_app"] = StaticFiles(directory=static_dir, html=True)
        else:
            if entry["router"] is None:
                logger.warning("插件 %s 无路由也无 static，仍会注册占位", name)
    except Exception as e:
        entry["error"] = f"{type(e).__name__}: {e}"
        logger.error("加载插件 %s 失败：%s", name, e)
    return entry


def refresh_plugins() -> dict[str, dict]:
    """重新扫描 apps/ 目录，加载新插件，卸载已删除插件。"""
    APPS_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = {p.name: p.stat().st_mtime for p in APPS_DIR.iterdir()
                if p.is_dir() and not p.name.startswith("_")
                and (p / "plugin.py").exists()}  # 只注册真正的插件；_ 开头为内部目录
    with _registry_lock:
        for name in [n for n in _registry if n not in snapshot]:
            _registry.pop(name, None)
            logger.info("插件已卸载：%s", name)
        for name, mtime in snapshot.items():
            if name in _registry:
                continue
            _registry[name] = _load_plugin(APPS_DIR / name)
            logger.info("插件已加载：%s -> /apps/%s/", name, name)
        _last_snapshot.clear()
        _last_snapshot.update(snapshot)
        return dict(_registry)


def get_plugins() -> dict[str, dict]:
    with _registry_lock:
        return dict(_registry)


def watcher_loop(stop: threading.Event, interval: float = 10.0):
    """后台监视 apps/ 目录，新插件出现即热加载。"""
    while not stop.wait(interval):
        try:
            snapshot = {p.name: p.stat().st_mtime
                        for p in APPS_DIR.iterdir()
                        if p.is_dir() and not p.name.startswith("_")}
            if snapshot != _last_snapshot:
                refresh_plugins()
        except Exception as e:
            logger.warning("插件监视出错：%s", e)


def start_watcher(stop: threading.Event):
    t = threading.Thread(target=watcher_loop, args=(stop,), daemon=True,
                         name="plugin-watcher")
    t.start()
    return t


# 挂载：/apps/{name}/... 动态网关（ASGI 级分发，刷新注册表即可生效）
# ------------------------------------------------------------------
class PluginGateway:
    """挂在 /apps 的 ASGI 网关：
    - GET  /apps               插件列表
    - POST /apps/reload        重新加载
    - /apps/<name>/api/...     转发给插件 APIRouter
    - /apps/<name>/...         转发给插件 static/（StaticFiles, html=True）
    """

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return
        from starlette.responses import JSONResponse
        path = scope["path"]
        # 兼容不同 Starlette 版本：Mount 可能保留也可能剥掉 /apps 前缀
        if path == "/apps" or path.startswith("/apps/"):
            path = path[len("/apps"):] or "/"
        parts = [p for p in path.split("/") if p]
        if not parts:
            return await JSONResponse(
                [{"name": n, **it["meta"], "error": it["error"],
                  "has_ui": it["static"] is not None}
                 for n, it in sorted(get_plugins().items())]
            )(scope, receive, send)
        if parts[0] == "reload" and scope["method"] == "POST":
            refresh_plugins()
            return await JSONResponse({"ok": True, "count": len(get_plugins())})(
                scope, receive, send)

        name = parts[0]
        rest = "/" + "/".join(parts[1:])
        has_trailing_slash = path.endswith("/")
        item = get_plugins().get(name)
        if not item:
            return await JSONResponse({"detail": f"插件不存在：{name}"}, status_code=404)(
                scope, receive, send)
        sub_scope = dict(scope)
        sub_scope["root_path"] = scope.get("root_path", "") + f"/apps/{name}"

        # 落地页：static/index.html（all_paths 插件用 landing 页承载控制按钮 + iframe）
        if rest == "/":
            if not has_trailing_slash:
                # 无尾斜杠时重定向，保证页面内相对路径（ctrl/…、app/…）解析正确
                from starlette.responses import RedirectResponse
                return await RedirectResponse(f"/apps/{name}/", status_code=307)(
                    scope, receive, send)
            if item["static_app"]:
                static_scope = dict(sub_scope)
                static_scope["path"] = "/"
                return await item["static_app"](static_scope, receive, send)

        if item["router"]:
            if item["all_paths"]:
                # 整路径挂载：插件路由自己决定如何处理（/ctrl/... 控制接口、/app/... 代理）
                api_scope = dict(sub_scope)
                api_scope["path"] = rest
            elif rest == "/api" or rest.startswith("/api/"):
                api_scope = dict(sub_scope)
                api_scope["path"] = rest[4:] if rest.startswith("/api/") else "/"
                api_scope["root_path"] += "/api"
            else:
                api_scope = None
            if api_scope is not None:
                stack = AsyncExitStack()
                api_scope["fastapi_middleware_astack"] = stack
                try:
                    return await item["router"](api_scope, receive, send)
                except Exception as e:
                    logger.exception("插件 %s 调用失败：%s", name, e)
                    code = getattr(e, "status_code", 404)
                    detail = getattr(e, "detail", None) or "接口不存在"
                    return await JSONResponse({"detail": detail}, status_code=code)(
                        scope, receive, send)
                finally:
                    await stack.aclose()
        if item["static_app"]:
            static_scope = dict(sub_scope)
            static_scope["path"] = rest
            try:
                return await item["static_app"](static_scope, receive, send)
            except Exception:
                return await JSONResponse({"detail": "文件不存在"}, status_code=404)(
                    scope, receive, send)
        return await JSONResponse({"detail": "该插件未提供前端页面"}, status_code=404)(
            scope, receive, send)
