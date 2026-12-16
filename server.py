#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🌸 软件召唤阵 · LanSoftCenter
============================================================
一个零第三方依赖（仅 Python 标准库）的局域网软件启动 WebUI。

· 自动扫描 D:\\EXE 一级目录，识别每个软件的主程序 EXE
· 用户名 + 密码登录（PBKDF2 哈希存储，Session Cookie，登录限速）
· 手机 / 平板 / 另一台电脑 用 http://<主机局域网IP>:8765 访问
· 点卡片即在【本机桌面】启动对应软件（白名单 + 路径校验，不接受任意命令）
· 支持分类筛选、搜索、打开所在文件夹、网页内管理、修改密码、重新扫描

安全提示：本工具设计为【可信家庭局域网】使用，请勿把端口直接暴露到公网。
============================================================
"""

import os
import sys
import json
import time
import secrets
import hashlib
import hmac
import re
import socket
import subprocess
import threading
import html
import urllib.parse
import logging
from logging.handlers import RotatingFileHandler
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from datetime import datetime

# 让 Windows 控制台正确显示中文
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

# ------------------------------------------------------------------
# 路径与常量
# ------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
LOG_DIR = BASE_DIR / "logs"
ICON_DIR = BASE_DIR / "icons"
LOG_DIR.mkdir(parents=True, exist_ok=True)
ICON_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_SCAN_ROOT = r"D:\EXE"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8765
DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "Soft@2026"
SESSION_TTL = 12 * 3600          # 登录有效期 12 小时
MAX_LOGIN_FAILS = 5             # 同 IP 连续失败 5 次
LOGIN_LOCK_SECONDS = 60         # 锁定 60 秒

# ------------------------------------------------------------------
# 日志（控制台 + 文件，不记录密码）
# ------------------------------------------------------------------
logger = logging.getLogger("lansoft")
logger.setLevel(logging.INFO)
_fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
try:
    _fh = RotatingFileHandler(LOG_DIR / "server.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    _fh.setFormatter(_fmt)
    logger.addHandler(_fh)
except Exception:
    pass
_sh = logging.StreamHandler(sys.stdout)
_sh.setFormatter(_fmt)
logger.addHandler(_sh)

# ------------------------------------------------------------------
# 密码哈希（PBKDF2-HMAC-SHA256，随机 salt）
# ------------------------------------------------------------------
def hash_password(password: str, salt_hex: str = None):
    if salt_hex is None:
        salt = secrets.token_bytes(16)
        salt_hex = salt.hex()
    else:
        salt = bytes.fromhex(salt_hex)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return salt_hex, dk.hex()

def verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    try:
        _, calc = hash_password(password, salt_hex)
        return hmac.compare_digest(calc, hash_hex)
    except Exception:
        return False

# ------------------------------------------------------------------
# 配置读写（原子写入）
# ------------------------------------------------------------------
_config_lock = threading.Lock()

def default_config():
    salt, phash = hash_password(DEFAULT_PASSWORD)
    return {
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "scan_root": DEFAULT_SCAN_ROOT,
        "scan_roots": [DEFAULT_SCAN_ROOT],
        "lan_only": True,
        "username": DEFAULT_USERNAME,
        "password_salt": salt,
        "password_hash": phash,
        "session_ttl_hours": 12,
        "apps": [],
    }

def load_config():
    if not CONFIG_PATH.exists():
        cfg = default_config()
        save_config(cfg)
        logger.info("已生成初始配置 %s，初始账号 %s / %s", CONFIG_PATH, DEFAULT_USERNAME, DEFAULT_PASSWORD)
        return cfg
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        # 补全缺失字段
        d = default_config()
        for k, v in d.items():
            cfg.setdefault(k, v)
        return cfg
    except Exception as e:
        logger.error("配置文件损坏，已备份并重建：%s", e)
        bak = CONFIG_PATH.with_suffix(".json.bak")
        try:
            CONFIG_PATH.replace(bak)
        except Exception:
            pass
        cfg = default_config()
        save_config(cfg)
        return cfg

def save_config(cfg):
    with _config_lock:
        # 按固定顺序输出，让 scan_root / scan_roots 等常用字段排在文件顶部，
        # 方便直接用记事本改；未知字段追加在后面，apps 大数组始终靠后。
        key_order = ("host", "port", "scan_root", "scan_roots", "lan_only",
                     "username", "password_salt", "password_hash",
                     "session_ttl_hours", "apps")
        ordered = {}
        for k in key_order:
            if k in cfg:
                ordered[k] = cfg[k]
        for k, v in cfg.items():
            if k not in ordered:
                ordered[k] = v
        tmp = CONFIG_PATH.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(ordered, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)

# ------------------------------------------------------------------
# 会话（内存）与登录限速
# ------------------------------------------------------------------
SESSIONS = {}          # token -> {"user":..., "exp": ts}
_sess_lock = threading.Lock()
LOGIN_FAILS = {}        # ip -> {"count":n, "lock_until":ts}
_fail_lock = threading.Lock()

def create_session(user):
    token = secrets.token_urlsafe(32)
    with _sess_lock:
        SESSIONS[token] = {"user": user, "exp": time.time() + SESSION_TTL}
    return token

def get_session(token):
    if not token:
        return None
    with _sess_lock:
        s = SESSIONS.get(token)
        if not s:
            return None
        if s["exp"] < time.time():
            SESSIONS.pop(token, None)
            return None
        return s

def destroy_session(token):
    with _sess_lock:
        SESSIONS.pop(token, None)

def login_check(ip):
    """返回 (allowed, wait_seconds)"""
    with _fail_lock:
        rec = LOGIN_FAILS.get(ip)
        if rec and rec.get("lock_until", 0) > time.time():
            return False, int(rec["lock_until"] - time.time()) + 1
        return True, 0

def login_record_fail(ip):
    with _fail_lock:
        rec = LOGIN_FAILS.get(ip, {"count": 0, "lock_until": 0})
        rec["count"] += 1
        if rec["count"] >= MAX_LOGIN_FAILS:
            rec["lock_until"] = time.time() + LOGIN_LOCK_SECONDS
            rec["count"] = 0
        LOGIN_FAILS[ip] = rec

def login_clear(ip):
    with _fail_lock:
        LOGIN_FAILS.pop(ip, None)

# ------------------------------------------------------------------
# 局域网 / 私有地址判断
# ------------------------------------------------------------------
def is_private_ip(ip):
    if not ip:
        return False
    if ip in ("127.0.0.1", "::1", "localhost"):
        return True
    try:
        addr = ipaddress.ip_address(ip)
        return addr.is_private or addr.is_loopback or addr.is_link_local
    except Exception:
        # 简单字符串兜底
        return (ip.startswith("10.") or ip.startswith("192.168.")
                or re.match(r"^172\.(1[6-9]|2\d|3[0-1])\.", ip) is not None
                or ip.startswith("fc") or ip.startswith("fd"))

import ipaddress  # 放在函数后也无妨，模块加载时已导入

# ------------------------------------------------------------------
# 扫描器：分类规则
# ------------------------------------------------------------------
# 精确目录名映射（小写），基于对 D:\EXE 的实际识别，最准
DIR_CATEGORY = {
    "_installers": "安装包",
    "11": "游戏娱乐",                 # 租号玩 zuhaowan
    "2": "系统工具",                 # QuickLook + 星愿浏览器
    "360": "系统工具",
    "7-zip": "系统工具",
    "安装包_软件": "安装包",
    "按键精灵": "系统工具",
    "大模型": "开发办公",
    "局域网工具": "网络网盘",
    "局域网互传工具": "网络网盘",
    "新建文件夹": "其他",
    "右键管家": "系统工具",
    "桌面宠物": "游戏娱乐",
    "beyondeffects": "影音娱乐",
    "clash verge": "网络网盘",
    "desktoplite": "系统工具",
    "doubao": "开发办公",
    "ea": "系统工具",                # 联想电脑管家 PCManager（货不对板）
    "eagle": "影音娱乐",
    "ecloud": "网络网盘",
    "evcapture": "影音娱乐",
    "fastvideocataloger": "影音娱乐",
    "flashcenter": "系统工具",
    "game manager": "游戏娱乐",
    "google": "网络网盘",
    "htplatform": "游戏娱乐",        # 红警联机平台
    "huochat": "通讯社交",
    "i18n": "其他",
    "kedou": "其他",
    "kingsoft": "开发办公",
    "kodi": "影音娱乐",
    "kwifi": "网络网盘",             # Clash Verge 旧版
    "lenovoonelite": "网络网盘",
    "meshcentral": "网络网盘",
    "microsoft": "系统工具",
    "microsoft vs code": "开发办公",
    "microvirt": "游戏娱乐",         # 逍遥模拟器
    "netease": "游戏娱乐",            # 网易 UU 加速器
    "notepad++": "开发办公",
    "notion": "开发办公",
    "opecomupter": "系统工具",       # Autoruns/HiBit/RogueCleaner
    "openvr_driver": "游戏娱乐",
    "pardox": "游戏娱乐",            # Paradox Launcher
    "pcstory5.0": "游戏娱乐",
    "pdfgear": "开发办公",
    "potplayer": "影音娱乐",
    "python": "开发办公",
    "qbittorrent": "下载工具",
    "qingfeng": "通讯社交",          # 黑盒语音 HeyboxChat
    "qqpcmgr": "系统工具",
    "qqplayer": "影音娱乐",
    "quark-cloud-drive": "网络网盘",
    "sd": "游戏娱乐",                # PXN 莱仕达赛车外设
    "sdk": "开发办公",
    "sogou": "系统工具",
    "sogoupinyin": "系统工具",
    "steamtol": "游戏娱乐",
    "steamvr_utils": "游戏娱乐",
    "tabbit": "网络网盘",
    "telegram desktop": "通讯社交",
    "typora": "开发办公",
    "ultraiso": "系统工具",
    "videocat": "影音娱乐",
    "vm": "系统工具",
    "web download manager": "下载工具",
    "weiixn": "通讯社交",
    "xmind": "开发办公",
    "yacreader": "影音娱乐",
}

# 关键词兜底规则（按顺序，先具体后宽泛）
CATEGORY_KEYWORDS = [
    ("下载工具", ["bbdown", "douyindownloader", "downloadtool", "qbittorrent", "web download",
                 "idm", "gopeed", "abdm", "xdm", "you-get", "cat-catch", "torrent", "aria2",
                 "motrix", "迅雷", "下载", "抖音下载"]),
    ("影音娱乐", ["kodi", "potplayer", "qqplayer", "video", "影音", "视频", "播放", "影视",
                 "哔哩", "bilibili", "iwara", "pixiv", "漫画", "nhentai", "spankang", "yacreader",
                 "reader", "cataloger", "videocat", "evcapture", "beyondeffects", "eagle",
                 "录屏", "特效", "音乐", "cloudmusic", "网易云", "酷狗", "qq音乐"]),
    ("通讯社交", ["telegram", "huochat", "qingfeng", "heybox", "黑盒", "火柴", "wechat",
                 "weiixn", "微信", "discord", "社交", "语音", "qq"]),
    ("游戏娱乐", ["steam", "paradox", "pardox", "htplatform", "红警", "尤里", "游戏", "game",
                 "microvirt", "模拟器", "openvr", "steamvr", "steamtol", "pcstory", "租号",
                 "zuhaowan", "桌面宠物", "doom", "p社", "钢铁雄心", "欧陆风云", "城市天际线",
                 "手柄", "赛车", "pxn"]),
    ("开发办公", ["vscode", "visual studio code", "idea", "intellij", "python", "node", "git",
                 "docker", "studio", "office", "wps", "kingsoft", "金山", "xmind", "typora",
                 "notion", "pdfgear", "notepad", "编辑器", "开发", "编程", "jdk", "数据库",
                 "sdk", "大模型", "deepseek", "kimi", "wand", "harness", "ffmpeg", "macro",
                 "宏", "按键精灵", "文档", "笔记"]),
    ("系统工具", ["pcmanager", "联想", "lenovo", "电脑管家", "360", "autoruns", "hibit",
                 "startup", "rogue", "opecomupter", "右键管家", "清理", "优化", "驱动",
                 "driver", "备份", "压缩", "7-zip", "winrar", "截图", "输入法", "sogou",
                 "搜狗", "flashcenter", "flash", "desktoplite", "vm", "虚拟机", "microsoft",
                 "ultraiso", "系统", "安全", "杀毒", "火绒", "补丁", "运行库"]),
    ("网络网盘", ["clash", "verge", "kwifi", "代理", "meshcentral", "meshc", "远程", "局域网",
                 "网络", "网盘", "quark", "ecloud", "夸克", "百度", "阿里云盘", "互传", "传输",
                 "google", "tabbit", "浏览器", "chrome", "edge", "firefox", "vpn", "加速器"]),
    ("安装包", ["_installers", "安装包", "installer", "setup"]),
]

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

def categorize(dirname: str) -> str:
    low = dirname.lower()
    # 1) 精确
    if low in DIR_CATEGORY:
        return DIR_CATEGORY[low]
    # 2) 前缀（处理带版本号的目录，如 bbdown_1.6.3_...）
    for key, cat in DIR_CATEGORY.items():
        if low.startswith(key) or key in low:
            return cat
    # 3) 关键词
    for cat, kws in CATEGORY_KEYWORDS:
        for kw in kws:
            if kw.lower() in low:
                return cat
    return "其他"

def beautify_name(dirname: str) -> str:
    name = dirname.strip()
    # 去掉末尾的版本/架构/构建后缀（保守，只在明显是后缀时）
    name = re.sub(r"[_\-\s]+(v?\d+\.\d+[\d.]*)([_\-\s]?(win|windows|x64|x86|amd64|portable|full|build|git|setup|installer|20\d{2}).*)?$",
                  "", name, flags=re.I)
    name = re.sub(r"[_\-\s]+(win|windows|x64|x86|amd64|portable|full_build|build|git).*$",
                  "", name, flags=re.I)
    name = name.replace("_", " ").strip()
    name = re.sub(r"\s+", " ", name)
    return name or dirname

# 噪音 EXE（卸载/安装/更新/崩溃上报/运行库/代理助手等，不是主程序）
NOISE_EXE = re.compile(
    r"(unins|uninstall|setup|installer|install|update|upgrade|patch|vcredist|dotnet|"
    r"crash|report|error|repair|redist|unzip|卸载|安装|更新|修复|补丁|运行库|"
    r"unins000|msiexec|chrome_proxy|chrome_pwa|elevation_service|notification_helper|"
    r"nsis|installutil|idmgrhlp|idmbroker|idmintegrator|idmmsg|guidehelper|sgiguide|"
    r"crashrpt|kcrashdumper|dumpuper|liveupdate|updateself|wpsupdate|uninstall|"
    r"_internal|playwright|node\.exe$|7za\.exe|dukpy|jabswitch|jaccess|jar\.exe|jarsigner|"
    r"javac|javadoc|javap|jcmd|jconsole|jdb|jdeprscan|jdeps|jfr|jhsdb|jimage|jinfo|"
    r"jlink|jmap|jmod|jpackage|jps|jrunscript|jshell|jstack|jstat|jstatd|keytool|kinit|"
    r"klist|ktab|rmiregistry|serialver|drvinst|lspinst|apiinstall|crashpad|"
    r"windows-redirector|mitm|adb\.exe|lenovoadbserver|lenovone\.service|lenovone\.subproc|"
    r"lenovone\.wd|airplay-component|lenovone\.upgrade|360central|360deskana|360shellpro|"
    r"360skinview|360tsliveupd|browseringprotection|dailynews|leakfixhelper|"
    r"qhsafescanner|qhsafetray|qhactive|qhtoasts|qhwatchdog|wscReg|softmgr|360instantsetup|"
    r"eainsthelper|smlhelper|smlproxy|softmgrlite|sweeper|tracehelper|360advtool|"
    r"360antitrack|condrvfix|duplicatefile|menuhelper|moduleupdate|popptip|"
    r"simpleime|syscleanerui|driverupdater|drvinst64|scriptExecute|cefutil|desktopplus|"
    r"360screencapture|360searchlite|360netcfg|checksm|dsmain|rmt\.exe|360boxld|"
    r"360boxmain|360evtmg|360patchmgr|kb931125|networkmon|360privacyguard|360realpro|"
    r"360sptool|360tray|popwndlog|popwndtracker|wdpaypro|wdsafedown|360webshield|"
    r"qhsafe|qhsafeMain|qhsafeMain)",
    re.I,
)

# 手工指定主程序（目录名小写 -> 相对该目录的 exe 路径；"" 表示该目录只作为文件夹打开）
# 自动识别不准 / 集合目录 / 残留目录时用这里兜底，最可靠。
MANUAL_EXE = {
    "7-zip": "",                                  # 目录内混有 mitmproxy，无 7zFM 主程序
    "clash verge": r"Clash Verge.exe",            # 新版 Clash Verge（若存在）
    "google": "",                                 # 仅 Chrome 85 残留组件，无 chrome.exe
    "lenovoonelite": r"Lite\LenovoOne.exe",
    "microsoft": "",                              # 仅 Edge 更新组件
    "microvirt": "",                              # 仅 IDM 残留，非逍遥模拟器本体
    "netease": r"UU\5042\uu.exe",                 # 网易 UU 加速器
    "opecomupter": "",                            # Autoruns/HiBit/RogueCleaner 工具集合
    "sogou": "",                                  # 输入法组件，无独立主窗口
    "sogoupinyin": "",
    "web download manager": r"YTPTube\YTPTube.exe",
    "downloadtool": "",                           # IDM/MDM/Gopeed/you-get 等集合
    "安装包_软件": "",                             # 安装包集合
    "quark-cloud-drive": "",                      # 深度内无主程序
    "kingsoft": r"WPS Office\12.1.0.25865\office6\wps.exe",
    "fastvideocataloger": "",
    "按键精灵": r"按键精灵2014\WQM.exe",
    "360": r"Total Security\QHSafeMain.exe",
    "kwifi": r"clash-meta.exe",                   # Clash Verge 内核（GUI 缺失时的主程序）
    "kedou": r"kedou.exe",
    "vm": "",
    "ecloud": "",
    "weiixn": "",
    "i18n": "",
    "新建文件夹": "",
    "openvr_driver": "",
    "steamvr_utils": "",
    "sdk": "",
    "python": r"python.exe",
    "ffmpeg-2024-09-26-git-f43916e217-full_build": r"bin\ffmpeg.exe",
    "2": r"QuickLook-4.4.0\QuickLook.exe",
}

# 目录名 -> 显示名（可选，让卡片更好认；不填则用美化后的目录名）
MANUAL_NAME = {
    "ea": "联想电脑管家",
    "kwifi": "Clash Verge（旧版内核）",
    "opecomupter": "系统维护工具集（Autoruns/HiBit/RogueCleaner）",
    "sd": "PXN 莱仕达赛车模拟",
    "htplatform": "红警联机对战平台",
    "qingfeng": "黑盒语音 HeyboxChat",
    "huochat": "火柴社交",
    "pardox": "Paradox 启动器",
    "pcstory5.0": "PC Story 游戏平台",
    "kedou": "Kedou 下载工具",
    "11": "租号玩",
    "2": "QuickLook 快速预览",
    "360": "360 安全卫士",
    "netease": "网易 UU 加速器",
    "kingsoft": "WPS Office",
    "microsoft": "微软组件（Edge 更新残留）",
    "microvirt": "逍遥模拟器残留（IDM 组件）",
    "ecloud": "百度网盘外壳扩展",
    "weiixn": "微信（空目录）",
    "i18n": "I18N 语言包目录",
    "vm": "虚拟机目录",
    "sdk": "SDK 开发包",
    "openvr_driver": "SteamVR 驱动",
    "steamvr_utils": "SteamVR 工具",
    "安装包_软件": "软件安装包集合",
    "_installers": "安装包集合",
    "downloadtool": "下载工具集合（IDM/Gopeed/MDM/you-get）",
    "大模型": "大模型工具集（DeepSeek Harness 等）",
    "局域网工具": "局域网文件管理 FileBrowser",
    "局域网互传工具": "局域网互传（柠檬 Push）",
    "桌面宠物": "KuroCat 桌面宠物",
    "右键管家": "右键菜单管家",
    "按键精灵": "按键精灵 2014",
    "flashcenter": "Flash 中心（老旧）",
    "game manager": "Steam 库管理",
    "web download manager": "YTPTube 下载器",
    "fastvideocataloger": "FastVideoCataloger 视频目录",
    "videocat": "VideoCat 视频管理",
    "beyondeffects": "BeyondEffects 特效",
    "evcapture": "EV 录屏",
    "eagle": "Eagle 素材管理",
    "notion": "Notion 笔记",
    "typora": "Typora Markdown",
    "xmind": "XMind 思维导图",
    "pdfgear": "PDFgear",
    "ultraiso": "UltraISO 光盘镜像",
    "yacreader": "YACReader 漫画阅读",
    "potplayer": "PotPlayer 播放器",
    "qqplayer": "QQ 影音",
    "kodi": "Kodi 媒体中心",
    "qbittorrent": "qBittorrent",
    "telegram desktop": "Telegram",
    "microsoft vs code": "Visual Studio Code",
    "notepad++": "Notepad++",
    "doubao": "豆包",
    "douyindownloader": "抖音视频下载器",
    "bbdown_1.6.3_20240814_win-x64": "BBDown B站下载",
    "quark-cloud-drive": "夸克网盘",
    "clash verge": "Clash Verge",
    "lenovoonelite": "联想 One Lite 互联",
    "meshcentral": "MeshCentral 远程管理",
    "tabbit": "Tabbit 浏览器",
    "google": "Chrome 85 残留",
    "sogou": "搜狗输入法",
    "sogoupinyin": "搜狗拼音（空目录）",
    "qqpcmgr": "腾讯电脑管家",
    "7-zip": "7-Zip（内含 mitmproxy）",
    "desktoplite": "360 桌面 Lite",
    "steamtol": "SteamTools",
    "python": "Python 运行时",
    "ffmpeg-2024-09-26-git-f43916e217-full_build": "FFmpeg",
}

STOP_TOKENS = {
    "win", "windows", "x64", "x86", "amd64", "portable", "full", "build", "git",
    "setup", "installer", "v", "the", "and", "for", "of", "to", "a", "an", "exe",
    "release", "stable", "beta", "alpha", "final", "new", "old", "latest",
}

def tokens(s: str):
    parts = re.findall(r"[a-z0-9]+|[一-鿿]+", s.lower())
    out = set()
    for p in parts:
        if p in STOP_TOKENS:
            continue
        if re.fullmatch(r"\d+", p):      # 纯数字（版本号/日期）忽略
            continue
        out.add(p)
    return out

def find_exes_shallow(root: str, max_depth=4):
    """收集 root 下深度 <= max_depth 的所有 .exe（不读内容，只 stat）。"""
    found = []

    def walk(d, depth):
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_file(follow_symlinks=False) and e.name.lower().endswith(".exe"):
                            try:
                                size = e.stat(follow_symlinks=False).st_size
                            except OSError:
                                size = 0
                            found.append((e.path, size, depth))
                        elif e.is_dir(follow_symlinks=False) and depth < max_depth:
                            walk(e.path, depth + 1)
                    except OSError:
                        continue
        except OSError:
            return

    walk(root, 0)
    return found

def pick_main_exe(dirpath: str, dirname: str):
    """返回 (exe_path 或 None, kind)。kind: exe / folder。"""
    low = dirname.lower()
    # 1) 手工映射优先（最可靠）
    if low in MANUAL_EXE:
        rel = MANUAL_EXE[low]
        if rel == "":
            return None, "folder"
        cand = os.path.join(dirpath, rel)
        if os.path.isfile(cand):
            return cand, "exe"
        # 手工指定的文件不存在，继续走自动识别（兜底）
    # 2) 自动识别
    candidates = find_exes_shallow(dirpath, 4)
    if not candidates:
        return None, "folder"

    dir_tokens = tokens(dirname)
    best = None
    best_score = -1
    for path, size, depth in candidates:
        fname = os.path.basename(path)
        if NOISE_EXE.search(fname):
            continue
        score = 0
        f_tokens = tokens(os.path.splitext(fname)[0])
        # 目录名与 exe 名 token 重合
        overlap = dir_tokens & f_tokens
        score += len(overlap) * 100
        # 根目录优先
        if depth == 0:
            score += 25
        elif depth == 1:
            score += 8
        # 体积（主程序通常较大，但权重克制）
        if size >= 50 * 1024 * 1024:
            score += 18
        elif size >= 10 * 1024 * 1024:
            score += 12
        elif size >= 2 * 1024 * 1024:
            score += 6
        elif size >= 500 * 1024:
            score += 2
        # 常见主程序命名加分
        if re.search(r"(^|[-_ ])(main|app|program|start|launcher|client|bin)([-_ .]|$)",
                     os.path.splitext(fname)[0], re.I):
            score += 6
        # 同名（去扩展名）强匹配
        if os.path.splitext(fname)[0].lower() == dirname.lower():
            score += 150
        if score > best_score:
            best_score = score
            best = path

    if best is None:
        # 全是噪音 exe，退化为 folder
        return None, "folder"
    return best, "exe"

def slugify(name: str, idx: int):
    s = re.sub(r"[^a-zA-Z0-9一-鿿]+", "-", name).strip("-").lower()
    if not s:
        s = f"app-{idx}"
    return s[:40]

def normalize_roots(roots):
    """规范化扫描目录列表：去空白/引号、去空、去重、转规范绝对路径。"""
    out = []
    for r in roots or []:
        if not isinstance(r, str):
            continue
        r = r.strip().strip('"').strip("'").strip()
        if not r:
            continue
        try:
            r = os.path.normpath(r)
        except Exception:
            continue
        if r not in out:
            out.append(r)
    return out

def get_scan_roots(cfg):
    """返回当前生效的扫描目录列表：优先 scan_roots，兼容旧的单个 scan_root。"""
    roots = normalize_roots(cfg.get("scan_roots"))
    if not roots:
        roots = normalize_roots([cfg.get("scan_root", DEFAULT_SCAN_ROOT)])
    if not roots:
        roots = [DEFAULT_SCAN_ROOT]
    return roots

def scan_apps(scan_root: str):
    """扫描单个根目录的一级子目录，返回自动识别的 apps 列表。"""
    apps = []
    if not os.path.isdir(scan_root):
        logger.warning("扫描根目录不存在：%s", scan_root)
        return apps
    scan_root = os.path.normpath(scan_root)
    entries = sorted(os.listdir(scan_root))
    idx = 0
    for dirname in entries:
        dirpath = os.path.join(scan_root, dirname)
        if not os.path.isdir(dirpath):
            continue
        if dirname in ("$RECYCLE.BIN", "System Volume Information"):
            continue
        idx += 1
        try:
            exe, kind = pick_main_exe(dirpath, dirname)
        except Exception as e:
            logger.warning("扫描 %s 出错：%s", dirname, e)
            exe, kind = None, "folder"
        display = MANUAL_NAME.get(dirname.lower()) or beautify_name(dirname)
        app = {
            "id": slugify(dirname, idx),
            "name": display,
            "root": scan_root,
            "dir": dirpath,
            "exe": exe or "",
            "kind": kind,
            "category": categorize(dirname),
            "icon": "",
            "enabled": True,
            "custom": False,
        }
        apps.append(app)
    return apps

def scan_all_roots(roots):
    """扫描多个根目录并聚合，返回 (apps, per_root 统计)。"""
    all_apps = []
    per_root = []
    for root in roots:
        exists = os.path.isdir(root)
        apps = scan_apps(root) if exists else []
        per_root.append({"root": root, "exists": exists, "count": len(apps)})
        all_apps.extend(apps)
    return all_apps, per_root

def merge_apps(existing, scanned):
    """以 dir 为键合并：保留用户手动改过的 name/category/icon/enabled。"""
    old_by_dir = {}
    for a in (existing or []):
        old_by_dir[os.path.normpath(a.get("dir", ""))] = a
    merged = []
    used_ids = set()
    for s in scanned:
        old = old_by_dir.get(os.path.normpath(s["dir"]))
        if old:
            # 保留用户自定义字段；exe/kind 以最新扫描为准
            s["id"] = old.get("id", s["id"])
            s["name"] = old.get("name", s["name"])
            s["category"] = old.get("category", s["category"])
            s["icon"] = old.get("icon", "")
            s["enabled"] = old.get("enabled", True)
            s["custom"] = old.get("custom", False)
        # 保证 id 唯一
        base_id = s["id"]
        cand = base_id
        n = 2
        while cand in used_ids:
            cand = f"{base_id}-{n}"
            n += 1
        s["id"] = cand
        used_ids.add(cand)
        merged.append(s)
    return merged

# ------------------------------------------------------------------
# 启动 / 打开文件夹（白名单 + 路径校验）
# ------------------------------------------------------------------
def _is_inside(path, root):
    try:
        rp = os.path.realpath(path)
        rr = os.path.realpath(root)
        return rp == rr or rp.startswith(rr.rstrip("\\/") + os.sep)
    except Exception:
        return False

def _is_inside_any(path, roots):
    """路径是否位于任意一个允许的扫描根目录内。"""
    return any(_is_inside(path, r) for r in (roots or []))

def launch_app(app, cfg, client_ip):
    exe = app.get("exe") or ""
    roots = get_scan_roots(cfg)
    if app.get("kind") == "folder" or not exe:
        # 没有主程序：直接打开文件夹
        return open_folder(app, cfg, client_ip)
    if not os.path.isfile(exe):
        return False, "主程序文件不存在（可能已被移动或删除）"
    if not _is_inside_any(exe, roots):
        logger.warning("拒绝启动越界路径：%s (来自 %s)", exe, client_ip)
        return False, "安全拦截：程序路径不在允许的扫描目录内"
    try:
        cwd = os.path.dirname(exe)
        flags = 0
        if os.name == "nt":
            DETACHED_PROCESS = 0x00000008
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        p = subprocess.Popen(
            [exe], cwd=cwd, creationflags=flags, close_fds=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        logger.info("启动 [%s] %s -> PID %s (来自 %s)", app.get("category"), app.get("name"), p.pid, client_ip)
        return True, f"已启动「{app.get('name')}」"
    except Exception as e:
        logger.error("启动失败 %s：%s", exe, e)
        return False, f"启动失败：{e}"

def open_folder(app, cfg, client_ip):
    d = app.get("dir") or ""
    roots = get_scan_roots(cfg)
    if not d or not os.path.isdir(d):
        return False, "文件夹不存在"
    if not _is_inside_any(d, roots):
        return False, "安全拦截：目录不在允许范围内"
    try:
        if os.name == "nt":
            os.startfile(d)  # noqa: S606 (Windows ShellExecute)
        else:
            subprocess.Popen(["xdg-open", d])
        logger.info("打开文件夹 %s (来自 %s)", d, client_ip)
        return True, f"已打开「{app.get('name')}」所在文件夹"
    except Exception as e:
        return False, f"打开失败：{e}"

# ------------------------------------------------------------------
# 前端页面（纯静态字符串，数据走 /api/apps）
# ------------------------------------------------------------------
LOGIN_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>🌸 软件召唤阵 · 登录</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif;min-height:100vh;
 background:linear-gradient(135deg,#1e1b4b 0%,#4c1d95 45%,#831843 100%);
 display:flex;align-items:center;justify-content:center;padding:20px;overflow:hidden;position:relative}
.orb{position:absolute;border-radius:50%;filter:blur(60px);opacity:.5;animation:float 9s ease-in-out infinite}
.orb.o1{width:320px;height:320px;background:#ec4899;top:-80px;left:-60px}
.orb.o2{width:300px;height:300px;background:#6366f1;bottom:-90px;right:-50px;animation-delay:-3s}
.orb.o3{width:220px;height:220px;background:#06b6d4;bottom:10%;left:12%;animation-delay:-6s}
@keyframes float{0%,100%{transform:translateY(0) scale(1)}50%{transform:translateY(-28px) scale(1.08)}}
.card{position:relative;z-index:2;width:100%;max-width:400px;background:rgba(255,255,255,.12);
 backdrop-filter:blur(22px);-webkit-backdrop-filter:blur(22px);border:1px solid rgba(255,255,255,.25);
 border-radius:26px;padding:38px 32px 30px;color:#fff;box-shadow:0 24px 70px rgba(0,0,0,.45)}
.logo{font-size:52px;text-align:center;animation:spin 14s linear infinite;display:inline-block}
@keyframes spin{to{transform:rotate(360deg)}}
h1{text-align:center;font-size:26px;margin:8px 0 4px;letter-spacing:2px;
 background:linear-gradient(90deg,#fbcfe8,#c4b5fd,#a5f3fc);-webkit-background-clip:text;background-clip:text;color:transparent}
.sub{text-align:center;font-size:13px;color:rgba(255,255,255,.75);margin-bottom:26px}
.field{margin-bottom:16px}
.field label{display:block;font-size:13px;margin-bottom:7px;color:rgba(255,255,255,.85)}
.field input{width:100%;padding:13px 15px;border-radius:14px;border:1px solid rgba(255,255,255,.25);
 background:rgba(255,255,255,.92);font-size:15px;outline:none;color:#1e1b4b;transition:.2s}
.field input:focus{border-color:#f0abfc;box-shadow:0 0 0 3px rgba(240,171,252,.35)}
.btn{width:100%;padding:14px;border:none;border-radius:14px;font-size:16px;font-weight:700;color:#fff;
 cursor:pointer;background:linear-gradient(90deg,#ec4899,#8b5cf6);box-shadow:0 10px 26px rgba(139,92,246,.5);
 transition:.18s;letter-spacing:3px}
.btn:active{transform:scale(.97)}
.err{min-height:20px;font-size:13px;color:#fecaca;text-align:center;margin-top:12px}
.tip{margin-top:20px;font-size:11.5px;line-height:1.7;color:rgba(255,255,255,.6);text-align:center}
</style>
</head>
<body>
<div class="orb o1"></div><div class="orb o2"></div><div class="orb o3"></div>
<div class="card">
  <div style="text-align:center"><span class="logo">🌸</span></div>
  <h1>软件召唤阵</h1>
  <div class="sub">LAN Software Launcher · 局域网一键启动</div>
  <form id="f" autocomplete="off">
    <div class="field"><label>账号</label><input id="u" name="username" placeholder="请输入账号" value="admin" autofocus></div>
    <div class="field"><label>密码</label><input id="p" name="password" type="password" placeholder="请输入密码"></div>
    <button class="btn" type="submit">召 唤</button>
    <div class="err" id="err"></div>
  </form>
  <div class="tip">🔒 仅限可信家庭局域网使用，请勿把端口暴露到公网<br>登录后即可在手机 / 电脑上远程启动本机软件</div>
</div>
<script>
const f=document.getElementById('f'),err=document.getElementById('err');
f.addEventListener('submit',async e=>{
  e.preventDefault();err.textContent='';
  const btn=f.querySelector('.btn');btn.disabled=true;btn.textContent='召唤中…';
  try{
    const r=await fetch('/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username:u.value,password:p.value})});
    const d=await r.json();
    if(d.ok){location.href='/';}else{err.textContent=d.msg||'登录失败';btn.disabled=false;btn.textContent='召 唤';}
  }catch(ex){err.textContent='网络错误：'+ex;btn.disabled=false;btn.textContent='召 唤';}
});
</script>
</body></html>"""

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>🌸 软件召唤阵</title>
<style>
:root{--pri:#8b5cf6;--pri2:#ec4899;--bg:#f5f3ff;--card:#fff;--txt:#241b3d;--mut:#8b85a3;--line:#ece8fb}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif;background:var(--bg);color:var(--txt);padding-bottom:90px}
header{position:sticky;top:0;z-index:30;background:linear-gradient(120deg,#4c1d95,#7c3aed 55%,#db2777);
 color:#fff;padding:14px 16px 12px;box-shadow:0 6px 22px rgba(76,29,149,.35)}
.hrow{display:flex;align-items:center;gap:10px;max-width:1200px;margin:0 auto}
.logo{font-size:26px;filter:drop-shadow(0 2px 4px rgba(0,0,0,.25))}
.title{font-size:19px;font-weight:800;letter-spacing:1px;white-space:nowrap}
.title small{display:block;font-size:10.5px;font-weight:400;opacity:.82;letter-spacing:0;margin-top:1px}
.search{flex:1;min-width:0;display:flex;align-items:center;background:rgba(255,255,255,.95);border-radius:999px;padding:0 14px;height:38px}
.search input{border:0;outline:0;flex:1;font-size:14px;background:transparent;color:#333;min-width:0}
.search span{color:#9b8fc4;margin-right:6px}
.iconbtn{border:0;background:rgba(255,255,255,.18);color:#fff;width:38px;height:38px;border-radius:12px;font-size:17px;cursor:pointer;flex:none;transition:.15s}
.iconbtn:active{transform:scale(.92);background:rgba(255,255,255,.32)}
.tabs{display:flex;gap:8px;overflow-x:auto;padding:12px 16px 4px;max-width:1200px;margin:0 auto;scrollbar-width:none}
.tabs::-webkit-scrollbar{display:none}
.tab{flex:none;border:1px solid var(--line);background:#fff;color:var(--mut);padding:7px 15px;border-radius:999px;
 font-size:13px;cursor:pointer;transition:.15s;white-space:nowrap}
.tab.active{background:linear-gradient(90deg,var(--pri),var(--pri2));color:#fff;border-color:transparent;font-weight:700;box-shadow:0 4px 12px rgba(139,92,246,.4)}
.wrap{max-width:1200px;margin:0 auto;padding:14px 16px}
.meta{font-size:12.5px;color:var(--mut);margin:2px 2px 14px;display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(158px,1fr));gap:14px}
.card{background:var(--card);border-radius:18px;padding:16px 12px 13px;text-align:center;cursor:pointer;
 border:1px solid var(--line);box-shadow:0 3px 12px rgba(76,29,149,.06);transition:transform .15s,box-shadow .15s;position:relative;overflow:hidden}
.card:hover{transform:translateY(-4px);box-shadow:0 14px 30px rgba(124,58,237,.18)}
.card:active{transform:scale(.96)}
.card .ic{width:60px;height:60px;border-radius:18px;margin:0 auto 10px;display:flex;align-items:center;justify-content:center;
 font-size:26px;font-weight:800;color:#fff;box-shadow:inset 0 -3px 8px rgba(0,0,0,.12),0 6px 14px rgba(0,0,0,.12)}
.card .nm{font-size:14px;font-weight:700;line-height:1.35;min-height:38px;display:flex;align-items:center;justify-content:center;
 word-break:break-word;padding:0 2px}
.card .cat{margin-top:7px;font-size:11px;color:var(--mut);background:var(--bg);border-radius:999px;padding:3px 9px;display:inline-block}
.card .folder-tag{position:absolute;top:8px;left:8px;font-size:10px;background:#fef3c7;color:#92400e;border-radius:6px;padding:2px 6px}
.card .openf{position:absolute;top:7px;right:7px;width:28px;height:28px;border-radius:9px;border:0;background:rgba(139,92,246,.1);
 color:var(--pri);font-size:14px;cursor:pointer;opacity:0;transition:.15s}
.card:hover .openf{opacity:1}
.card .openf:active{transform:scale(.9)}
.empty{grid-column:1/-1;text-align:center;color:var(--mut);padding:60px 0;font-size:14px}
.empty .big{font-size:54px;margin-bottom:12px}
/* 模态框 */
.mask{position:fixed;inset:0;background:rgba(30,27,75,.55);backdrop-filter:blur(4px);z-index:50;display:none;align-items:flex-end;justify-content:center}
.mask.show{display:flex}
.modal{background:#fff;width:100%;max-width:680px;max-height:88vh;overflow:auto;border-radius:24px 24px 0 0;padding:22px 20px 26px;animation:up .25s ease}
@media(min-width:680px){.mask{align-items:center}.modal{border-radius:24px;max-height:82vh}}
@keyframes up{from{transform:translateY(40px);opacity:.4}to{transform:translateY(0);opacity:1}}
.modal h3{font-size:18px;margin-bottom:4px;display:flex;align-items:center;gap:8px}
.modal .desc{font-size:12.5px;color:var(--mut);margin-bottom:16px;line-height:1.6}
.mrow{display:flex;gap:10px;align-items:center;padding:10px 0;border-bottom:1px solid var(--line);flex-wrap:wrap}
.mrow .mname{flex:1;min-width:140px;font-size:13.5px;font-weight:700}
.mrow input[type=text],.mrow select{padding:8px 10px;border:1px solid var(--line);border-radius:10px;font-size:13px;outline:none;background:#faf9ff}
.mrow input[type=text]{width:130px}
.mrow select{width:118px}
.mrow label{font-size:12px;color:var(--mut);display:flex;align-items:center;gap:4px;cursor:pointer}
.mbtn{border:0;border-radius:12px;padding:10px 16px;font-size:13.5px;font-weight:700;cursor:pointer;transition:.15s}
.mbtn:active{transform:scale(.96)}
.mbtn.pri{background:linear-gradient(90deg,var(--pri),var(--pri2));color:#fff}
.mbtn.ghost{background:#f1edff;color:var(--pri)}
.mbtn.danger{background:#fee2e2;color:#dc2626}
.mbtn:disabled{opacity:.5;cursor:not-allowed}
.mfoot{display:flex;gap:10px;justify-content:flex-end;margin-top:18px;flex-wrap:wrap}
.srbox{background:#faf9ff;border:1px solid var(--line);border-radius:14px;padding:12px 13px;margin-bottom:14px}
.sr-title{font-size:13px;font-weight:800;margin-bottom:8px;color:var(--pri)}
.srbox textarea{width:100%;border:1px solid var(--line);border-radius:10px;padding:9px 11px;font-size:13px;font-family:Consolas,"Courier New",monospace;outline:none;background:#fff;resize:vertical;line-height:1.65;color:#333}
.srbox textarea:focus{border-color:var(--pri)}
.sr-hint{font-size:11.5px;color:var(--mut);margin:7px 0 9px;line-height:1.6}
.sr-hint code{background:#efeaff;padding:1px 5px;border-radius:5px;color:var(--pri);font-family:Consolas,monospace}
.sr-actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.sr-msg{font-size:12px;color:#b45309;line-height:1.5}
.pwfield{margin-bottom:13px}
.pwfield label{display:block;font-size:13px;margin-bottom:6px;color:#555}
.pwfield input{width:100%;padding:12px 13px;border:1px solid var(--line);border-radius:12px;font-size:14px;outline:none}
.pwfield input:focus{border-color:var(--pri)}
/* toast */
#toast{position:fixed;left:50%;bottom:34px;transform:translateX(-50%) translateY(30px);background:rgba(30,27,75,.94);
 color:#fff;padding:12px 20px;border-radius:999px;font-size:13.5px;z-index:99;opacity:0;transition:.28s;max-width:88vw;text-align:center;
 box-shadow:0 10px 30px rgba(0,0,0,.3);pointer-events:none}
#toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
#toast.ok{background:rgba(16,185,129,.95)}#toast.err{background:rgba(220,38,38,.95)}
.spin{display:inline-block;animation:rot 1s linear infinite}
@keyframes rot{to{transform:rotate(360deg)}}
</style>
</head>
<body>
<header>
  <div class="hrow">
    <span class="logo">🌸</span>
    <div class="title">软件召唤阵<small id="sub">LAN Launcher</small></div>
    <div class="search"><span>🔍</span><input id="q" placeholder="搜索软件…" autocomplete="off"></div>
    <button class="iconbtn" id="btnManage" title="管理">⚙️</button>
    <button class="iconbtn" id="btnPw" title="修改密码">🔑</button>
    <button class="iconbtn" id="btnOut" title="退出">🚪</button>
  </div>
</header>
<div class="tabs" id="tabs"></div>
<div class="wrap">
  <div class="meta"><span id="count"></span><span id="ipinfo"></span></div>
  <div class="grid" id="grid"></div>
</div>

<div class="mask" id="maskManage">
  <div class="modal">
    <h3>⚙️ 软件管理</h3>
    <div class="desc">可修改显示名、分类、是否在主页显示；改动会保存到服务器配置。点「重新扫描」会重新识别目录（已手动改过的内容会保留）。</div>
    <div class="srbox">
      <div class="sr-title">📁 扫描目录（每行一个，可同时扫描多个目录）</div>
      <textarea id="scanRoots" rows="3" spellcheck="false" placeholder="D:\EXE&#10;D:\Games&#10;D:\PortableApps"></textarea>
      <div class="sr-hint">可填任意本地文件夹，会自动扫描其下一级子目录；反斜杠 <code>\</code> 直接写即可，也支持正斜杠 <code>/</code>。保存后自动重新扫描，新目录里的软件会出现在主页。</div>
      <div class="sr-actions">
        <button class="mbtn pri" id="btnSaveRoots">💾 保存目录并扫描</button>
        <span class="sr-msg" id="srMsg"></span>
      </div>
    </div>
    <div id="mList"></div>
    <div class="mfoot">
      <button class="mbtn ghost" id="btnRescan">🔄 重新扫描目录</button>
      <button class="mbtn pri" id="btnSaveManage">💾 保存修改</button>
      <button class="mbtn ghost" data-close>关闭</button>
    </div>
  </div>
</div>

<div class="mask" id="maskPw">
  <div class="modal" style="max-width:420px">
    <h3>🔑 修改登录密码</h3>
    <div class="desc">修改后下次登录请使用新密码。</div>
    <div class="pwfield"><label>当前密码</label><input type="password" id="oldPw"></div>
    <div class="pwfield"><label>新密码（至少 6 位）</label><input type="password" id="newPw"></div>
    <div class="pwfield"><label>确认新密码</label><input type="password" id="newPw2"></div>
    <div class="mfoot">
      <button class="mbtn pri" id="btnSavePw">确认修改</button>
      <button class="mbtn ghost" data-close>取消</button>
    </div>
  </div>
</div>

<div id="toast"></div>
<script>
let APPS=[],CATS=[],SCAN_ROOTS=[],activeCat='全部',kw='';
const $=s=>document.querySelector(s);
function toast(msg,type){const t=$('#toast');t.textContent=msg;t.className='show '+(type||'');clearTimeout(t._t);t._t=setTimeout(()=>t.className='',2400);}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function grad(c){return ({'下载工具':'linear-gradient(135deg,#3b82f6,#06b6d4)','影音娱乐':'linear-gradient(135deg,#ec4899,#f43f5e)','通讯社交':'linear-gradient(135deg,#22c55e,#10b981)','游戏娱乐':'linear-gradient(135deg,#8b5cf6,#d946ef)','开发办公':'linear-gradient(135deg,#0ea5e9,#6366f1)','系统工具':'linear-gradient(135deg,#f59e0b,#f97316)','网络网盘':'linear-gradient(135deg,#6366f1,#3b82f6)','安装包':'linear-gradient(135deg,#64748b,#475569)','其他':'linear-gradient(135deg,#a78bfa,#f0abfc)'})[c]||'linear-gradient(135deg,#a78bfa,#f0abfc)';}
function emoji(c){return ({'下载工具':'⬇️','影音娱乐':'🎬','通讯社交':'💬','游戏娱乐':'🎮','开发办公':'💻','系统工具':'🛠️','网络网盘':'🌐','安装包':'📦','其他':'✨'})[c]||'✨';}
function firstChar(n){return (n||'?').trim().charAt(0).toUpperCase();}

async function loadApps(){
  const r=await fetch('/api/apps');
  if(r.status===401){location.href='/login';return;}
  const d=await r.json();
  APPS=d.apps||[];CATS=d.categories||['全部'];
  SCAN_ROOTS=d.scan_roots||(d.scan_root?[d.scan_root]:[]);
  $('#ipinfo').textContent=d.lan_ips?('📡 '+d.lan_ips.join('  ·  ')):'';
  renderTabs();renderGrid();
}
function renderTabs(){
  $('#tabs').innerHTML=CATS.map(c=>`<div class="tab ${c===activeCat?'active':''}" data-c="${esc(c)}">${c==='全部'?'🌸 全部':emoji(c)+' '+esc(c)}</div>`).join('');
  document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{activeCat=t.dataset.c;renderTabs();renderGrid();});
}
function renderGrid(){
  const list=APPS.filter(a=>a.enabled!==false)
    .filter(a=>activeCat==='全部'||a.category===activeCat)
    .filter(a=>!kw||a.name.toLowerCase().includes(kw)||(a.dir||'').toLowerCase().includes(kw));
  $('#count').textContent=`共 ${list.length} 个软件 / 文件夹`;
  if(!list.length){$('#grid').innerHTML='<div class="empty"><div class="big">🫧</div>这里空空如也，换个分类或关键词试试～</div>';return;}
  $('#grid').innerHTML=list.map(a=>`
    <div class="card" data-id="${esc(a.id)}">
      ${a.kind==='folder'?'<span class="folder-tag">文件夹</span>':''}
      <button class="openf" data-open="${esc(a.id)}" title="打开所在文件夹">📂</button>
      <div class="ic" style="background:${grad(a.category)}">${a.icon?esc(a.icon):esc(firstChar(a.name))}</div>
      <div class="nm">${esc(a.name)}</div>
      <span class="cat">${emoji(a.category)} ${esc(a.category)}</span>
    </div>`).join('');
  document.querySelectorAll('.card').forEach(card=>{
    card.onclick=e=>{if(e.target.closest('.openf'))return;launch(card.dataset.id);};
  });
  document.querySelectorAll('.openf').forEach(b=>b.onclick=e=>{e.stopPropagation();openFolder(b.dataset.open);});
}
async function post(url,body){
  const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
  let d={};try{d=await r.json();}catch(e){}
  if(r.status===401){location.href='/login';return null;}
  return d;
}
async function launch(id){
  toast('正在召唤…');
  const d=await post('/api/launch',{id});
  if(d){toast(d.msg||(d.ok?'已启动':'失败'),d.ok?'ok':'err');}
}
async function openFolder(id){
  const d=await post('/api/open-folder',{id});
  if(d)toast(d.msg||(d.ok?'已打开':'失败'),d.ok?'ok':'err');
}
$('#q').addEventListener('input',e=>{kw=e.target.value.trim().toLowerCase();renderGrid();});
$('#btnOut').onclick=async()=>{await post('/logout',{});location.href='/login';};
$('#btnPw').onclick=()=>{$('#maskPw').classList.add('show');};
$('#btnManage').onclick=()=>{renderManage();$('#maskManage').classList.add('show');};
document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>b.closest('.mask').classList.remove('show'));
document.querySelectorAll('.mask').forEach(m=>m.addEventListener('click',e=>{if(e.target===m)m.classList.remove('show');}));

function renderManage(){
  const sr=$('#scanRoots'); if(sr){sr.value=(SCAN_ROOTS||[]).join('\n');}
  const sm=$('#srMsg'); if(sm){sm.textContent='';}
  $('#mList').innerHTML=APPS.map(a=>`
    <div class="mrow" data-id="${esc(a.id)}">
      <div class="mname">${esc(a.name)}<div style="font-weight:400;font-size:11px;color:#999;margin-top:2px">${esc(a.dir)}</div></div>
      <input type="text" class="m-name" value="${esc(a.name)}" style="width:120px">
      <select class="m-cat">${CATS.filter(c=>c!=='全部').map(c=>`<option ${c===a.category?'selected':''}>${c}</option>`).join('')}</select>
      <label><input type="checkbox" class="m-en" ${a.enabled!==false?'checked':''}>显示</label>
    </div>`).join('');
}
$('#btnSaveManage').onclick=async()=>{
  const rows=[...document.querySelectorAll('#mList .mrow')];
  const updates=rows.map(r=>({id:r.dataset.id,name:r.querySelector('.m-name').value.trim(),
    category:r.querySelector('.m-cat').value,enabled:r.querySelector('.m-en').checked}));
  const btn=$('#btnSaveManage');btn.disabled=true;btn.textContent='保存中…';
  const d=await post('/api/update-apps',{apps:updates});
  btn.disabled=false;btn.textContent='💾 保存修改';
  if(d&&d.ok){toast('已保存 ✅','ok');$('#maskManage').classList.remove('show');loadApps();}
  else toast((d&&d.msg)||'保存失败','err');
};
$('#btnRescan').onclick=async()=>{
  const btn=$('#btnRescan');btn.disabled=true;btn.innerHTML='<span class="spin">🔄</span> 扫描中…';
  const d=await post('/api/rescan',{});
  btn.disabled=false;btn.textContent='🔄 重新扫描目录';
  if(d&&d.ok){toast(`扫描完成，共 ${d.count} 个项目`,'ok');await loadApps();renderManage();}
  else toast((d&&d.msg)||'扫描失败','err');
};
$('#btnSaveRoots').onclick=async()=>{
  const roots=$('#scanRoots').value.split('\n').map(s=>s.trim()).filter(Boolean);
  if(!roots.length){toast('至少保留一个扫描目录','err');return;}
  const btn=$('#btnSaveRoots');btn.disabled=true;btn.textContent='保存中…';
  const d=await post('/api/update-scan-roots',{roots});
  btn.disabled=false;btn.textContent='💾 保存目录并扫描';
  if(d&&d.ok){
    SCAN_ROOTS=d.roots||roots;
    const miss=d.missing||[];
    toast(d.msg||('已保存，共 '+d.count+' 项'), miss.length?'':'ok');
    const sm=$('#srMsg');
    if(sm){sm.textContent=miss.length?('⚠️ '+miss.length+' 个目录当前不存在，已保存，创建后重新扫描即可'):('✅ 已保存 '+d.roots.length+' 个目录，共 '+d.count+' 个项目');}
    await loadApps();renderManage();
  } else toast((d&&d.msg)||'保存失败','err');
};
$('#btnSavePw').onclick=async()=>{
  const o=$('#oldPw').value,n=$('#newPw').value,n2=$('#newPw2').value;
  if(n.length<6){toast('新密码至少 6 位','err');return;}
  if(n!==n2){toast('两次输入的新密码不一致','err');return;}
  const d=await post('/api/change-password',{old:o,new:n});
  if(d&&d.ok){toast('密码已修改，下次登录生效','ok');$('#maskPw').classList.remove('show');
    $('#oldPw').value=$('#newPw').value=$('#newPw2').value='';}
  else toast((d&&d.msg)||'修改失败','err');
};
loadApps();
</script>
</body></html>"""

# ------------------------------------------------------------------
# HTTP Handler
# ------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "LanSoftCenter/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # 用我们自己的 logger 记录访问（精简）
        try:
            logger.info("%s - %s", self.client_address[0], fmt % args)
        except Exception:
            pass

    # ---- 基础工具 ----
    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'")

    def _send(self, code, body: bytes, ctype="text/html; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_html(self, text, code=200, extra=None):
        self._send(code, text.encode("utf-8"), "text/html; charset=utf-8", extra)

    def send_json(self, obj, code=200, extra=None):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", extra)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            if length <= 0 or length > 2_000_000:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def get_cookie(self, name):
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            part = part.strip()
            if part.startswith(name + "="):
                return urllib.parse.unquote(part[len(name) + 1:])
        return None

    def current_user(self):
        token = self.get_cookie("sc_session")
        s = get_session(token)
        return s["user"] if s else None

    def require_auth(self):
        if not self.current_user():
            return False
        return True

    def lan_allowed(self):
        cfg = self.server.cfg
        if not cfg.get("lan_only", True):
            return True
        return is_private_ip(self.client_address[0])

    # ---- 路由 ----
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            if not self.lan_allowed():
                self.send_html("<h2 style='font-family:sans-serif;padding:40px'>403 仅允许局域网访问</h2>", 403)
                return
            if path == "/login":
                if self.current_user():
                    self.send_html("", 302, {"Location": "/"})
                else:
                    self.send_html(LOGIN_HTML)
                return
            if path == "/" or path == "/index.html":
                if not self.require_auth():
                    self.send_html("", 302, {"Location": "/login"})
                    return
                self.send_html(INDEX_HTML)
                return
            if path == "/api/apps":
                if not self.require_auth():
                    self.send_json({"ok": False, "msg": "未登录"}, 401)
                    return
                cfg = self.server.cfg
                ips = get_lan_ips()
                roots = get_scan_roots(cfg)
                self.send_json({
                    "ok": True,
                    "apps": cfg.get("apps", []),
                    "categories": CATEGORIES,
                    "scan_roots": roots,
                    "scan_root": roots[0] if roots else cfg.get("scan_root"),
                    "lan_ips": ips,
                })
                return
            self.send_html("<h2 style='font-family:sans-serif;padding:40px'>404 页面不存在</h2>", 404)
        except Exception as e:
            logger.exception("GET %s 出错：%s", path, e)
            try:
                self.send_json({"ok": False, "msg": "服务器内部错误"}, 500)
            except Exception:
                pass

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if not self.lan_allowed():
                self.send_json({"ok": False, "msg": "仅允许局域网访问"}, 403)
                return
            if path == "/login":
                self.handle_login()
                return
            if path == "/logout":
                token = self.get_cookie("sc_session")
                destroy_session(token)
                self.send_json({"ok": True}, extra={
                    "Set-Cookie": "sc_session=; Path=/; Max-Age=0; SameSite=Lax"})
                return
            # 以下都需要登录
            if not self.require_auth():
                self.send_json({"ok": False, "msg": "未登录或登录已过期"}, 401)
                return
            if path == "/api/launch":
                self.handle_launch()
            elif path == "/api/open-folder":
                self.handle_open_folder()
            elif path == "/api/rescan":
                self.handle_rescan()
            elif path == "/api/update-scan-roots":
                self.handle_update_scan_roots()
            elif path == "/api/update-apps":
                self.handle_update_apps()
            elif path == "/api/change-password":
                self.handle_change_password()
            else:
                self.send_json({"ok": False, "msg": "未知接口"}, 404)
        except Exception as e:
            logger.exception("POST %s 出错：%s", path, e)
            try:
                self.send_json({"ok": False, "msg": "服务器内部错误"}, 500)
            except Exception:
                pass

    # ---- 业务处理 ----
    def handle_login(self):
        ip = self.client_address[0]
        ok, wait = login_check(ip)
        if not ok:
            self.send_json({"ok": False, "msg": f"失败次数过多，请 {wait} 秒后再试"}, 429)
            return
        data = self.read_json()
        username = str(data.get("username", "")).strip()
        password = str(data.get("password", ""))
        cfg = self.server.cfg
        if (username == cfg.get("username") and
                verify_password(password, cfg.get("password_salt", ""), cfg.get("password_hash", ""))):
            login_clear(ip)
            token = create_session(username)
            logger.info("登录成功 user=%s ip=%s", username, ip)
            self.send_json({"ok": True, "user": username}, extra={
                "Set-Cookie": f"sc_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}"})
        else:
            login_record_fail(ip)
            logger.warning("登录失败 user=%s ip=%s", username, ip)
            self.send_json({"ok": False, "msg": "账号或密码不正确"}, 401)

    def _find_app(self, app_id):
        for a in self.server.cfg.get("apps", []):
            if a.get("id") == app_id:
                return a
        return None

    def handle_launch(self):
        data = self.read_json()
        app = self._find_app(str(data.get("id", "")))
        if not app:
            self.send_json({"ok": False, "msg": "软件不存在或已被移除"}, 404)
            return
        if app.get("enabled") is False:
            self.send_json({"ok": False, "msg": "该软件已被隐藏"}, 403)
            return
        ok, msg = launch_app(app, self.server.cfg, self.client_address[0])
        self.send_json({"ok": ok, "msg": msg}, 200 if ok else 500)

    def handle_open_folder(self):
        data = self.read_json()
        app = self._find_app(str(data.get("id", "")))
        if not app:
            self.send_json({"ok": False, "msg": "项目不存在"}, 404)
            return
        ok, msg = open_folder(app, self.server.cfg, self.client_address[0])
        self.send_json({"ok": ok, "msg": msg}, 200 if ok else 500)

    def handle_rescan(self):
        cfg = self.server.cfg
        roots = get_scan_roots(cfg)
        scanned, per_root = scan_all_roots(roots)
        cfg["apps"] = merge_apps(cfg.get("apps", []), scanned)
        save_config(cfg)
        logger.info("重新扫描完成，目录=%s，共 %d 项", roots, len(cfg["apps"]))
        self.send_json({"ok": True, "count": len(cfg["apps"]),
                        "roots": roots, "per_root": per_root, "apps": cfg["apps"]})

    def handle_update_scan_roots(self):
        data = self.read_json()
        raw = data.get("roots")
        if isinstance(raw, str):
            raw = raw.splitlines()
        roots = normalize_roots(raw)
        if not roots:
            self.send_json({"ok": False, "msg": "至少要保留一个扫描目录（每行一个路径）"}, 400)
            return
        missing = [r for r in roots if not os.path.isdir(r)]
        cfg = self.server.cfg
        cfg["scan_roots"] = roots
        cfg["scan_root"] = roots[0]  # 同步旧字段，保持向后兼容
        scanned, per_root = scan_all_roots(roots)
        cfg["apps"] = merge_apps(cfg.get("apps", []), scanned)
        save_config(cfg)
        logger.info("扫描目录已更新为 %s，共 %d 项；不存在=%s", roots, len(cfg["apps"]), missing)
        msg = f"已保存 {len(roots)} 个目录，扫描到 {len(cfg['apps'])} 个项目"
        if missing:
            msg += "；以下目录当前不存在（已保存，创建或插入后点重新扫描即可）：" + "、".join(missing)
        self.send_json({"ok": True, "msg": msg, "roots": roots,
                        "missing": missing, "per_root": per_root,
                        "count": len(cfg["apps"]), "apps": cfg["apps"]})

    def handle_update_apps(self):
        data = self.read_json()
        updates = data.get("apps") or []
        cfg = self.server.cfg
        by_id = {a.get("id"): a for a in cfg.get("apps", [])}
        n = 0
        for u in updates:
            a = by_id.get(str(u.get("id", "")))
            if not a:
                continue
            if isinstance(u.get("name"), str) and u["name"].strip():
                a["name"] = u["name"].strip()[:60]
            if u.get("category") in CATEGORIES:
                a["category"] = u["category"]
            if "enabled" in u:
                a["enabled"] = bool(u["enabled"])
            a["custom"] = True
            n += 1
        save_config(cfg)
        logger.info("网页管理更新 %d 项", n)
        self.send_json({"ok": True, "updated": n})

    def handle_change_password(self):
        data = self.read_json()
        old = str(data.get("old", ""))
        new = str(data.get("new", ""))
        cfg = self.server.cfg
        if not verify_password(old, cfg.get("password_salt", ""), cfg.get("password_hash", "")):
            self.send_json({"ok": False, "msg": "当前密码不正确"}, 400)
            return
        if len(new) < 6:
            self.send_json({"ok": False, "msg": "新密码至少 6 位"}, 400)
            return
        salt, phash = hash_password(new)
        cfg["password_salt"] = salt
        cfg["password_hash"] = phash
        save_config(cfg)
        logger.info("密码已修改 ip=%s", self.client_address[0])
        self.send_json({"ok": True, "msg": "密码已更新"})

# ------------------------------------------------------------------
# 网卡 IP
# ------------------------------------------------------------------
def get_lan_ips():
    ips = []
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ip = info[4][0]
            if is_private_ip(ip) and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    # 兜底：连一个 UDP socket 拿出口 IP
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if is_private_ip(ip) and ip not in ips:
            ips.append(ip)
    except Exception:
        pass
    return ips

# ------------------------------------------------------------------
# 入口
# ------------------------------------------------------------------
def main():
    args = sys.argv[1:]
    scan_only = "--scan-only" in args
    cfg = load_config()

    # 端口 / host 覆盖
    if "--port" in args:
        try:
            cfg["port"] = int(args[args.index("--port") + 1])
        except Exception:
            pass
    if "--host" in args:
        try:
            cfg["host"] = args[args.index("--host") + 1]
        except Exception:
            pass

    # 首次或为空：扫描（支持多个目录）
    if not cfg.get("apps"):
        roots = get_scan_roots(cfg)
        scanned, _per = scan_all_roots(roots)
        cfg["apps"] = merge_apps([], scanned)
        save_config(cfg)
        logger.info("首次扫描到 %d 个项目，目录=%s", len(cfg["apps"]), roots)

    if scan_only:
        print("\n===== 扫描结果（%d 项）=====" % len(cfg["apps"]))
        for a in cfg["apps"]:
            exe = a.get("exe") or "(无主程序→仅可打开文件夹)"
            print(f"[{a['category']:<6}] {a['name'][:34]:<36} {a['kind']:<6} {exe}")
        print("==============================\n")
        return

    host = cfg.get("host", DEFAULT_HOST)
    port = int(cfg.get("port", DEFAULT_PORT))
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.cfg = cfg
    httpd.daemon_threads = True

    ips = get_lan_ips()
    print("\n" + "=" * 64)
    print("  🌸 软件召唤阵 LanSoftCenter 已启动")
    print("=" * 64)
    print(f"  本机访问 : http://127.0.0.1:{port}")
    for ip in ips:
        print(f"  局域网   : http://{ip}:{port}   （手机/平板/其他电脑连同一 WiFi）")
    print(f"  账号     : {cfg.get('username')}")
    _roots = get_scan_roots(cfg)
    print(f"  扫描目录 : {len(_roots)} 个")
    for _r in _roots:
        print(f"             - {_r}")
    print(f"  项目数量 : {len(cfg.get('apps', []))}")
    print("-" * 64)
    print("  首次使用若手机打不开：请双击桌面/目录里的")
    print("  「① 首次设置_放行防火墙.bat」并在 UAC 点“是”。")
    print("  按 Ctrl+C 可停止服务。")
    print("=" * 64 + "\n")
    logger.info("服务监听 %s:%s，局域网 IP=%s", host, port, ips)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止服务…")
        logger.info("服务停止")
        httpd.shutdown()

if __name__ == "__main__":
    main()
