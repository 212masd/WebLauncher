from __future__ import annotations

"""WebLauncher · 稳健扫描器

设计原则：
- 按盘符/按扫描根目录分批扫描，每个根目录有深度、目录数、时间三重预算，绝不“狂扫”
- 跳过系统目录与噪音目录（$RECYCLE.BIN、System Volume Information、node_modules…）
- 只 scandir + stat，不读文件内容；单目录扫描异常静默跳过
- 带结果缓存（mtime 摘要），增量重扫只处理发生变化的根目录
- 新盘符检测：列出本机所有固定磁盘，供用户按需加入扫描根目录
"""
import ctypes
import logging
import os
import re
import time
from pathlib import Path

from .config import get_scan_roots

logger = logging.getLogger("weblauncher.scan")

# ------------------------------------------------------------------
# 分类规则（规则层见 weblauncher/rules.py，数据在 config/分类规则.json）
# ------------------------------------------------------------------
from . import rules as _rules
from . import anchor as _anchor


def _refresh_rule_tables() -> None:
    """从规则层刷新模块级表（保持 scanner.CATEGORIES 等旧引用照旧可用）。"""
    global CATEGORIES, CATEGORY_EMOJI, CATEGORY_GRADIENT
    CATEGORIES = _rules.categories()
    CATEGORY_EMOJI = _rules.emoji()
    CATEGORY_GRADIENT = _rules.gradient()


_refresh_rule_tables()


def categorize(dirname: str) -> str:
    """按目录名归类（向后兼容：签名与旧版一致，内部改为走新规则层）。

    顺序：folder_map 精确命中 -> folder_map 前缀/包含 -> keywords 兜底 -> 其他。
    """
    low = (dirname or "").lower()
    fmap = _rules.folder_map()
    if low in fmap:
        return fmap[low]
    for key, cat in fmap.items():
        if low.startswith(key) or key in low:
            return cat
    for cat, kws in _rules.keywords().items():
        for kw in kws:
            if str(kw).lower() in low:
                return cat
    return "其他"


def _categorize_entry(folder: str, dirname: str) -> str:
    """三级优先分类：

    1. 扫描根下第一层目录名（清洗序号前缀后）作分类：清洗后名字已是已知分类
       则采用该分类；否则只要它不是盘符/通用目录名，也采用清洗后的目录名；
    2. folder_map 显式映射；
    3. keywords 兜底；最后落到「其他」。
    """
    if folder:
        cleaned = _rules.clean_folder_name(folder)
        if cleaned and folder.lower() not in _rules.generic_names():
            if cleaned in _rules.categories():
                return cleaned
            return cleaned
    return categorize(dirname)


def beautify_name(dirname: str) -> str:
    name = dirname.strip()
    name = re.sub(r"[_\-\s]+(v?\d+\.\d+[\d.]*)([_\-\s]?(win|windows|x64|x86|amd64|portable|full|build|git|setup|installer|20\d{2}).*)?$",
                  "", name, flags=re.I)
    name = re.sub(r"[_\-\s]+(win|windows|x64|x86|amd64|portable|full_build|build|git).*$",
                  "", name, flags=re.I)
    name = name.replace("_", " ").strip()
    name = re.sub(r"\s+", " ", name)
    return name or dirname


NOISE_EXE = re.compile(
    r"(unins|uninstall|setup|installer|install|update|upgrade|patch|vcredist|dotnet|"
    r"crash|report|error|repair|redist|unzip|卸载|安装|更新|修复|补丁|运行库|"
    r"msiexec|chrome_proxy|chrome_pwa|elevation_service|notification_helper|"
    r"nsis|installutil|_internal|playwright|node\.exe$|7za\.exe|"
    r"javac|javadoc|javap|jcmd|jconsole|jdb|jdeps|jfr|jhsdb|jimage|jinfo|jlink|jmap|"
    r"jmod|jpackage|jps|jrunscript|jshell|jstack|jstat|jstatd|keytool|"
    r"crashpad|mitm|adb\.exe)", re.I)

STOP_TOKENS = {
    "win", "windows", "x64", "x86", "amd64", "portable", "full", "build", "git",
    "setup", "installer", "v", "the", "and", "for", "of", "to", "a", "an", "exe",
    "release", "stable", "beta", "alpha", "final", "new", "old", "latest",
}

SKIP_DIRS = {
    "$recycle.bin", "system volume information", "node_modules", ".git", ".svn",
    "__pycache__", "$windows.~bt", "windows", "program files", "program files (x86)",
    "programdata", "appdata", "recovery", "perflogs", "drivers", "temp",
    "msocache", "onedrivetemp", "wutemp",
}

MANUAL_NAME: dict[str, str] = {
    "ea": "联想电脑管家", "kwifi": "Clash Verge（旧版内核）",
    "opecomupter": "系统维护工具集", "sd": "PXN 莱仕达赛车模拟",
    "htplatform": "红警联机对战平台", "qingfeng": "黑盒语音 HeyboxChat",
    "huochat": "火柴社交", "pardox": "Paradox 启动器", "pcstory5.0": "PC Story 游戏平台",
    "kedou": "Kedou 下载工具", "11": "租号玩", "2": "QuickLook 快速预览",
    "360": "360 安全卫士", "netease": "网易 UU 加速器", "kingsoft": "WPS Office",
    "microvirt": "逍遥模拟器残留", "ecloud": "百度网盘外壳扩展",
    "weiixn": "微信（空目录）", "i18n": "I18N 语言包目录", "vm": "虚拟机目录",
    "sdk": "SDK 开发包", "openvr_driver": "SteamVR 驱动", "steamvr_utils": "SteamVR 工具",
    "安装包_软件": "软件安装包集合", "_installers": "安装包集合",
    "downloadtool": "下载工具集合", "大模型": "大模型工具集",
    "局域网工具": "局域网文件管理", "局域网互传工具": "局域网互传（柠檬 Push）",
    "桌面宠物": "KuroCat 桌面宠物", "右键管家": "右键菜单管家",
    "按键精灵": "按键精灵 2014", "microsoft vs code": "Visual Studio Code",
    "telegram desktop": "Telegram", "bbdown_1.6.3_20240814_win-x64": "BBDown B站下载",
    "quark-cloud-drive": "夸克网盘", "clash verge": "Clash Verge",
    "lenovoonelite": "联想 One Lite 互联", "meshcentral": "MeshCentral 远程管理",
    "google": "Chrome 85 残留", "sogou": "搜狗输入法", "qqpcmgr": "腾讯电脑管家",
    "python": "Python 运行时", "steamtol": "SteamTools",
}


def tokens(s: str):
    out = set()
    for p in re.findall(r"[a-z0-9]+|[一-鿿]+", s.lower()):
        if p in STOP_TOKENS or re.fullmatch(r"\d+", p):
            continue
        out.add(p)
    return out


def _walk_exes(root: str, max_depth: int, max_dirs: int, deadline: float):
    """受预算约束的浅层 exe 收集：深度/目录数/时间三重限制。"""
    found, visited = [], 0

    def walk(d: str, depth: int):
        nonlocal visited
        if depth > max_depth or visited >= max_dirs or time.time() > deadline:
            return
        try:
            with os.scandir(d) as it:
                for e in it:
                    if visited >= max_dirs or time.time() > deadline:
                        return
                    visited += 1
                    try:
                        if e.is_file(follow_symlinks=False) and _anchor.kind_of(e.name):
                            try:
                                sz = e.stat(follow_symlinks=False).st_size
                            except OSError:
                                sz = 0
                            found.append((e.path, sz, depth))
                        elif e.is_dir(follow_symlinks=False) and depth < max_depth:
                            if e.name.lower() not in SKIP_DIRS and not e.name.startswith("$"):
                                walk(e.path, depth + 1)
                    except OSError:
                        continue
        except OSError:
            return

    walk(root, 0)
    return found, visited


def pick_main_exe(dirpath: str, dirname: str, budget: dict) -> tuple[str | None, str]:
    """返回 (exe_path 或 None, kind)。kind: exe / folder。"""
    low = dirname.lower()
    candidates, _ = _walk_exes(dirpath, budget.get("max_depth", 3),
                               budget.get("max_dirs", 500),
                               time.time() + budget.get("time", 2))
    if not candidates:
        return None, "folder"
    dir_tokens = tokens(low)
    best, best_score, best_kind = None, -1, "folder"
    for path, size, depth in candidates:
        fname = os.path.basename(path)
        kind = _anchor.kind_of(fname)
        if not kind:
            continue
        if kind == "exe" and NOISE_EXE.search(fname):
            continue
        if kind in ("lnk", "url") and re.search(r"uninst|卸载|安装|更新|readme|help|官网", fname, re.I):
            continue
        base = os.path.splitext(fname)[0]
        score = len(dir_tokens & tokens(base)) * 100
        score += {0: 25, 1: 8}.get(depth, 0)
        score += {"exe": 12, "lnk": 4, "url": 0}.get(kind, 0)
        if size >= 50 * 1024 * 1024:
            score += 18
        elif size >= 10 * 1024 * 1024:
            score += 12
        elif size >= 2 * 1024 * 1024:
            score += 6
        if re.search(r"(^|[-_ ])(main|app|program|start|launcher|client|bin)([-_ .]|$)", base, re.I):
            score += 6
        if base.lower() == low:
            score += 150
        if score > best_score:
            best_score, best, best_kind = score, path, kind
    return (best, best_kind) if best else (None, "folder")


def slugify(name: str, idx: int) -> str:
    s = re.sub(r"[^a-zA-Z0-9一-鿿]+", "-", name).strip("-").lower()
    return (s or f"app-{idx}")[:40]


# ------------------------------------------------------------------
# 盘符管理
# ------------------------------------------------------------------
def _drive_type(drive: str) -> int:
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(drive)
    except Exception:
        return 0


def list_drives() -> list[dict]:
    """列出本机盘符及类型（3=固定磁盘，4=网络盘，2=可移动）。"""
    drives = []
    try:
        buf = ctypes.create_unicode_buffer(512)
        n = ctypes.windll.kernel32.GetLogicalDriveStringsW(511, buf)
        letters = [p for p in buf[:n].split("\x00") if p]
    except Exception:
        letters = [f"{c}:\\" for c in "CDEFGHIJKLMNOPQRSTUVWXYZ"
                   if os.path.exists(f"{c}:\\")]
    type_names = {2: "可移动", 3: "固定磁盘", 4: "网络磁盘", 5: "光驱"}
    for d in letters:
        t = _drive_type(d) if os.name == "nt" else 3
        free = total = 0
        try:
            if os.path.isdir(d):
                free, total = _disk_usage(d)
        except Exception:
            pass
        drives.append({
            "drive": d.rstrip("\\"),
            "type": type_names.get(t, "未知"),
            "is_fixed": t == 3,
            "total_gb": round(total / 1024**3, 1) if total else 0,
            "free_gb": round(free / 1024**3, 1) if free else 0,
        })
    return drives


def _disk_usage(d: str):
    free = ctypes.c_ulonglong()
    total = ctypes.c_ulonglong()
    ctypes.windll.kernel32.GetDiskFreeSpaceExW(ctypes.c_wchar_p(d), None,
                                               ctypes.byref(total), ctypes.byref(free))
    return free.value, total.value


def detect_new_roots(cfg: dict) -> list[dict]:
    """发现尚未加入扫描根目录的固定磁盘（提示用户，不自动扫描）。"""
    roots = {r[:2].lower() for r in get_scan_roots(cfg)}
    new = []
    for d in list_drives():
        if d["is_fixed"] and d["drive"][:2].lower() not in roots:
            new.append(d)
    return new


# ------------------------------------------------------------------
# 扫描（带缓存与预算）
# ------------------------------------------------------------------
_cache: dict[str, dict] = {}  # root -> {"apps": [...], "mtime": float}
_cache_lock = __import__("threading").Lock()


def _root_fingerprint(root: str) -> float:
    try:
        return os.stat(root).st_mtime
    except OSError:
        return 0.0


def scan_root(root: str, budget: dict | None = None, force: bool = False) -> list[dict]:
    """扫描单个根目录的一级子目录（受预算约束，带缓存）。"""
    root = os.path.normpath(root)
    fp = _root_fingerprint(root)
    with _cache_lock:
        cached = _cache.get(root)
        if cached and not force and cached["mtime"] == fp:
            return cached["apps"]
    apps = []
    if not os.path.isdir(root):
        logger.warning("扫描根目录不存在：%s", root)
        return apps
    budget = budget or {}
    b = {
        "max_depth": budget.get("max_depth", 3),
        "max_dirs": budget.get("max_dirs", 500),
        "time": budget.get("time", 2),
    }
    try:
        entries = sorted(os.listdir(root))
    except OSError as e:
        logger.warning("无法读取根目录 %s：%s", root, e)
        return apps
    idx = 0
    for dirname in entries:
        if dirname.lower() in SKIP_DIRS or dirname.startswith("$"):
            continue
        dirpath = os.path.join(root, dirname)
        if not os.path.isdir(dirpath):
            continue
        idx += 1
        try:
            exe, kind = pick_main_exe(dirpath, dirname, b)
        except Exception as e:
            logger.warning("扫描 %s 出错：%s", dirname, e)
            exe, kind = None, "folder"
        apps.append({
            "id": slugify(dirname, idx),
            "name": MANUAL_NAME.get(dirname.lower()) or beautify_name(dirname),
            "root": root,
            "dir": dirpath,
            "exe": exe or "",
            "kind": kind,
            "category": _categorize_entry(dirname, dirname),
            "rel_dir": os.path.relpath(dirpath, root),
            "folder": dirname,
            "icon": "",
            "enabled": True,
            "custom": False,
            "anchor": _anchor.make_anchor(exe or dirpath, kind),
            "stale": False,
        })
    with _cache_lock:
        _cache[root] = {"apps": apps, "mtime": fp}
    return apps


_USER_FIELDS = ("id", "name", "category", "icon", "enabled", "pinned", "favorite", "custom", "tags")


def _norm_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path or ""))


def _find_by_anchor(old: list[dict], scanned_entry: dict, matched: set) -> dict | None:
    """在未被匹配的旧条目里按强锚点找回对应条目（目录移动/改名后仍可关联）。"""
    s_anchor = scanned_entry.get("anchor") or _anchor.make_anchor(
        scanned_entry.get("exe") or scanned_entry.get("dir", ""), scanned_entry.get("kind"))
    best, best_score = None, 0
    for a in old:
        if id(a) in matched:
            continue
        a_anchor = a.get("anchor") or _anchor.make_anchor(
            a.get("exe") or a.get("dir", ""), a.get("kind"))
        score = _anchor.anchor_match(a_anchor, s_anchor)
        if score >= _anchor.STRONG_THRESHOLD and score > best_score:
            best, best_score = a, score
    return best


def merge_apps_with_stats(existing: list | None, scanned: list[dict],
                          roots: list[str] | None = None) -> tuple[list[dict], dict]:
    """合并扫描结果与已保存条目。

    规则：
    - 已保存条目的用户元数据（收藏/置顶/改名/分类/图标/启用）一律继承；
    - 扫描条目优先按路径匹配，路径变了再按强锚点匹配，匹配上则重绑新路径；
    - 未匹配到的旧条目：custom / favorite / pinned 的尝试按锚点重定位，失败保留并标
      stale=true；纯扫描产生且路径已消失的条目丢弃，不再堆积僵尸条目。
    """
    old = list(existing or [])
    roots = roots or []
    by_path = {_norm_key(a.get("exe") or a.get("dir")): a for a in old}
    matched: set[int] = set()
    merged, used_ids = [], set()
    stats = {"added": 0, "kept": 0, "relinked": 0, "stale": 0, "dropped": 0}

    for s in scanned:
        prev = by_path.get(_norm_key(s.get("exe") or s.get("dir")))
        if prev is None:
            prev = _find_by_anchor(old, s, matched)
        if prev is not None:
            matched.add(id(prev))
            for k in _USER_FIELDS:
                if k in prev:
                    s[k] = prev[k]
            for k, v in prev.items():
                if k not in s:
                    s[k] = v
            stats["kept"] += 1
        else:
            stats["added"] += 1
        s["anchor"] = _anchor.make_anchor(s.get("exe") or s.get("dir", ""), s.get("kind"))
        s["stale"] = False
        s["id"] = _uniq(s.get("id") or "app", used_ids)
        merged.append(s)

    pending = sum(1 for a in old if id(a) not in matched)
    index = _anchor.build_index(roots) if (pending and roots) else None
    for a in old:
        if id(a) in matched:
            continue
        user_owned = bool(a.get("custom") or a.get("favorite") or a.get("pinned"))
        path = a.get("exe") or (a.get("dir") if a.get("kind") == "folder" else "")
        if not path or not os.path.exists(path):
            if not user_owned:
                stats["dropped"] += 1
                continue
            item = dict(a)
            if roots and _anchor.relocate_entry(item, roots, index=index):
                stats["relinked"] += 1
            else:
                item["stale"] = True
                stats["stale"] += 1
        else:
            item = dict(a)
            item["stale"] = False
        item.setdefault("anchor", _anchor.make_anchor(path, item.get("kind")))
        item["id"] = _uniq(item.get("id") or "app", used_ids)
        merged.append(item)
    return merged, stats


def merge_apps(existing: list | None, scanned: list[dict]) -> list[dict]:
    """向后兼容入口：只返回合并后的列表。"""
    return merge_apps_with_stats(existing, scanned)[0]


def _uniq(base_id: str, used: set) -> str:
    cand, n = base_id, 2
    while cand in used:
        cand = f"{base_id}-{n}"
        n += 1
    used.add(cand)
    return cand


def is_inside(path: str, root: str) -> bool:
    try:
        rp, rr = os.path.realpath(path), os.path.realpath(root)
        return rp == rr or rp.startswith(rr.rstrip("\\/") + os.sep)
    except Exception:
        return False


def is_inside_any(path: str, roots: list[str]) -> bool:
    return any(is_inside(path, r) for r in roots)
