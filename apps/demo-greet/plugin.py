META={"title":"问候","description":"热加载演示插件","version":"0.1.0"}
def create_router():
    from fastapi import APIRouter
    r=APIRouter()
    @r.get("/hi")
    def hi(): return {"hi":True}
    return r
