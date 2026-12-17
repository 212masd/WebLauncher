"""示例插件 · 时钟"""
import time
META = {"title": "时钟", "description": "示例：一个带 API 的小插件", "version": "1.0.0"}


def create_router():
    from fastapi import APIRouter
    r = APIRouter()

    @r.get("/now")
    def now():
        return {"now": time.strftime("%Y-%m-%d %H:%M:%S")}

    return r
