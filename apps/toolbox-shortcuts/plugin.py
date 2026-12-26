"""toolbox-shortcuts · 快捷方式工坊（WebLauncher 原生插件）

配合宿主新增的 .lnk / .url 支持与 anchor.parse_lnk / parse_url：
- 只读扫描扫描根内的 .lnk / .url，解析目标、参数、工作目录、图标，标出失效目标
- 检查已收录快捷方式条目的目标有效性，导出清单
- 预览 → 令牌 → 创建 .url / .lnk 快捷方式（仅写入扫描根内，不覆盖已有文件，全程审计）
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import sys
import time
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

PLUGIN = "toolbox-shortcuts"
MAX_SCAN_SECONDS = 5.0
MAX_SCAN_DIRS = 1500
MAX_LNK_PARSE = 30
MAX_LNK_SECONDS = 6.0
BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
URL_SAFE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")

META = {
    "title": "快捷方式工坊",
    "description": "解析 .lnk / .url 目标与失效检测、导出清单、按预览令牌安全创建快捷方式",
    "version": "1.0.0",
    "group": "toolbox",
    "icon": "🔖",
}


def _cfg() -> dict:
    try:
        return json.loads(wc.CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        raise HTTPException(500, "读取配置失败：%s" % e)


def _inside_roots(path: Path, roots: list[str]) -> bool:
    return scanner.is_inside_any(str(path), roots)


def _target_ok(target: str) -> bool:
    if not target:
        return False
    if URL_SAFE.match(target):
        return True
    return Path(target).exists()


def _describe(path: Path, known_paths: set[str], resolve_lnk: bool = True,
              lnk_info: dict | None = None, batch_mode: bool = False) -> dict:
    kind = wa.kind_of(path.name) or "url"
    key = os.path.normcase(str(path))
    info = {"path": str(path), "name": path.stem, "kind": kind,
            "target": "", "arguments": "", "working_dir": "", "icon": "",
            "target_exists": False, "in_library": key in known_paths,
            "size": 0, "skipped_parse": False}
    try:
        info["size"] = path.stat().st_size
    except OSError:
        pass
    did_parse = False
    if kind == "url":
        info["target"] = wa.parse_url(str(path))
    elif kind == "lnk" and resolve_lnk:
        parsed = (lnk_info or {}).get(key)
        if parsed is None and not batch_mode:
            parsed = wa.parse_lnk(str(path))
        if parsed:
            info.update({k: parsed.get(k, "") for k in ("target", "arguments", "working_dir", "icon")})
            did_parse = True
        else:
            info["skipped_parse"] = True
    info["target_exists"] = _target_ok(info["target"])
    info["anchor"] = wa.make_anchor(str(path), kind, resolve_shortcut=did_parse)
    return info


def _batch_parse_lnk(paths: list[Path]) -> dict:
    """一次 PowerShell 进程批量解析多个 .lnk，避免每个文件起一次进程导致超时。"""
    if not paths or os.name != "nt":
        return {}
    ps_quote = lambda s: str(s).replace("'", "''")
    arr = ",".join("'" + ps_quote(p) + "'" for p in paths[:MAX_LNK_PARSE])
    ps = (
        "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
        "$sh=New-Object -ComObject WScript.Shell;"
        "@(" + arr + ")|ForEach-Object{"
        "$s=$sh.CreateShortcut($_);"
        "[pscustomobject]@{p=$_;target=[string]$s.TargetPath;"
        "arguments=[string]$s.Arguments;working_dir=[string]$s.WorkingDirectory;"
        "icon=[string]$s.IconLocation}}|ConvertTo-Json -Compress"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="ignore", timeout=MAX_LNK_SECONDS,
                           creationflags=flags)
        if p.returncode != 0 or not p.stdout.strip():
            return {}
        data = json.loads(p.stdout.strip())
        rows = data if isinstance(data, list) else [data]
        return {os.path.normcase(str(r.get("p") or "")):
                {k: str(r.get(k) or "") for k in ("target", "arguments", "working_dir", "icon")}
                for r in rows if isinstance(r, dict) and r.get("p")}
    except Exception:
        return {}


def _collect(cfg: dict) -> tuple[list[str], list[dict]]:
    roots = wc.get_scan_roots(cfg)
    known = {os.path.normcase(a.get("exe", "")) for a in cfg.get("apps", []) if a.get("exe")}
    paths, seen = [], set()
    for p in _iter_shortcuts(roots, time.time() + MAX_SCAN_SECONDS):
        k = os.path.normcase(str(p))
        if k not in seen:
            seen.add(k)
            paths.append(p)
    extra = [Path(a["exe"]) for a in cfg.get("apps", [])
             if wa.kind_of(a.get("exe", "")) and os.path.normcase(a["exe"]) not in seen
             and os.path.isfile(a["exe"])]
    paths.extend(extra)
    # 优先解析已收录的 .lnk（用户最关心），再补足至 MAX_LNK_PARSE；批量失败不逐个回退
    all_lnks = [p for p in paths if p.suffix.lower() == ".lnk"]
    pinned_lnks = [p for p in all_lnks if os.path.normcase(str(p)) in known]
    rest_lnks = [p for p in all_lnks if os.path.normcase(str(p)) not in known]
    lnks = (pinned_lnks + rest_lnks)[:MAX_LNK_PARSE]
    lnk_info = _batch_parse_lnk(lnks)
    items = [_describe(p, known, resolve_lnk=p.suffix.lower() == ".lnk",
                       lnk_info=lnk_info if p.suffix.lower() == ".lnk" else None,
                       batch_mode=p.suffix.lower() == ".lnk")
             for p in paths]
    items.sort(key=lambda x: (x["skipped_parse"], not x["target_exists"], x["name"].lower()))
    return roots, items


def _iter_shortcuts(roots: list[str], deadline: float):
    seen_dirs = 0
    for root in roots:
        if not os.path.isdir(root) or time.time() > deadline:
            continue
        stack = [(root, 0)]
        while stack and seen_dirs < MAX_SCAN_DIRS and time.time() < deadline:
            cur, depth = stack.pop()
            seen_dirs += 1
            try:
                with os.scandir(cur) as it:
                    for e in it:
                        if time.time() > deadline or seen_dirs >= MAX_SCAN_DIRS:
                            break
                        try:
                            low = e.name.lower()
                            if e.is_dir(follow_symlinks=False):
                                if depth < 4 and low not in wa.SKIP_DIRS and not e.name.startswith("$"):
                                    stack.append((e.path, depth + 1))
                            elif e.is_file(follow_symlinks=False) and (low.endswith(".lnk") or low.endswith(".url")):
                                yield Path(e.path)
                        except OSError:
                            continue
            except OSError:
                continue


def _check_plan(body: dict, roots: list[str]) -> tuple[dict, str]:
    target = str(body.get("target") or "").strip().strip('"').strip("'")
    name = str(body.get("name") or "").strip()
    out_dir = str(body.get("out_dir") or "").strip().strip('"').strip("'")
    kind = str(body.get("kind") or "url").lower()
    arguments = str(body.get("arguments") or "").strip()[:400]
    if kind not in ("url", "lnk"):
        return {}, "类型只支持 url 或 lnk"
    if not name:
        return {}, "请填写快捷方式名称"
    name = BAD_NAME.sub("_", name).strip(" .")[:80]
    if not name:
        return {}, "名称不合法"
    if not out_dir:
        return {}, "请填写保存目录"
    od = Path(os.path.normpath(out_dir))
    if not od.is_absolute() or tb.is_dangerous(od) or not _inside_roots(od, roots):
        return {}, "安全拦截：保存目录必须在扫描根内且非系统目录"
    if not od.is_dir():
        return {}, "保存目录不存在：%s" % od
    if kind == "lnk":
        if not target or not Path(target).is_absolute() or not Path(target).exists():
            return {}, ".lnk 的目标必须是存在的本地绝对路径"
    else:
        if not target or not (URL_SAFE.match(target) or Path(target).exists()):
            return {}, ".url 的目标必须是 http(s):// 链接或存在的本地路径"
    dest = od / (name + "." + kind)
    if dest.exists():
        return {}, "目标文件已存在，拒绝覆盖：%s" % dest
    return {"target": target, "name": name, "out_dir": str(od), "kind": kind,
            "arguments": arguments, "dest": str(dest)}, ""


def create_router():
    from fastapi import APIRouter

    router = APIRouter()

    @router.get("/scan")
    def scan():
        roots, found = _collect(_cfg())
        return {"ok": True, "roots": roots, "count": len(found),
                "broken": sum(1 for x in found if not x["target_exists"]
                              and not x["skipped_parse"]),
                "linked": sum(1 for x in found if x["in_library"]),
                "unparsed": sum(1 for x in found if x["skipped_parse"]),
                "items": found[:300]}

    @router.get("/export")
    def export_list():
        _roots, found = _collect(_cfg())
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["name", "kind", "path", "target", "arguments", "working_dir", "target_exists", "in_library"])
        for x in found:
            w.writerow([x["name"], x["kind"], x["path"], x["target"], x["arguments"],
                        x["working_dir"], x["target_exists"], x["in_library"]])
        md = ["# 快捷方式清单", "", "共 %d 个，失效 %d 个，%s" % (
            len(found), sum(1 for x in found if not x["target_exists"]), tb.now_str()), "",
            "| 名称 | 类型 | 目标 | 状态 |", "|---|---|---|---|"]
        for x in found:
            md.append("| %s | %s | `%s` | %s |" % (
                x["name"], x["kind"], x["target"], "✅ 有效" if x["target_exists"] else "⚠️ 失效"))
        return {"ok": True, "count": len(found), "csv": buf.getvalue(),
                "markdown": "\n".join(md)}

    @router.post("/check")
    def check(body: dict, request: Request):
        tb.require_session(request)
        cfg = _cfg()
        paths = body.get("paths")
        if not isinstance(paths, list) or not paths:
            paths = [a.get("exe", "") for a in cfg.get("apps", []) if wa.kind_of(a.get("exe", ""))]
        known = {os.path.normcase(a.get("exe", "")) for a in cfg.get("apps", []) if a.get("exe")}
        items = []
        for p in paths[:300]:
            pp = Path(str(p))
            if not pp.is_file():
                items.append({"path": str(p), "target": "", "target_exists": False, "error": "文件不存在"})
                continue
            items.append(_describe(pp, known, resolve_lnk=pp.suffix.lower() == ".lnk"))
        tb.audit(PLUGIN, "check", count=len(items),
                 broken=sum(1 for x in items if not x["target_exists"]))
        return {"ok": True, "count": len(items),
                "broken": sum(1 for x in items if not x["target_exists"]), "items": items}

    @router.post("/plan")
    def plan(body: dict, request: Request):
        tb.require_session(request)
        roots = wc.get_scan_roots(_cfg())
        info, err = _check_plan(body, roots)
        if err:
            raise HTTPException(400, err)
        token = tb.make_token(PLUGIN, info)
        tb.Store("shortcut_plan").save({"token": token, "info": info})
        tb.audit(PLUGIN, "plan", kind=info["kind"], dest=info["dest"])
        return {"ok": True, "token": token, **info}

    @router.post("/create")
    def create(body: dict, request: Request):
        tb.require_session(request)
        store = tb.Store("shortcut_plan")
        saved = store.load()
        info = saved.get("info") or {}
        token = str(body.get("token") or "")
        if not saved or not tb.verify_token(PLUGIN, info, token):
            raise HTTPException(400, "计划已过期或令牌不匹配，请重新预览")
        dest = Path(info["dest"])
        if dest.exists():
            raise HTTPException(409, "目标文件已存在，拒绝覆盖：%s" % dest)
        if info["kind"] == "url":
            target = info["target"]
            if not URL_SAFE.match(target):
                target = Path(target).as_uri()
            text = "[InternetShortcut]\nURL=%s\nIconIndex=0\n" % target
            if info["arguments"]:
                text += "Arguments=%s\n" % info["arguments"].replace("\n", " ")
            dest.write_text(text, encoding="utf-8")
        else:
            if os.name != "nt":
                raise HTTPException(400, "当前系统不支持创建 .lnk")
            safe = lambda s: str(s).replace("'", "''")
            ps = (
                "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
                "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('" + safe(dest) + "');"
                "$s.TargetPath='" + safe(info["target"]) + "';"
                "$s.Arguments='" + safe(info["arguments"]) + "';"
                "$s.WorkingDirectory='" + safe(str(dest.parent)) + "';"
                "$s.Save()"
            )
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            try:
                p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                                   capture_output=True, text=True, timeout=8,
                                   creationflags=flags)
            except Exception as e:
                raise HTTPException(400, "创建 .lnk 失败：%s" % e)
            if p.returncode != 0 or not dest.is_file():
                raise HTTPException(400, "创建 .lnk 失败：%s" % (p.stderr or p.stdout or "未知错误")[:200])
        tb.audit(PLUGIN, "create_ok", kind=info["kind"], dest=info["dest"], target=info["target"])
        return {"ok": True, "path": str(dest), "message": "已创建 %s" % dest}

    return router
