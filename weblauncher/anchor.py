# -*- coding: utf-8 -*-
"""稳定锚点与路径重定位。

解决的问题：config.json 里保存的条目以绝对路径为身份，目录结构一变动就失效。
本模块不把路径当身份，而是给每个条目生成「不随移动变化的锚点」（文件名 / 所在目录名 /
快捷方式目标名 / 文件大小），在手动扫描或用户点击启动时按锚点在扫描根内重新定位。

不做任何后台常驻扫描：所有查找都由用户动作（点扫描按钮 / 点启动 / 点重新定位）触发。
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from typing import Optional

logger = logging.getLogger("weblauncher.anchor")

SUPPORTED_EXTS = (".exe", ".lnk", ".url")
LAUNCHABLE_EXTS = (".exe", ".lnk", ".url")
# 与 scanner.SKIP_DIRS 保持一致；此处独立定义以避免循环导入
SKIP_DIRS = {
    "$recycle.bin", "system volume information", "node_modules", ".git", ".svn",
    "__pycache__", "$windows.~bt", "windows", "program files", "program files (x86)",
    "programdata", "appdata", "recovery", "perflogs", "drivers", "temp",
    "msocache", "onedrivetemp", "wutemp",
}

_lnk_cache: dict[str, tuple[int, dict]] = {}


def kind_of(path: str) -> Optional[str]:
    """按扩展名返回条目类型：exe / lnk / url；非可启动文件返回 None。"""
    ext = os.path.splitext(path or "")[1].lower()
    if ext == ".exe":
        return "exe"
    if ext == ".lnk":
        return "lnk"
    if ext == ".url":
        return "url"
    return None


def is_launchable(path: str) -> bool:
    return kind_of(path) is not None


def parse_url(path: str) -> str:
    """读取 .url 的 URL= 行。"""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line.lower().startswith("url="):
                    return line[4:].strip()
    except OSError:
        pass
    return ""


def parse_lnk(path: str) -> dict:
    """尽力解析 Windows .lnk，返回 {target, arguments, working_dir, icon}。

    使用系统自带 WScript.Shell COM，无第三方依赖；解析失败返回空字典，不影响条目收录。
    """
    try:
        st = os.stat(path)
        key = os.path.normcase(os.path.abspath(path))
        cached = _lnk_cache.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1]:
            return cached[1]
    except OSError:
        return {}

    result = {"target": "", "arguments": "", "working_dir": "", "icon": ""}
    if os.name != "nt":
        return result
    try:
        safe = (path or "").replace("'", "''")
        ps = (
            "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('" + safe + "');"
            "[pscustomobject]@{"
            "target=[string]$s.TargetPath;"
            "arguments=[string]$s.Arguments;"
            "working_dir=[string]$s.WorkingDirectory;"
            "icon=[string]$s.IconLocation}"
            "|ConvertTo-Json -Compress"
        )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="ignore", timeout=5, creationflags=flags)
        if p.returncode == 0 and p.stdout.strip():
            data = json.loads(p.stdout.strip())
            if isinstance(data, dict):
                result = {k: str(data.get(k) or "") for k in result}
    except Exception as e:
        logger.debug("解析快捷方式失败 %s：%s", path, e)
    if result.get("target"):
        try:
            _lnk_cache[os.path.normcase(os.path.abspath(path))] = (os.stat(path).st_mtime_ns, result)
        except OSError:
            pass
    return result


def make_anchor(path: str, kind: Optional[str] = None,
                resolve_shortcut: bool = True) -> dict:
    """生成条目的稳定锚点（只含不随移动变化的属性，不含绝对路径）。"""
    kind = kind or kind_of(path)
    if not path:
        return {"stem": "", "dir": "", "parent": "", "target": "", "size": 0, "kind": kind or ""}
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    parent = os.path.basename(os.path.dirname(path) or "").lower()
    grand = os.path.basename(os.path.dirname(os.path.dirname(path) or "") or "").lower()
    target, size = "", 0
    try:
        if kind == "lnk":
            if resolve_shortcut:
                target = os.path.splitext(os.path.basename(parse_lnk(path).get("target") or ""))[0].lower()
        elif kind == "url":
            target = parse_url(path).lower()
        else:
            size = os.stat(path).st_size
    except OSError:
        pass
    return {"stem": stem, "dir": parent, "parent": grand,
            "target": target, "size": size, "kind": kind or ""}


def anchor_match(old: dict, new: dict) -> int:
    """计算两个锚点的相似度得分；>=60 可视为同一程序。"""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return 0
    o_stem, n_stem = old.get("stem", ""), new.get("stem", "")
    o_dir, n_dir = old.get("dir", ""), new.get("dir", "")
    o_target, n_target = old.get("target", ""), new.get("target", "")
    score = 0
    if o_stem and o_stem == n_stem:
        score += 60
    if o_dir and o_dir == n_dir:
        score += 35
    if old.get("parent") and old.get("parent") == new.get("parent"):
        score += 8
    if o_target and n_target and o_target == n_target:
        score += 60
    if old.get("kind") == new.get("kind") and new.get("kind"):
        score += 6
    o_size, n_size = old.get("size") or 0, new.get("size") or 0
    if o_size and o_size == n_size:
        score += 15
    return score


MATCH_THRESHOLD = 60
STRONG_THRESHOLD = 75


def _iter_candidates(roots: list[str], max_depth: int, max_dirs: int, deadline: float):
    """在扫描根内收集可启动文件（exe/lnk/url）与目录，受深度/目录数/时间预算约束。"""
    seen_dirs = 0
    for root in roots:
        if not os.path.isdir(root) or time.time() > deadline:
            continue
        stack = [(root, 0)]
        while stack and seen_dirs < max_dirs and time.time() < deadline:
            cur, depth = stack.pop()
            seen_dirs += 1
            try:
                with os.scandir(cur) as it:
                    for e in it:
                        if time.time() > deadline or seen_dirs >= max_dirs:
                            break
                        try:
                            if e.is_dir(follow_symlinks=False):
                                if depth < max_depth and e.name.lower() not in SKIP_DIRS and not e.name.startswith("$"):
                                    stack.append((e.path, depth + 1))
                            elif e.is_file(follow_symlinks=False) and kind_of(e.name):
                                yield e.path, kind_of(e.name)
                        except OSError:
                            continue
            except OSError:
                continue


def _candidate_score(old: dict, path: str, kind: str, old_exe: str, old_dir: str,
                     anc: dict | None = None) -> int:
    anc = anc if anc is not None else make_anchor(path, kind, resolve_shortcut=False)
    score = anchor_match(old, anc)
    # 与旧路径的目录后缀重合度高 => 更可能是同一软件被整体搬移
    old_parts = [p.lower() for p in os.path.normpath(old_exe or old_dir).split(os.sep) if p]
    new_parts = [p.lower() for p in os.path.normpath(path).split(os.sep) if p]
    common = 0
    for a, b in zip(reversed(old_parts[:-1]), reversed(new_parts[:-1])):
        if a != b:
            break
        common += 1
    if common >= 2:
        score += min(common, 4) * 5
    return score


def locate(app: dict, roots: list[str], budget: dict | None = None) -> tuple[Optional[str], Optional[str], int]:
    """按 app 的锚点在 roots 内实时定位目标，返回 (path, kind, score)。

    找不到返回 (None, None, 0)。预算默认 max_depth=4 / max_dirs=1500 / time=1.8s。
    """
    budget = budget or {}
    max_depth = int(budget.get("max_depth", 4))
    max_dirs = int(budget.get("max_dirs", 1500))
    seconds = float(budget.get("time", 1.8))
    old = app.get("anchor") or make_anchor(app.get("exe") or app.get("dir", ""), app.get("kind"))
    old_exe = app.get("exe") or ""
    old_dir = app.get("dir") or ""
    kind = app.get("kind") or "folder"

    # 旧所在根优先，减少跨盘搜索耗时
    ordered = sorted(roots, key=lambda r: 0 if old_exe.lower().startswith(os.path.normpath(r).lower()) else 1)
    deadline = time.time() + seconds
    best, best_kind, best_score = None, None, 0

    if kind == "folder" and not old_exe:
        target_dir = (old.get("dir") or os.path.basename(old_dir.rstrip("\\/"))).lower()
        for root in ordered:
            if not os.path.isdir(root) or time.time() > deadline:
                continue
            for cur, dirs, _files in os.walk(root):
                if time.time() > deadline:
                    break
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith("$")]
                for d in list(dirs):
                    if d.lower() == target_dir:
                        cand = os.path.join(cur, d)
                        return cand, "folder", 100
    else:
        for path, cand_kind in _iter_candidates(ordered, max_depth, max_dirs, deadline):
            sc = _candidate_score(old, path, cand_kind, old_exe, old_dir)
            if sc > best_score:
                best, best_kind, best_score = path, cand_kind, sc
    if best_score < MATCH_THRESHOLD:
        return None, None, best_score
    return best, best_kind, best_score


def apply_location(app: dict, path: str, kind: str, roots: list[str]) -> dict:
    """把新路径写回 app 的派生字段（不动 id/name/category/icon/enabled/pinned/favorite/custom）。"""
    is_dir = kind == "folder" or os.path.isdir(path)
    app["dir"] = path if is_dir else os.path.dirname(path)
    app["exe"] = "" if is_dir else path
    app["kind"] = "folder" if is_dir else kind
    app["anchor"] = make_anchor(path, app["kind"])
    app["stale"] = False
    root = next((r for r in roots if _inside(path, r)), None)
    if root:
        app["root"] = root
        try:
            app["rel_dir"] = os.path.relpath(app["dir"], root).split(os.sep)[0]
            app["folder"] = app["rel_dir"]
        except ValueError:
            pass
    return app


def _inside(path: str, root: str) -> bool:
    try:
        p, r = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(root))
        return p == r or p.startswith(r.rstrip("\\/") + os.sep)
    except Exception:
        return False


def build_index(roots: list[str], budget: dict | None = None) -> list[dict]:
    """一次遍历扫描根，构建可启动文件的锚点索引，供批量重绑复用。"""
    budget = budget or {}
    max_depth = int(budget.get("max_depth", 4))
    max_dirs = int(budget.get("max_dirs", 4000))
    seconds = float(budget.get("time", 6))
    deadline = time.time() + seconds
    out = []
    for path, kind in _iter_candidates(roots, max_depth, max_dirs, deadline):
        out.append({"path": path, "kind": kind,
                    "anchor": make_anchor(path, kind, resolve_shortcut=False)})
    return out


def match_from_index(app: dict, index: list[dict]) -> tuple[Optional[str], Optional[str], int]:
    """从预先构建的索引里按锚点匹配单条，返回 (path, kind, score)。"""
    old = app.get("anchor") or make_anchor(
        app.get("exe") or app.get("dir", ""), app.get("kind"))
    old_exe, old_dir = app.get("exe") or "", app.get("dir") or ""
    best, best_kind, best_score = None, None, 0
    for item in index:
        sc = _candidate_score(old, item["path"], item["kind"], old_exe, old_dir, item["anchor"])
        if sc > best_score:
            best, best_kind, best_score = item["path"], item["kind"], sc
    if best_score < MATCH_THRESHOLD:
        return None, None, best_score
    return best, best_kind, best_score


def relocate_entry(app: dict, roots: list[str], budget: dict | None = None,
                   index: list[dict] | None = None) -> bool:
    """尝试按锚点重定位单条；成功则原地更新并返回 True。"""
    path = app.get("exe") or (app.get("dir") if app.get("kind") == "folder" else "")
    if path and os.path.exists(path):
        if app.get("stale"):
            app["stale"] = False
        return True
    if index is not None:
        found, kind, _score = match_from_index(app, index)
    else:
        found, kind, _score = locate(app, roots, budget)
    if not found:
        return False
    apply_location(app, found, kind, roots)
    return True
