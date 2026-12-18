from __future__ import annotations

"""WebLauncher · FastAPI 应用工厂"""
import logging
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from . import auth, plugins
from .api import router as api_router
from .config import BASE_DIR, load_config

logger = logging.getLogger("weblauncher")

FRONTEND_DIR = BASE_DIR / "frontend"

_watcher_stop = threading.Event()


def create_app() -> FastAPI:
    app = FastAPI(title="WebLauncher · 软件召唤阵", docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def lan_only_middleware(request: Request, call_next):
        cfg = load_config()
        if cfg.get("lan_only", True):
            ip = request.client.host if request.client else ""
            path = request.url.path
            public = {"/api/login", "/api/me", "/login", "/static", "/favicon.ico"}
            if path not in public and not path.startswith("/static") and not auth.is_private_ip(ip):
                return FileResponse(FRONTEND_DIR / "403.html", status_code=403)
        return await call_next(request)

    app.include_router(api_router)
    app.mount("/apps", plugins.PluginGateway())

    # 前端静态资源
    from fastapi.staticfiles import StaticFiles
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")

    @app.get("/", include_in_schema=False)
    async def index(request: Request):
        if not auth.get_session(request.cookies.get("wl_session")):
            return RedirectResponse("/login")
        return FileResponse(FRONTEND_DIR / "index.html")

    @app.get("/login", include_in_schema=False)
    async def login_page(request: Request):
        if auth.get_session(request.cookies.get("wl_session")):
            return RedirectResponse("/")
        return FileResponse(FRONTEND_DIR / "login.html")

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        # /api、/apps 走 JSON 404（不能在 handler 里再 raise，否则会被包成 500）
        if request.url.path.startswith(("/api", "/apps")):
            return JSONResponse({"detail": "Not Found", "path": request.url.path},
                                status_code=404)
        return FileResponse(FRONTEND_DIR / "404.html", status_code=404)

    return app


def start_plugin_watcher():
    plugins.refresh_plugins()
    plugins.start_watcher(_watcher_stop)
