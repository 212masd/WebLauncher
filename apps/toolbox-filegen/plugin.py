# -*- coding: utf-8 -*-
"""toolbox-filegen · 批量文件生成器（WebLauncher 原生热加载插件）

复用 D:\\下载\\01\\filegen.py 的核心 generate()，不改动宿主任何原有文件：
- 按数字列表 / 区间（如 1-10）在指定绝对路径批量生成文件；
- 内置 bat / md / py / txt 等后缀，并支持自定义后缀与 {n} 内容模板；
- 默认绝对路径自动从 BDown 站点配置与 WebLauncher 扫描根目录派生；
- 用户记住的绝对路径持久化到 data/toolbox/toolbox-filegen.json。

API 挂载在 /apps/toolbox-filegen/api/：
    GET  /config    内置后缀、默认绝对路径、已记住的绝对路径
    POST /paths     记住/移除绝对路径 {"action":"add|remove","path":"..."}
    POST /preview   预览将生成的文件名（不落盘）
    POST /create    在指定绝对路径批量生成文件
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import threading
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
for _p in (str(_APPS), str(_APPS.parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _toolbox import core as tb  # noqa: E402
from fastapi import APIRouter, HTTPException, Request  # noqa: E402

PLUGIN = "toolbox-filegen"
STORE = tb.Store(PLUGIN, {"paths": []})
CORE_FILE = r"D:\下载\01\filegen.py"
BDOWN_SITE_CFG = (
    r"D:\b战\BBDown_1.6.3_1080p\core\01downloadWebTool\01DownloadServer"
    r"\0720python服务器\0823BDown模块化重构版\config\下载调度_站点配置.json"
)
WL_CONFIG = _APPS.parent / "config.json"
MAX_SAVED = 12
_BAD_CHARS = re.compile(r'[<>"|?*\x00-\x1f]')
_lock = threading.Lock()
_CORE_MOD = None

META = {
    "title": "批量文件生成器",
    "description": "按数字列表或 1-10 区间批量生成指定后缀文件，支持绝对路径选择与记忆",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "📄",
}


def _get_core():
    """按需加载 D:\\下载\\01\\filegen.py，单一实现来源。"""
    global _CORE_MOD
    if _CORE_MOD is None:
        if not os.path.isfile(CORE_FILE):
            raise RuntimeError("找不到核心工具文件：" + CORE_FILE)
        spec = importlib.util.spec_from_file_location("wl_filegen_core", CORE_FILE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CORE_MOD = mod
    return _CORE_MOD


def _abs_of(raw) -> str:
    """校验并规范化绝对路径；拦截系统关键目录与 WebLauncher 自身目录。"""
    s = str(raw or "").strip()
    if not s or not os.path.isabs(s) or _BAD_CHARS.search(s):
        return ""
    p = os.path.abspath(s.replace("/", "\\"))
    if tb.is_dangerous(Path(p)):
        return ""
    return p


def _default_paths() -> list[str]:
    """默认绝对路径：核心 output + BDown 站点下载目录 + WebLauncher 扫描根目录。"""
    out = []
    for p in [os.path.join(os.path.dirname(CORE_FILE), "output")]:
        v = _abs_of(p)
        if v and v not in out:
            out.append(v)
    try:
        cfg = json.loads(Path(BDOWN_SITE_CFG).read_text(encoding="utf-8-sig"))
        for site in (cfg.get("sites") or {}).values():
            v = _abs_of((site or {}).get("download_dir"))
            if v and v not in out:
                out.append(v)
    except Exception:
        pass
    try:
        wl = json.loads(WL_CONFIG.read_text(encoding="utf-8-sig"))
        for root in (wl.get("scan_roots") or []):
            v = _abs_of(root)
            if v and v not in out:
                out.append(v)
    except Exception:
        pass
    return out[:8]


def _load_saved() -> list[str]:
    data = STORE.load()
    items = data.get("paths", []) if isinstance(data, dict) else []
    return [x for x in (_abs_of(p) for p in items) if x][:MAX_SAVED]


def _save_saved(paths: list[str]) -> list[str]:
    paths = [_abs_of(p) for p in paths if _abs_of(p)][:MAX_SAVED]
    STORE.save({"paths": paths})
    return paths


def _remember(path: str) -> list[str]:
    with _lock:
        items = _load_saved()
        if path in items:
            items.remove(path)
        items.append(path)
        return _save_saved(items[-MAX_SAVED:])


def _forget(path: str) -> list[str]:
    with _lock:
        return _save_saved([x for x in _load_saved() if x != path])


async def _body(request: Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _payload(body: dict, target: str, dry_run: bool = False) -> dict:
    allowed = {"numbers", "numbers_text", "numbersText", "range", "range_spec",
               "rangeSpec", "ext", "extension", "content", "overwrite", "dry_run", "dryRun"}
    p = {k: v for k, v in body.items() if k in allowed}
    p["output_dir"] = target
    p["allow_absolute"] = True
    p["dry_run"] = dry_run
    if "numbersText" in p:
        p["numbers_text"] = p.pop("numbersText")
    if "range" in p:
        p["range_spec"] = p.pop("range")
    if "rangeSpec" in p:
        p["range_spec"] = p.pop("rangeSpec")
    if "extension" in p:
        p["ext"] = p.pop("extension")
    if "dryRun" in p:
        p["dry_run"] = bool(p.pop("dryRun")) or dry_run
    return p


router = APIRouter()


@router.get("/config")
def config():
    try:
        cfg = _get_core().load_config()
        return {
            "ok": True,
            "defaultExtensions": cfg.get("defaultExtensions", []),
            "defaultExt": cfg.get("defaultExt", "txt"),
            "maxFiles": cfg.get("maxFiles", 1000),
            "defaultPaths": _default_paths(),
            "savedPaths": _load_saved(),
            "coreFile": CORE_FILE,
        }
    except Exception as e:
        raise HTTPException(500, f"读取生成器配置失败：{e}")


@router.post("/paths")
async def paths(request: Request):
    tb.require_session(request)
    body = await _body(request)
    action = str(body.get("action", "")).strip().lower()
    target = _abs_of(body.get("path"))
    if not target:
        raise HTTPException(400, "请填写合法的绝对路径（且不能是系统关键目录）")
    if action == "add":
        items = _remember(target)
        tb.audit(PLUGIN, "remember", path=target)
        return {"ok": True, "message": "已记住路径", "paths": items}
    if action == "remove":
        items = _forget(target)
        tb.audit(PLUGIN, "forget", path=target)
        return {"ok": True, "message": "已移除路径", "paths": items}
    raise HTTPException(400, "action 只能是 add 或 remove")


@router.post("/preview")
async def preview(request: Request):
    tb.require_session(request)
    body = await _body(request)
    target = _abs_of(body.get("outputDir"))
    if not target:
        raise HTTPException(400, "请选择或输入合法的绝对路径作为生成目录")
    try:
        res = _get_core().generate(**_payload(body, target, dry_run=True))
        return {
            "ok": True, "message": res["message"], "ext": res["ext"],
            "outputDir": res["outputDir"], "count": len(res["planned"]),
            "planned": res["planned"],
        }
    except Exception as e:
        raise HTTPException(400, str(e))


@router.post("/create")
async def create(request: Request):
    tb.require_session(request)
    body = await _body(request)
    target = _abs_of(body.get("outputDir"))
    if not target:
        raise HTTPException(400, "请选择或输入合法的绝对路径作为生成目录")
    try:
        res = _get_core().generate(**_payload(body, target))
    except Exception as e:
        raise HTTPException(400, str(e))
    saved = _remember(target) if res.get("ok") and body.get("remember", True) is not False else _load_saved()
    tb.audit(PLUGIN, "create", ext=res["ext"], count=res["count"], output_dir=res["outputDir"])
    return {
        "ok": res["ok"], "message": res["message"], "ext": res["ext"],
        "outputDir": res["outputDir"], "count": res["count"],
        "planned": res["planned"], "created": res["created"],
        "skipped": res["skipped"], "failed": res["failed"],
        "savedPaths": saved,
    }


def create_router() -> APIRouter:
    return router
