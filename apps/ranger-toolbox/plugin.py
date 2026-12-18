# -*- coding: utf-8 -*-
"""ranger-toolbox · 小浣熊工作工具库只读桥接插件

把既有客户端工具库 ``D:\\WebLauncher\\小浣熊工作\\`` 作为**只读工具库**接进
WebLauncher WebUI：

- 后端只做 ``sys.path`` 插入 + ``import wl_client``，**不复制、不改写、不 fallback
  到任何副本**；wl_client / wl_cli / wl_batch_launch / monitor 等原文件保持原样。
- 工具库 import 失败或依赖缺失时**优雅降级**：插件仍能加载、落地页正常打开，
  所有接口返回结构化 ``{"ok": false, "degraded": true, "reason": ...}``，
  不抛 500、不吐栈。
- 写/有副作用接口只有 ``POST /launch`` 的真启动分支；必须 ``tb.require_session``
  登录态，且需要请求体 ``confirm`` 精确等于字符串 ``确认启动`` 才会真启动；
  所有动作经 ``tb.audit`` 落审计。

约束：
- 仅标准库；Python 3.9 兼容（``from __future__ import annotations``，无 3.10+ 语法）。
- 不调用 wl_client 的写/删类危险方法（rescan / set_scan_roots / add_scan_root /
  update_apps / change_password / open_folder 均不调用）。
- 不起常驻监听端口、不起常驻子进程。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# ------------------------------------------------------------------ 内核挂载
_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb  # noqa: E402
from fastapi import Request  # noqa: E402  （模块级：供路由注解解析，勿删）

NAME = "ranger-toolbox"
LIB_DIR = Path(r"D:\WebLauncher\小浣熊工作")
PING_TIMEOUT = 2.5          # 探活单次超时（秒），短超时，不卡死宿主
PREVIEW_LIMIT = 12

META = {
    "title": "小浣熊工具箱 · 客户端桥接",
    "description": "只读接入 小浣熊工作/wl_client：服务探活、条目预览、dry-run 批量启动与监控快照",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🦝",
}

# ------------------------------------------------------------------ 只读加载 wl_client
# 加载结果保存在模块级：失败时 _wl_error 记录真实异常摘要，路由全部走降级分支。
_wl = None
_wl_error = None

try:
    if str(LIB_DIR) not in sys.path:
        sys.path.insert(0, str(LIB_DIR))
    import wl_client as _wl  # type: ignore  # 只读引用，不复制副本
except Exception as _exc:  # noqa: BLE001 - 必须兜住一切 import 失败
    _wl = None
    _wl_error = "%s: %s" % (type(_exc).__name__, _exc)


def _err_text(exc: Exception) -> str:
    return "%s: %s" % (type(exc).__name__, exc)


def _capabilities() -> list:
    """探测 wl_client 暴露的公开能力（方法名清单）。"""
    if _wl is None:
        return []
    cls = getattr(_wl, "WebLauncherClient", None)
    if cls is None:
        return []
    return sorted(m for m in dir(cls) if not m.startswith("_"))


# ------------------------------------------------------------------ 配置解析（只读）
def _load_host_config() -> dict:
    """只读读取宿主配置；读不到就返回空 dict，绝不写 config.json。"""
    try:
        from weblauncher.config import load_config
        cfg = load_config()
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def _base_url() -> str:
    """目标服务地址：优先环境变量 WL_URL，否则回环 + 配置端口。"""
    env = (os.environ.get("WL_URL") or "").strip()
    if env:
        return env
    port = _load_host_config().get("port", 8765)
    return "http://127.0.0.1:%s" % port


def _creds() -> tuple:
    """凭据只从环境变量读取（与 CLI 工具一致），不落盘。

    返回 (username, password)；未配置时为 (None, None)。
    """
    user = os.environ.get("WL_USER") or None
    pw = os.environ.get("WL_PASS")
    if pw is None:
        pw = None
    return user, pw


def _build_client(timeout: float = PING_TIMEOUT):
    """构造 wl_client 实例；降级状态下返回 None。"""
    if _wl is None:
        return None
    cls = getattr(_wl, "WebLauncherClient", None)
    if cls is None:
        return None
    user, pw = _creds()
    auto_relogin = bool(user and pw is not None)
    return cls(_base_url(), user, pw, timeout=float(timeout),
               auto_relogin=auto_relogin)


def _degraded(reason: str, **extra):
    """统一降级响应体：ok=false, degraded=true, reason=真实异常摘要。"""
    body = {"ok": False, "degraded": True, "reason": reason}
    body.update(extra)
    return body


# ------------------------------------------------------------------ 计划匹配
def _match_plan(c, mode: str, value: str) -> tuple:
    """按名称 / 分类构造启动计划。

    返回 (plan, error)；error 非空表示无法解析（找不到 / 歧义），plan 为候选清单。
    plan 条目：{id, name, category, kind, enabled, source}。
    """
    all_apps = c.apps().get("apps") or []
    plan: list = []

    if mode == "name":
        # 走 wl_client.resolve_app：id 精确 > 名称精确 > 子串；歧义/找不到抛异常
        app = c.resolve_app(value, apps=all_apps)
        plan.append({
            "id": app.get("id"),
            "name": app.get("name"),
            "category": app.get("category"),
            "kind": app.get("kind"),
            "enabled": app.get("enabled", True),
            "source": "名称",
        })
        return plan, ""

    if mode == "category":
        for a in all_apps:
            if a.get("enabled", True) is False:
                continue
            if a.get("category") == value:
                plan.append({
                    "id": a.get("id"),
                    "name": a.get("name"),
                    "category": a.get("category"),
                    "kind": a.get("kind"),
                    "enabled": a.get("enabled", True),
                    "source": "分类",
                })
        if not plan:
            return plan, "分类「%s」下没有启用的应用" % value
        return plan, ""

    return plan, "mode 必须是 name 或 category"


# ------------------------------------------------------------------ 路由
def create_router():
    from fastapi import APIRouter, Body, HTTPException

    r = APIRouter()

    @r.get("/status")
    def get_status():
        """wl_client 可用性、模块路径、版本/能力探测。"""
        if _wl_error:
            return _degraded(
                _wl_error,
                available=False,
                module_path=None,
                lib_dir=str(LIB_DIR),
                base_url=_base_url(),
                credentials_configured=bool(_creds()[0]),
            )
        return {
            "ok": True,
            "degraded": False,
            "available": True,
            "module_path": getattr(_wl, "__file__", None),
            "version": getattr(_wl, "__version__", "unknown"),
            "capabilities": _capabilities(),
            "lib_dir": str(LIB_DIR),
            "base_url": _base_url(),
            "credentials_configured": bool(_creds()[0]),
        }

    @r.get("/ping")
    def get_ping():
        """探活 + 往返延迟（毫秒）；不可达给出原因；短超时不卡死宿主。"""
        if _wl_error:
            return _degraded(_wl_error, reachable=False, latency_ms=None,
                             base_url=_base_url())
        c = _build_client()
        if c is None:
            return _degraded("wl_client 客户端类不可用", reachable=False,
                             latency_ms=None)
        ok, ms, info, err = c.probe()
        return {
            "ok": bool(ok),
            "degraded": False,
            "reachable": bool(ok),
            "latency_ms": round(ms, 1),
            "info": info if ok else None,
            "error": err,
            "base_url": _base_url(),
        }

    @r.get("/apps-count")
    def get_apps_count(limit: int = PREVIEW_LIMIT):
        """软件条目数 + 前若干条名称/分类预览；字段缺失时明确标注。"""
        if _wl_error:
            return _degraded(_wl_error, count=None, preview=[], categories=[])
        c = _build_client()
        if c is None:
            return _degraded("wl_client 客户端类不可用", count=None, preview=[],
                             categories=[])
        try:
            data = c.apps()
        except Exception as e:  # noqa: BLE001
            return _degraded(_err_text(e), reachable=False, count=None,
                             preview=[], categories=[])

        apps = data.get("apps") or []
        try:
            lim = max(1, min(int(limit), 200))
        except Exception:
            lim = PREVIEW_LIMIT
        preview = [{
            "id": a.get("id"),
            "name": a.get("name"),
            "category": a.get("category"),
            "kind": a.get("kind"),
            "enabled": a.get("enabled", True),
        } for a in apps[:lim]]

        categories = data.get("categories")
        if not categories:
            categories = sorted({str(a.get("category") or "其他") for a in apps})
        categories = [cat for cat in categories if cat and cat != "全部"]
        fields = sorted(apps[0].keys()) if apps else []
        return {
            "ok": True,
            "degraded": False,
            "count": len(apps),
            "categories": categories,
            "preview": preview,
            "fields_available": fields,
            "scan_roots": data.get("scan_roots"),
        }

    @r.post("/launch")
    def post_launch(request: Request, body: dict = Body(...)):
        """按名称 / 分类批量启动。

        请求体：``{"mode": "name"|"category", "value": "...",
                   "dry_run": true, "confirm": ""}``

        - ``dry_run`` 缺省 / 为 true：只返回将命中的条目清单，零副作用。
        - ``dry_run=false`` 且 ``confirm`` 精确等于 ``确认启动`` 才真启动；
          否则硬闸拒绝，零副作用，并写审计。
        - 本接口为写接口：未登录抛 401。

        注意：必须是同步 ``def``（FastAPI 放进线程池执行）。若写成 ``async``，
        内部同步 urllib 会阻塞事件循环；而 wl_client 请求的是同一个 uvicorn
        进程（127.0.0.1:8765），事件循环被卡住后宿主自己的接口排不上，
        形成自环超时。
        """
        tb.require_session(request)

        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

        mode = str(body.get("mode") or "").strip()
        value = str(body.get("value") or "").strip()
        dry_run = bool(body.get("dry_run", True))
        confirm = str(body.get("confirm") or "")

        if mode not in ("name", "category"):
            raise HTTPException(status_code=400, detail="mode 必须是 name 或 category")
        if not value:
            raise HTTPException(status_code=400, detail="value 不能为空")

        if _wl_error:
            return _degraded(_wl_error, mode=mode, value=value, plan=[])

        c = _build_client()
        if c is None:
            return _degraded("wl_client 客户端类不可用", mode=mode, value=value,
                             plan=[])

        # ---- 解析计划（只读，不产生副作用）----
        try:
            plan, err = _match_plan(c, mode, value)
        except Exception as e:  # noqa: BLE001 - 解析失败结构化返回，不 500
            tb.audit(NAME, "launch_resolve_error", mode=mode, value=value,
                      error=_err_text(e))
            return {"ok": False, "degraded": False, "mode": mode, "value": value,
                    "plan": [], "error": _err_text(e)}

        if err:
            tb.audit(NAME, "launch_resolve_error", mode=mode, value=value,
                     error=err)
            return {"ok": False, "degraded": False, "mode": mode, "value": value,
                    "plan": plan, "error": err}

        # ---- dry-run：只回计划，零副作用 ----
        if dry_run:
            tb.audit(NAME, "launch_dry_run", mode=mode, value=value,
                     plan_count=len(plan),
                     items=[{"id": p["id"], "name": p["name"]} for p in plan])
            return {
                "ok": True,
                "degraded": False,
                "dry_run": True,
                "mode": mode,
                "value": value,
                "plan": plan,
                "plan_count": len(plan),
                "message": "dry-run 预览：未启动任何程序；确认无误后再走二次确认真启动",
            }

        # ---- 真启动二次确认硬闸 ----
        if confirm != "确认启动":
            tb.audit(NAME, "launch_rejected", mode=mode, value=value,
                     plan_count=len(plan), reason="确认文本不匹配")
            return {
                "ok": False,
                "degraded": False,
                "rejected": True,
                "mode": mode,
                "value": value,
                "plan": plan,
                "plan_count": len(plan),
                "error": "二次确认未通过：confirm 必须精确输入「确认启动」，已拒绝启动，零副作用",
            }

        # ---- 真启动：逐条调用 wl_client.launch（仅此写方法）----
        results: list = []
        ok_count = 0
        fail_count = 0
        for item in plan:
            try:
                resp = c.launch(item["id"])
                ok_count += 1
                results.append({
                    "id": item["id"], "name": item["name"], "ok": True,
                    "message": resp.get("message", "") if isinstance(resp, dict) else "",
                })
            except Exception as e:  # noqa: BLE001 - 单条失败不中断其余
                fail_count += 1
                results.append({
                    "id": item["id"], "name": item["name"], "ok": False,
                    "error": _err_text(e),
                })

        tb.audit(NAME, "launch_executed", mode=mode, value=value,
                 total=len(plan), ok=ok_count, fail=fail_count,
                 results=[{"id": x["id"], "name": x["name"], "ok": x["ok"]}
                          for x in results])

        return {
            "ok": fail_count == 0,
            "degraded": False,
            "dry_run": False,
            "mode": mode,
            "value": value,
            "plan_count": len(plan),
            "ok_count": ok_count,
            "fail_count": fail_count,
            "results": results,
        }

    @r.get("/monitor")
    def get_monitor():
        """服务监控快照：探活/延迟/条目数/会话信息 + 本机监听端口（wl_client 能提供的部分）。"""
        if _wl_error:
            return _degraded(_wl_error, service={
                "reachable": False, "latency_ms": None, "error": _wl_error,
            }, local_listeners=[])

        c = _build_client()
        if c is None:
            return _degraded("wl_client 客户端类不可用", service={
                "reachable": False, "latency_ms": None,
            }, local_listeners=[])

        ok, ms, info, err = c.probe()
        service = {
            "reachable": bool(ok),
            "latency_ms": round(ms, 1),
            "info": info if ok else None,
            "error": err,
            "app_count": None,
            "apps_error": None,
        }
        if ok:
            try:
                service["app_count"] = len(c.apps().get("apps") or [])
            except Exception as e:  # noqa: BLE001
                service["apps_error"] = _err_text(e)

        listeners = tb.tcp_listeners()
        main_port = _load_host_config().get("port", 8765)
        for row in listeners:
            row["role"] = ("WebLauncher 主端口"
                           if str(row.get("port")) == str(main_port) else "")

        return {
            "ok": bool(ok),
            "degraded": False,
            "checked_at": tb.now_str(),
            "base_url": _base_url(),
            "service": service,
            "local_listeners": listeners,
        }

    return r


# ------------------------------------------------------------------ 本地自检（python plugin.py 直接跑）
if __name__ == "__main__":
    print("lib_dir      :", LIB_DIR)
    print("lib_exists   :", LIB_DIR.is_dir())
    print("wl_client    :", "loaded" if _wl is not None else "degraded")
    print("degraded_reason:", _wl_error)
    print("base_url     :", _base_url())
    print("credentials  :", "configured" if _creds()[0] else "未配置（只读接口仍可用）")
