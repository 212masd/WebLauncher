"""WebLauncher 插件 · app-manager（应用管家）

证明宿主已经解耦：本插件不改动宿主任何一行代码，仅靠 META + create_router()
就新增 20 条路由，把「应用增删改查」从 config.json 迁到 SQLite，并增加：
分页/筛选/排序、软删除回收站、收藏、评分、标签、使用统计、批量导入导出、审计。

前端为 Vue 3（本地 vendor，无构建步骤、离线可用）。
路由不带 /api 前缀：网关把 /apps/<name>/api/x 映射到 router 的 /x。
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

# 模块级导入：from __future__ import annotations 下 FastAPI 需从模块全局解析 Request 注解
from fastapi import Request  # noqa: E402

# ------------------------------------------------------------------ 加载同目录 db.py
_HERE = Path(__file__).resolve().parent
_DB_NAME = "wl_appmanager_db"
if _DB_NAME not in sys.modules:
    _spec = importlib.util.spec_from_file_location(_DB_NAME, _HERE / "db.py")
    appdb = importlib.util.module_from_spec(_spec)
    sys.modules[_DB_NAME] = appdb
    _spec.loader.exec_module(appdb)
else:
    appdb = sys.modules[_DB_NAME]

# 用宿主的安全底座做登录校验，自己不重复造轮子
_APPS = _HERE.parent
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))
try:
    from _toolbox import core as tb
except Exception:  # 独立自检时的降级
    tb = None

META = {
    "title": "应用管家",
    "description": "SQLite 驱动的应用增删改查：分页/筛选/排序、回收站、标签评分、使用统计、批量导入导出、全量审计（Vue 3）",
    "version": "2.0.0",
    "group": "toolbox",
    "icon": "🗂️",
}

PLUGIN_NAME = "app-manager"


def _require(request):
    if tb is not None:
        tb.require_session(request)
    return True


def _audit(action: str, app_id: str = "", **kw) -> None:
    appdb.audit(action, app_id, **kw)


def _safe_launch(app: dict, request) -> tuple:
    """革新原 _launch_app：保留宿主路径闸，同时返回可用于统计的结构。"""
    try:
        from weblauncher import config as wcfg, scanner
        cfg = wcfg.load_config()
        roots = wcfg.get_scan_roots(cfg)
    except Exception as e:
        return False, "无法读取宿主配置：%s" % e
    exe = app.get("exe") or ""
    if app.get("kind") == "folder" or not exe:
        d = app.get("dir") or ""
        if not d or not os.path.isdir(d):
            return False, "文件夹不存在"
        if not scanner.is_inside_any(d, roots) and not app.get("custom"):
            return False, "安全拦截：目录不在允许的扫描范围内"
        try:
            os.startfile(d) if os.name == "nt" else subprocess.Popen(["xdg-open", d])
            return True, "已打开文件夹"
        except Exception as e:
            return False, "打开失败：%s" % e
    if not os.path.isfile(exe):
        return False, "主程序文件不存在（可能已被移动或删除）"
    if not scanner.is_inside_any(exe, roots) and not app.get("custom"):
        return False, "安全拦截：程序路径不在允许的扫描目录内"
    try:
        flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0
        subprocess.Popen([exe], cwd=os.path.dirname(exe), creationflags=flags,
                         close_fds=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, "已启动「%s」" % app.get("name")
    except Exception as e:
        return False, "启动失败：%s" % e


# ------------------------------------------------------------------ 路由
def create_router():
    from fastapi import APIRouter, HTTPException
    from fastapi.responses import Response

    r = APIRouter()

    async def _body(request: Request) -> dict:
        try:
            return await request.json()
        except Exception:
            return {}

    # 1. 环境
    @r.get("/env")
    def env():
        return {"plugin": PLUGIN_NAME, "version": META["version"],
                "db": str(appdb.DB_PATH), "format": "SQLite 3 (WAL)",
                "migrated_at": appdb.meta_get("last_migration", "未迁移"),
                "vue": "3.5.13 (本地 vendor，离线可用)",
                "legacy_config": "config.json 仅作服务设置与兼容，CRUD 不再写它"}

    # 2. 列表：分页 + 多条件筛选 + 排序（革新原 GET /api/apps）
    @r.get("/apps")
    def apps_list(q: str = "", category: str = "", kind: str = "", tag: str = "",
                  enabled: str = "", pinned: str = "", sort: str = "updated_at",
                  order: str = "desc", page: int = 1, page_size: int = 24):
        return appdb.list_apps(q, category, kind, tag, enabled, pinned, sort, order,
                               page, page_size)

    # 3. 单个查询
    @r.get("/apps/{app_id}")
    def app_get(app_id: str):
        item = appdb.get_app(app_id, include_deleted=True)
        if not item:
            raise HTTPException(404, "未找到该应用")
        return item

    # 4. 新建（革新：自动生成 id、标签规范化、评分范围、审计）
    @r.post("/apps")
    async def app_create(request: Request):
        _require(request)
        try:
            return appdb.create_app(await _body(request))
        except ValueError as e:
            raise HTTPException(400, str(e))

    # 5. 更新（革新：局部字段事务更新 + updated_at）
    @r.patch("/apps/{app_id}")
    async def app_patch(app_id: str, request: Request):
        _require(request)
        item = appdb.update_app(app_id, await _body(request))
        if not item:
            raise HTTPException(404, "未找到该应用")
        return item

    # 6. 软删除（革新：不物理删除，可恢复）
    @r.delete("/apps/{app_id}")
    def app_delete(app_id: str, request: Request):
        _require(request)
        if not appdb.soft_delete(app_id):
            raise HTTPException(404, "应用不存在或已在回收站")
        return {"ok": True, "message": "已移入回收站"}

    # 7. 恢复
    @r.post("/apps/{app_id}/restore")
    def app_restore(app_id: str, request: Request):
        _require(request)
        if not appdb.restore_app(app_id):
            raise HTTPException(404, "回收站里没有该应用")
        return {"ok": True, "message": "已恢复"}

    # 8. 彻底删除
    @r.delete("/apps/{app_id}/purge")
    def app_purge(app_id: str, request: Request):
        _require(request)
        if not appdb.purge_app(app_id):
            raise HTTPException(404, "未找到该应用")
        return {"ok": True, "message": "已彻底删除"}

    # 9. 收藏 / 启用开关
    @r.post("/apps/{app_id}/toggle")
    async def app_toggle(app_id: str, request: Request):
        _require(request)
        b = await _body(request)
        field = str(b.get("field", "enabled"))
        if field not in ("enabled", "pinned"):
            raise HTTPException(400, "field 仅支持 enabled / pinned")
        item = appdb.toggle_field(app_id, field)
        if not item:
            raise HTTPException(404, "未找到该应用")
        return item

    # 10. 启动 + 使用统计（革新：原启动不记录任何使用情况）
    @r.post("/apps/{app_id}/launch")
    def app_launch(app_id: str, request: Request):
        _require(request)
        app = appdb.get_app(app_id, include_deleted=False)
        if not app:
            raise HTTPException(404, "未找到该应用")
        ok, msg = _safe_launch(app, request)
        if not ok:
            raise HTTPException(400, msg)
        updated = appdb.record_launch(app_id)
        return {"ok": True, "message": msg, "play_count": updated["play_count"]}

    # 11. 评分
    @r.post("/apps/{app_id}/rate")
    async def app_rate(app_id: str, request: Request):
        _require(request)
        b = await _body(request)
        try:
            rating = int(b.get("rating", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "rating 必须是 0-5 的整数")
        item = appdb.update_app(app_id, {"rating": rating})
        if not item:
            raise HTTPException(404, "未找到该应用")
        return item

    # 12. 统计面板
    @r.get("/stats")
    def stats():
        return appdb.stats()

    # 13. 分类列表（带计数）
    @r.get("/categories")
    def categories():
        return {"categories": appdb.stats()["categories"]}

    # 14. 回收站
    @r.get("/trash")
    def trash():
        return {"items": [a for a in appdb.export_apps(include_deleted=True)
                          if a["deleted"]]}

    # 15. 从 config.json 迁移（幂等）
    @r.post("/migrate")
    def migrate(request: Request):
        _require(request)
        return appdb.migrate_from_config()

    # 16. 导出 JSON / CSV
    @r.get("/export")
    def export(fmt: str = "json", include_deleted: bool = False):
        items = appdb.export_apps(include_deleted)
        if fmt == "csv":
            cols = ("id", "name", "category", "kind", "tags", "rating",
                    "play_count", "exe", "dir", "notes")
            def esc(v):
                s = ",".join(v) if isinstance(v, list) else str(v or "")
                return '"' + s.replace('"', '""') + '"'
            text = ",".join(cols) + "\n" + "\n".join(
                ",".join(esc(a.get(c)) for c in cols) for a in items)
            return Response(content=text.encode("utf-8-sig"),
                            media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": "attachment; filename=apps.csv"})
        return {"apps": items, "total": len(items)}

    # 17. 批量导入
    @r.post("/import")
    async def import_apps(request: Request):
        _require(request)
        b = await _body(request)
        items = b.get("apps")
        if not isinstance(items, list):
            raise HTTPException(400, "apps 必须是数组")
        if len(items) > 1000:
            raise HTTPException(400, "单次最多导入 1000 条")
        return appdb.import_apps(items)

    # 18. 审计
    @r.get("/audit")
    def audit(request: Request, limit: int = 50, action: str = ""):
        _require(request)
        return {"records": appdb.audit_list(min(limit, 300), action)}

    # 19. 名称建议（搜索联想，革新：原搜索只在前端做）
    @r.get("/suggest")
    def suggest(q: str = "", limit: int = 10):
        items = appdb.list_apps(q=q, page_size=min(limit, 30))["items"]
        return {"items": [{"id": a["id"], "name": a["name"],
                           "category": a["category"]} for a in items]}

    return r


if __name__ == "__main__":
    print("META:", META)
    print("routes: env, apps(list/get/create/patch/delete/restore/purge/toggle/launch/rate), "
          "stats, categories, trash, migrate, export, import, audit, suggest  (共 20 条)")
    print("stats:", appdb.stats())
