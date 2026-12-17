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
# 分类规则（沿用旧版已调优的规则表）
# ------------------------------------------------------------------
CATEGORIES = ["全部", "下载工具", "影音娱乐", "通讯社交", "游戏娱乐", "开发办公",
              "系统工具", "网络网盘", "安装包", "其他"]

CATEGORY_EMOJI = {
    "下载工具": "⬇️", "影音娱乐": "🎬", "通讯社交": "💬", "游戏娱乐": "🎮",
    "开发办公": "💻", "系统工具": "🛠️", "网络网盘": "🌐", "安装包": "📦", "其他": "✨",
}
CATEGORY_GRADIENT = {
    "下载工具": "linear-gradient(135deg,#3b82f6,#06b6d4)",
    "影音娱乐": "linear-gradient(135deg,#ec4899,#f43f5e)",
    "通讯社交": "linear-gradient(135deg,#22c55e,#10b981)",
    "游戏娱乐": "linear-gradient(135deg,#8b5cf6,#d946ef)",
    "开发办公": "linear-gradient(135deg,#0ea5e9,#6366f1)",
    "系统工具": "linear-gradient(135deg,#f59e0b,#f97316)",
    "网络网盘": "linear-gradient(135deg,#6366f1,#3b82f6)",
    "安装包": "linear-gradient(135deg,#64748b,#475569)",
    "其他": "linear-gradient(135deg,#a78bfa,#f0abfc)",
}

DIR_CATEGORY = {
    "_installers": "安装包", "11": "游戏娱乐", "2": "系统工具", "360": "系统工具",
    "7-zip": "系统工具", "安装包_软件": "安装包", "按键精灵": "系统工具",
    "大模型": "开发办公", "局域网工具": "网络网盘", "局域网互传工具": "网络网盘",
    "新建文件夹": "其他", "右键管家": "系统工具", "桌面宠物": "游戏娱乐",
    "beyondeffects": "影音娱乐", "clash verge": "网络网盘", "desktoplite": "系统工具",
    "doubao": "开发办公", "ea": "系统工具", "eagle": "影音娱乐", "ecloud": "网络网盘",
    "evcapture": "影音娱乐", "fastvideocataloger": "影音娱乐", "flashcenter": "系统工具",
    "game manager": "游戏娱乐", "google": "网络网盘", "htplatform": "游戏娱乐",
    "huochat": "通讯社交", "i18n": "其他", "kedou": "其他", "kingsoft": "开发办公",
    "kodi": "影音娱乐", "kwifi": "网络网盘", "lenovoonelite": "网络网盘",
    "meshcentral": "网络网盘", "microsoft": "系统工具", "microsoft vs code": "开发办公",
    "microvirt": "游戏娱乐", "netease": "游戏娱乐", "notepad++": "开发办公",
    "notion": "开发办公", "opecomupter": "系统工具", "openvr_driver": "游戏娱乐",
    "pardox": "游戏娱乐", "pcstory5.0": "游戏娱乐", "pdfgear": "开发办公",
    "potplayer": "影音娱乐", "python": "开发办公", "qbittorrent": "下载工具",
    "qingfeng": "通讯社交", "qqpcmgr": "系统工具", "qqplayer": "影音娱乐",
    "quark-cloud-drive": "网络网盘", "sd": "游戏娱乐", "sdk": "开发办公",
    "sogou": "系统工具", "sogoupinyin": "系统工具", "steamtol": "游戏娱乐",
    "steamvr_utils": "游戏娱乐", "tabbit": "网络网盘", "telegram desktop": "通讯社交",
    "typora": "开发办公", "ultraiso": "系统工具", "videocat": "影音娱乐",
    "vm": "系统工具", "web download manager": "下载工具", "weiixn": "通讯社交",
    "xmind": "开发办公", "yacreader": "影音娱乐",
}

CATEGORY_KEYWORDS = [
    ("下载工具", ["bbdown", "douyindownloader", "downloadtool", "qbittorrent",
                 "web download", "idm", "gopeed", "abdm", "xdm", "you-get",
                 "cat-catch", "torrent", "aria2", "motrix", "迅雷", "下载", "抖音下载"]),
    ("影音娱乐", ["kodi", "potplayer", "qqplayer", "video", "影音", "视频", "播放",
                 "影视", "哔哩", "bilibili", "iwara", "pixiv", "漫画", "yacreader",
                 "reader", "cataloger", "videocat", "evcapture", "beyondeffects",
                 "eagle", "录屏", "特效", "音乐", "cloudmusic", "网易云", "酷狗", "qq音乐"]),
    ("通讯社交", ["telegram", "huochat", "qingfeng", "heybox", "黑盒", "火柴",
                 "wechat", "weiixn", "微信", "discord", "社交", "语音", "qq"]),
    ("游戏娱乐", ["steam", "paradox", "pardox", "htplatform", "红警", "尤里", "游戏",
                 "game", "microvirt", "模拟器", "openvr", "steamvr", "steamtol",
                 "pcstory", "租号", "zuhaowan", "桌面宠物", "doom", "p社", "钢铁雄心",
                 "欧陆风云", "城市天际线", "手柄", "赛车", "pxn"]),
    ("开发办公", ["vscode", "visual studio code", "idea", "intellij", "python", "node",
                 "git", "docker", "studio", "office", "wps", "kingsoft", "金山",
                 "xmind", "typora", "notion", "pdfgear", "notepad", "编辑器", "开发",
                 "编程", "jdk", "数据库", "sdk", "大模型", "deepseek", "kimi", "wand",
                 "harness", "ffmpeg", "macro", "宏", "按键精灵", "文档", "笔记"]),
    ("系统工具", ["pcmanager", "联想", "lenovo", "电脑管家", "360", "autoruns", "hibit",
                 "startup", "rogue", "opecomupter", "右键管家", "清理", "优化", "驱动",
                 "driver", "备份", "压缩", "7-zip", "winrar", "截图", "输入法", "sogou",
                 "搜狗", "flashcenter", "flash", "desktoplite", "vm", "虚拟机",
                 "microsoft", "ultraiso", "系统", "安全", "杀毒", "火绒", "补丁", "运行库"]),
    ("网络网盘", ["clash", "verge", "kwifi", "代理", "meshcentral", "远程", "局域网",
                 "网络", "网盘", "quark", "ecloud", "夸克", "百度", "阿里云盘", "互传",
                 "传输", "google", "tabbit", "浏览器", "chrome", "edge", "firefox",
                 "vpn", "加速器"]),
    ("安装包", ["_installers", "安装包", "installer", "setup"]),
]


def categorize(dirname: str) -> str:
    low = dirname.lower()
    if low in DIR_CATEGORY:
        return DIR_CATEGORY[low]
    for key, cat in DIR_CATEGORY.items():
        if low.startswith(key) or key in low:
            return cat
    for cat, kws in CATEGORY_KEYWORDS:
        for kw in kws:
            if kw.lower() in low:
                return cat
    return "其他"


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
                        if e.is_file(follow_symlinks=False) and e.name.lower().endswith(".exe"):
                            found.append((e.path, e.stat(follow_symlinks=False).st_size, depth))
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
    best, best_score = None, -1
    for path, size, depth in candidates:
        fname = os.path.basename(path)
        if NOISE_EXE.search(fname):
            continue
        base = os.path.splitext(fname)[0]
        score = len(dir_tokens & tokens(base)) * 100
        score += {0: 25, 1: 8}.get(depth, 0)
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
            best_score, best = score, path
    return (best, "exe") if best else (None, "folder")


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
            "category": categorize(dirname),
            "icon": "",
            "enabled": True,
            "custom": False,
        })
    with _cache_lock:
        _cache[root] = {"apps": apps, "mtime": fp}
    return apps


def merge_apps(existing: list | None, scanned: list[dict]) -> list[dict]:
    """以 dir 为键合并，保留用户改过的字段；补充缺失的旧条目（custom 条目不丢）。"""
    old_by_dir = {os.path.normpath(a.get("dir", "")): a for a in (existing or [])}
    merged, used_ids = [], set()
    for s in scanned:
        old = old_by_dir.pop(os.path.normpath(s["dir"]), None)
        if old:
            s["id"] = old.get("id", s["id"])
            s["name"] = old.get("name", s["name"])
            s["category"] = old.get("category", s["category"])
            s["icon"] = old.get("icon", "")
            s["enabled"] = old.get("enabled", True)
            s["custom"] = old.get("custom", False)
        s["id"] = _uniq(s["id"], used_ids)
        merged.append(s)
    for old in old_by_dir.values():  # 用户手动添加的条目保留
        if old.get("custom") or old.get("enabled", True):
            old = dict(old)
            old["id"] = _uniq(old.get("id", "app"), used_ids)
            merged.append(old)
    return merged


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
