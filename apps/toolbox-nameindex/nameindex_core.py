# -*- coding: utf-8 -*-
"""文件名快速索引与重绑核心（纯标准库，不常驻、不扫全盘）。

思路：config.json 已经记录了每个软件绑定过的 EXE / LNK / 目录名，
把这些名字提出来做「目标名字集合」，只在用户指定的单个目录里走一遍
os.scandir，命中集合就收进索引；随后按精确文件名 + 稳定锚点排序，
预览确认后即可一键重绑。无需后台扫描，不增加页面加载开销。
"""
from __future__ import annotations

import os
import sys
import time
from collections import defaultdict
from pathlib import Path

_BASE_DIR = Path(__file__).resolve().parents[2]
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))

from weblauncher import anchor as wa  # noqa: E402
from weblauncher import config as wc  # noqa: E402
from weblauncher import scanner as ws  # noqa: E402

LAUNCHABLE_EXTS = {".exe", ".lnk", ".url"}
SKIP_DIRS = wa.SKIP_DIRS | {"$windows.~tmp", "wudownloadcache"}
DEFAULT_LIMITS = {"max_depth": 12, "max_dirs": 20000, "seconds": 20.0}
# 通用文件名：仅凭同名不足以判定同一软件，需额外锚点证据才给 high
GENERIC_NAMES = {
    "i18n", "sdk", "新建文件夹", "新建文件夹 (2)", "ffmpeg", "ffprobe", "createdump",
    "unins000", "unitycrashhandler64", "vc_redist.x86", "vc_redist.x64", "setup",
    "bin", "lib", "libs", "data", "tools", "common", "src", "dist", "app", "apps",
    "resources", "assets", "config", "configs", "locale", "locales", "lang", "plugins",
    "fonts", "temp", "tmp", "cache", "logs", "backup", "backups", "doc", "docs",
    "test", "tests", "core", "shared", "include", "public", "server", "client",
}


def is_dead(app: dict) -> bool:
    """与宿主一致：标记 stale 或目标在磁盘上不存在（含空目标）。"""
    if app.get("enabled") is False:
        return False
    if app.get("stale"):
        return True
    target = app.get("exe") or (app.get("dir") if app.get("kind") == "folder" else "")
    return not (target and os.path.exists(target))


def target_key(app: dict) -> tuple[str, str]:
    """返回 (目标文件名小写, 期望类型)；folder 条目用目录名。"""
    exe = app.get("exe") or ""
    if app.get("kind") == "folder" or (not exe and app.get("dir")):
        return os.path.basename(app.get("dir", "").rstrip("\\/")).lower(), "folder"
    if exe:
        return os.path.basename(exe).lower(), wa.kind_of(exe) or "exe"
    return "", ""


def collect_target_names(cfg: dict, only_dead: bool = True) -> dict[str, list[str]]:
    """从配置提取已知文件名 -> [app_id]，作为索引的白名单。"""
    out = defaultdict(list)
    for a in cfg.get("apps", []):
        if a.get("enabled") is False:
            continue
        if only_dead and not is_dead(a):
            continue
        key, _kind = target_key(a)
        if key:
            out[key].append(str(a.get("id") or a.get("name") or ""))
    return dict(out)


def build_name_index(root: str, names: set[str], *, max_depth: int = 12,
                     max_dirs: int = 20000, seconds: float = 20.0) -> tuple[dict, dict]:
    """单次遍历 root，仅收集命中 names 的可启动文件与目录。

    返回 (index, stats)，index = {name_lower: [{"path","kind","size"}]}。
    """
    t0 = time.time()
    deadline = t0 + float(seconds)
    index = defaultdict(list)
    stats = {"root": os.path.abspath(root), "dirs": 0, "files": 0,
             "hits": 0, "truncated": False, "elapsed": 0.0}

    stack = [(os.path.abspath(root), 0)]
    while stack:
        if stats["dirs"] >= max_dirs or time.time() > deadline:
            stats["truncated"] = True
            break
        cur, depth = stack.pop()
        stats["dirs"] += 1
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        low = e.name.lower()
                        if e.is_dir(follow_symlinks=False):
                            if low in names:
                                index[low].append({"path": e.path, "kind": "folder", "size": 0})
                                stats["hits"] += 1
                            if (depth < max_depth and low not in SKIP_DIRS
                                    and not e.name.startswith("$")):
                                stack.append((e.path, depth + 1))
                        elif e.is_file(follow_symlinks=False) and low in names:
                            ext = os.path.splitext(low)[1]
                            if ext in LAUNCHABLE_EXTS:
                                try:
                                    size = e.stat(follow_symlinks=False).st_size
                                except OSError:
                                    size = 0
                                index[low].append({"path": e.path, "kind": ext[1:], "size": size})
                                stats["hits"] += 1
                            stats["files"] += 1
                    except OSError:
                        continue
        except OSError:
            continue
    stats["elapsed"] = round(time.time() - t0, 2)
    return dict(index), stats


def make_plan(cfg: dict, root: str, *, only_dead: bool = True,
              max_depth: int = 12, max_dirs: int = 20000, seconds: float = 20.0,
              top_k: int = 3, index: dict | None = None) -> dict:
    """生成重绑计划：精确文件名命中 + 稳定锚点排序（同名多候选可人工选择）。"""
    t0 = time.time()
    names = collect_target_names(cfg, only_dead)
    if index is None:
        index, stats = build_name_index(root, set(names), max_depth=max_depth,
                                        max_dirs=max_dirs, seconds=seconds)
    else:
        stats = {"root": os.path.abspath(root), "dirs": 0, "files": 0,
                 "hits": sum(len(v) for v in index.values()),
                 "truncated": False, "elapsed": 0.0, "cached": True}

    roots = wc.get_scan_roots(cfg)
    items = []
    for a in cfg.get("apps", []):
        if a.get("enabled") is False:
            continue
        if only_dead and not is_dead(a):
            continue
        key, expect_kind = target_key(a)
        if not key:
            continue
        old = a.get("anchor") or wa.make_anchor(
            a.get("exe") or a.get("dir", ""), a.get("kind"), resolve_shortcut=False)
        old_exe, old_dir = a.get("exe") or "", a.get("dir") or ""
        raw_hits = [h for h in index.get(key, [])
                    if (h["kind"] == "folder") == (expect_kind == "folder")]
        cands = []
        for hit in raw_hits:
            anc = wa.make_anchor(hit["path"], hit["kind"], resolve_shortcut=False)
            sc = wa._candidate_score(old, hit["path"], hit["kind"],
                                     old_exe, old_dir, anc)
            if key in GENERIC_NAMES:
                conf = "medium"  # 通用辅助文件名一律需人工确认，避免误绑
            elif len(raw_hits) > 1 and sc < wa.STRONG_THRESHOLD:
                conf = "medium"
            else:
                conf = "high"
            cands.append({
                "path": hit["path"], "kind": hit["kind"], "score": sc,
                "exact_name": True, "confidence": conf,
                "allowed": bool(a.get("custom")) or ws.is_inside_any(hit["path"], roots),
            })
        cands.sort(key=lambda x: (-x["score"], not x["allowed"], x["path"]))
        items.append({
            "id": a.get("id"), "name": a.get("name", ""),
            "category": a.get("category", ""), "kind": a.get("kind", "exe"),
            "target_name": key, "old_exe": old_exe, "old_dir": old_dir,
            "candidates": cands[:top_k],
            "suggested": cands[0]["path"] if cands else "",
            "confidence": cands[0]["confidence"] if cands else "",
        })

    matched = sum(1 for i in items if i["suggested"])
    high = sum(1 for i in items if i["confidence"] == "high" and
               i["candidates"] and i["candidates"][0]["allowed"])
    payload = {
        "root": os.path.abspath(root),
        "items": items,
        "stats": {
            "dead": len(items), "target_names": len(names), "matched": matched,
            "high": high, "unmatched": len(items) - matched,
            "allowed": sum(1 for i in items if i["suggested"] and
                           i["candidates"] and i["candidates"][0]["allowed"]),
            "index_hits": stats["hits"], "index_dirs": stats["dirs"],
            "index_seconds": stats["elapsed"], "index_truncated": stats["truncated"],
            "total_seconds": round(time.time() - t0, 2),
        },
    }
    return payload


def default_choices(plan: dict, include_medium: bool = False) -> dict:
    """默认只勾选高置信且允许绑定的候选；include_medium=True 时纳入中置信。"""
    out = {}
    for it in plan.get("items", []):
        cands = it.get("candidates") or []
        if not cands:
            continue
        best = cands[0]
        if not best.get("allowed"):
            continue
        if include_medium or it.get("confidence") == "high":
            out[str(it["id"])] = best["path"]
    return out


def apply_choices_local(cfg: dict, choices: dict, *, roots=None) -> tuple[list[dict], list[dict]]:
    """CLI 直接重绑：复用 anchor.apply_location 与宿主路径规则；调用方负责备份与保存。"""
    from weblauncher import anchor as _anchor  # 显式引用，便于单测 monkeypatch
    roots = roots or wc.get_scan_roots(cfg)
    by_id = {str(a.get("id")): a for a in cfg.get("apps", [])}
    ok_items, fail_items = [], []
    for app_id, raw_path in choices.items():
        app = by_id.get(str(app_id))
        path = os.path.abspath(str(raw_path or "").strip().strip('"').strip("'"))
        if not app:
            fail_items.append({"id": app_id, "path": path, "detail": "未找到该应用"})
            continue
        kind = _anchor.kind_of(path)
        if kind:
            if not os.path.isfile(path):
                fail_items.append({"id": app_id, "path": path, "detail": "文件不存在"})
                continue
        elif os.path.isdir(path):
            kind = "folder"
        else:
            fail_items.append({"id": app_id, "path": path, "detail": "请填写存在的 .exe/.lnk/.url 或文件夹"})
            continue
        if not app.get("custom") and not ws.is_inside_any(path, roots):
            fail_items.append({"id": app_id, "path": path, "detail": "安全拦截：路径不在允许的扫描目录内"})
            continue
        _anchor.apply_location(app, path, kind, roots)
        ok_items.append({"id": app_id, "name": app.get("name", ""), "path": path})
    return ok_items, fail_items
