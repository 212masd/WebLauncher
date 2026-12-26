"""toolbox-importer · 路径导入生成器（WebLauncher 原生插件）

把 tools/build_import.py 的能力网页化：粘贴绝对路径、相对路径、通配符、模糊名称或 @清单，
实时生成导入预览与 JSON，确认后调用宿主 POST /api/import-batch（不直接写 config.json）。
支持 .exe / .lnk / .url（与其他 Agent 新增的锚点体系一致）。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))
if str(_APPS.parent) not in sys.path:
    sys.path.insert(0, str(_APPS.parent))

from _toolbox import core as tb  # noqa: E402
from fastapi import HTTPException, Request  # noqa: E402  （模块级：供路由注解解析）
from weblauncher import anchor as wa  # noqa: E402
from weblauncher import config as wc  # noqa: E402
from weblauncher import scanner  # noqa: E402

PLUGIN = "toolbox-importer"
LIST_DIR = tb.DATA_DIR / "lists"
MAX_LINES = 200
MAX_CANDIDATES = 500

META = {
    "title": "路径导入生成器",
    "description": "粘贴绝对/相对/通配符/模糊路径，自动生成导入格式与 JSON 并一键批量导入（支持 EXE/LNK/URL）",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "📥",
}


def _bi():
    """按需加载 tools/build_import.py 的纯解析函数，避免重复实现。"""
    path = tb.BASE_DIR / "tools" / "build_import.py"
    spec = importlib.util.spec_from_file_location("wl_build_import", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _host_call(request: Request, path: str, body: dict, timeout: float = 60.0) -> tuple[int, dict]:
    import urllib.error
    import urllib.request

    port = request.url.port or 8765
    url = "http://127.0.0.1:%d%s" % (port, path)
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    cookie = request.cookies.get("wl_session")
    if cookie:
        headers["Cookie"] = "wl_session=" + cookie
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", errors="replace"))
        except Exception:
            return e.code, {"detail": str(e)}
    except Exception as e:
        return 0, {"detail": "调用宿主接口失败：%s" % e}


def _entry_for(path: Path, bi, budget: dict, allow_outside: bool) -> dict | None:
    """给单个已解析路径生成导入条目；同时兼容 .lnk / .url。"""
    kind = wa.kind_of(path.name)
    if kind:
        e = bi.build_entry(path, budget, allow_outside)
        e.update({"exe": str(path), "kind": kind,
                  "name": bi._name_for(path, str(path), kind),
                  "dir": str(path.parent), "custom": bool(allow_outside)})
        try:
            e["category"] = bi._category_for(path, str(path))
        except Exception:
            e["category"] = "其他"
        return e
    if path.is_dir():
        return bi.build_entry(path, budget, allow_outside)
    return None


def _expand_lines(raw: str, base: Path) -> list[str]:
    out = []
    for ln in (raw or "").replace("\r", "").split("\n"):
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("@"):
            name = s[1:].strip()
            if not name or "/" in name or "\\" in name or ".." in name:
                out.append(s)
                continue
            lst = LIST_DIR / (name if name.endswith(".txt") else name + ".txt")
            if lst.is_file():
                try:
                    out.extend(x.strip() for x in lst.read_text(encoding="utf-8-sig").splitlines()
                               if x.strip() and not x.strip().startswith("#"))
                except OSError:
                    out.append(s)
            else:
                out.append(s)
        else:
            out.append(s)
    return out[:MAX_LINES]


def create_router():
    from fastapi import APIRouter

    router = APIRouter()

    @router.get("/defaults")
    def defaults():
        cfg = wc.load_config()
        roots = wc.get_scan_roots(cfg)
        existing = {os.path.normpath(a.get("exe", "")).lower()
                    for a in cfg.get("apps", []) if a.get("exe")}
        return {
            "ok": True,
            "scan_roots": roots,
            "default_base": roots[0] if roots else str(Path.home()),
            "existing_count": len(existing),
            "launchable_exts": list(wa.LAUNCHABLE_EXTS),
            "example": "\n".join([
                "# 每行一条：绝对路径 / 相对路径 / 通配符 / 模糊名称",
                (roots[0] if roots else "D:\\Games") + "\\*\\*.exe",
                "7-Zip",
            ]),
        }

    @router.post("/preview")
    def preview(body: dict, request: Request):
        tb.require_session(request)
        bi = _bi()
        cfg = wc.load_config()
        roots = wc.get_scan_roots(cfg)
        base_raw = str(body.get("base") or "").strip()
        base = Path(base_raw) if base_raw else Path(roots[0] if roots else Path.cwd())
        if not base.is_absolute():
            return {"ok": False, "detail": "基准目录必须是绝对路径"}
        if not base.is_dir():
            return {"ok": False, "detail": "基准目录不存在：%s" % base}
        allow_outside = bool(body.get("allow_outside"))
        budget = {"max_depth": 3, "max_dirs": 400, "time": 4.0}
        existing = {os.path.normpath(a.get("exe", "")).lower()
                    for a in cfg.get("apps", []) if a.get("exe")}

        lines = _expand_lines(str(body.get("lines") or ""), base)
        if not lines:
            return {"ok": False, "detail": "请输入至少一条路径"}

        entries, skipped, seen = [], [], set()
        for raw in lines:
            try:
                resolved = bi._resolve_one(raw, base)
            except Exception as e:
                skipped.append({"input": raw, "reason": "解析失败：%s" % e})
                continue
            if not resolved:
                skipped.append({"input": raw, "reason": "未找到匹配的文件或目录"})
                continue
            for p in resolved[:20]:
                if len(entries) >= MAX_CANDIDATES:
                    skipped.append({"input": raw, "reason": "候选项已达上限 %d" % MAX_CANDIDATES})
                    break
                e = _entry_for(p, bi, budget, allow_outside)
                if not e:
                    skipped.append({"input": raw, "reason": "目录内未识别出可启动文件：%s" % p})
                    continue
                exe = e.get("exe") or ""
                key = (exe or str(p)).lower()
                if key in seen:
                    skipped.append({"input": raw, "reason": "重复项：%s" % (exe or p)})
                    continue
                seen.add(key)
                e["duplicate_in_library"] = bool(exe and exe.lower() in existing)
                e["inside_roots"] = bool(not exe or scanner.is_inside_any(exe, roots))
                entries.append(e)

        # 可直接喂给宿主 /api/import-batch 的行（每行一个可启动文件或目录）
        import_lines = []
        for e in entries:
            t = e.get("exe") or (e.get("dir") if e.get("kind") == "folder" else "")
            if t and not e["duplicate_in_library"]:
                import_lines.append(t)
        json_text = json.dumps(
            [{"name": e["name"], "exe": e["exe"], "kind": e["kind"],
              "category": e["category"], "custom": e["custom"]}
             for e in entries if e.get("exe")],
            ensure_ascii=False, indent=2)
        token = tb.make_token(PLUGIN, {"lines": import_lines})
        tb.audit(PLUGIN, "preview", inputs=len(lines), entries=len(entries),
                 importable=len(import_lines), skipped=len(skipped))
        return {"ok": True, "token": token, "base": str(base),
                "entries": entries, "import_lines": import_lines,
                "import_text": "\n".join(import_lines), "json_text": json_text,
                "stats": {"inputs": len(lines), "entries": len(entries),
                          "importable": len(import_lines),
                          "duplicates": sum(1 for e in entries if e["duplicate_in_library"]),
                          "skipped": len(skipped)},
                "skipped": skipped[:60]}

    @router.post("/apply")
    def apply(body: dict, request: Request):
        tb.require_session(request)
        lines = body.get("lines") or []
        token = str(body.get("token") or "")
        if not isinstance(lines, list) or not lines:
            raise HTTPException(400, "没有可导入的路径")
        if len(lines) > MAX_CANDIDATES:
            raise HTTPException(400, "单次最多导入 %d 条" % MAX_CANDIDATES)
        if not tb.verify_token(PLUGIN, {"lines": lines}, token):
            raise HTTPException(400, "预览已过期或内容被改动，请重新预览")
        st, res = _host_call(request, "/api/import-batch",
                             {"lines": "\n".join(str(x) for x in lines), "recursive": False})
        if st != 200 or not res.get("ok"):
            tb.audit(PLUGIN, "import_fail", detail=res.get("detail", ""))
            raise HTTPException(400 if st else 502, res.get("detail", "导入失败"))
        tb.audit(PLUGIN, "import_ok", added_count=res.get("added_count", 0),
                 duplicate_count=res.get("duplicate_count", 0))
        return {"ok": True, "added_count": res.get("added_count", 0),
                "duplicate_count": res.get("duplicate_count", 0),
                "added": res.get("added", []), "skipped": res.get("skipped", []),
                "total": res.get("total", 0)}

    return router
