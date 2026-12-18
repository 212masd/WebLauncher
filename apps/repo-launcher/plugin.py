"""插件 · Repo Launcher（Git 仓库初始化 / GitHub 推送）

托管原应用：apps/app/repo-launcher/app.py（Flask, 端口 8000）
- 落地页 /apps/repo-launcher/      → 启动/停止按钮 + 应用 iframe
- 控制接口 /apps/repo-launcher/ctrl/{status,start,stop}
- 应用本体 /apps/repo-launcher/app/... → 反向代理 127.0.0.1:8000
原代码零修改，通用适配层见同目录 spawn.py。
"""
import sys
from pathlib import Path

_SHARED = Path(__file__).resolve().parents[1] / "_shared"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))
import spawn  # noqa: E402  ← 共享适配层（apps/_shared/spawn.py，端口收编版）
from fastapi import Request  # noqa: E402

APP_FILE = r"D:\WebLauncher\apps\app\repo-launcher\app.py"
PORT = 8000
NAME = "repo-launcher"

META = {
    "title": "Repo Launcher · Git 推送",
    "description": "目录一键建仓推送 GitHub（原 repo-launcher，子进程仅 127.0.0.1 + 反向代理）",
    "version": "1.1.0",
    "group": "legacy",
    "mount_all": True,
}

manager = spawn.AppManager(APP_FILE, PORT)


def create_router():
    from fastapi import APIRouter, Request
    from fastapi.responses import JSONResponse, Response
    from starlette.concurrency import run_in_threadpool

    r = APIRouter()
    base = f"http://127.0.0.1:{PORT}"
    location_prefix = f"/apps/{NAME}/app"

    @r.get("/ctrl/status")
    async def ctrl_status():
        return manager.status()

    @r.post("/ctrl/start")
    async def ctrl_start():
        res = await run_in_threadpool(manager.start)
        return JSONResponse(res, status_code=200 if res.get("ok") else 500)

    @r.post("/ctrl/stop")
    async def ctrl_stop():
        return await run_in_threadpool(manager.stop)

    @r.api_route("/app/{path:path}", methods=["GET", "POST", "PUT", "DELETE",
                                             "PATCH", "HEAD", "OPTIONS"])
    @r.api_route("/app", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
    async def proxy(path: str = "", request: Request = None):
        st = manager.status()
        if not st["running"]:
            from fastapi.responses import RedirectResponse
            return RedirectResponse(f"/apps/{NAME}/?autostart=1", status_code=307)
        body = await request.body()
        status, headers, content = await run_in_threadpool(
            spawn.forward, base, request.method,
            "/" + path if path else "/", str(request.url.query),
            body, request.headers, location_prefix)
        return Response(content, status_code=status, headers=dict(headers))

    return r
