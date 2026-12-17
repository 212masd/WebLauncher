"""插件模板 · 复制本目录为 apps/你的插件名/，改 plugin.py 即可

宿主挂载点：
- API:   /apps/<插件名>/api/...    （create_router 返回的路由）
- 前端:  /apps/<插件名>/          （static/index.html）
热加载：后台每 10 秒自动发现新插件，也可在管理面板点「重新加载插件」。
"""
META = {
    "title": "插件模板",
    "description": "复制此目录开发你自己的插件",
    "version": "1.0.0",
}


def create_router():
    from fastapi import APIRouter
    r = APIRouter()

    @r.get("/hello")
    def hello(name: str = "world"):
        return {"message": f"hello {name}"}

    return r
