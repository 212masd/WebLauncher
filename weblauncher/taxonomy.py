# -*- coding: utf-8 -*-
"""WebLauncher · 双维度分类（目录 × 功能标签）

设计原则：
- 目录维度：以扫描根 / 盘符为顶层，按真实目录层级构建可展开的目录树与计数；
- 标签维度：一个软件可拥有多个「用途标签」。用户显式写入的 app.tags 优先；未设置时
  只依据「显示名 / 主程序文件名 / 末级目录名 / 第一层子目录名 / 标准分类」推断，
  避免扫描根路径（如 D:\\exe\\桌面宠物）污染全部条目的标签；
- 全部为只增能力，不改动既有接口字段的语义。
"""
from __future__ import annotations

import os
import re

from . import rules as _rules

# 精选功能标签表（tag -> emoji / 渐变 / 关键词）
TAG_DEFS = [
    {"name": "游戏本体", "emoji": "🎮", "gradient": "linear-gradient(135deg,#8b5cf6,#d946ef)",
     "keywords": ["steam", "steamapps", "brotato", "frostpunk", "crusader kings", "clannad",
                  "teardown", "slaythespire", "slay the spire", "one step from eden",
                  "rusted warfare", "square 2048", "civilization", "victoria 3", "aoc", "aoe",
                  "游戏", "game", "修改器", "pvz", "植物大战僵尸", "eden", "banner",
                  "door kickers", "makeroom", "zed zone", "时光超市", "时光餐厅", "holdem"]},
    {"name": "游戏平台", "emoji": "🕹️", "gradient": "linear-gradient(135deg,#7c3aed,#ec4899)",
     "keywords": ["steamtools", "steamtol", "steam++", "steam library manager", "htplatform",
                  "红警", "租号玩", "zuhaowan", "pcstory", "paradox", "pardox", "启动器",
                  "launcher", "对战平台", "steam controller"]},
    {"name": "模拟器", "emoji": "👾", "gradient": "linear-gradient(135deg,#a855f7,#f43f5e)",
     "keywords": ["microvirt", "逍遥", "模拟器", "emulator", "openvr", "steamvr", "手柄", "pxn", "莱仕达"]},
    {"name": "桌面宠物", "emoji": "🐾", "gradient": "linear-gradient(135deg,#f472b6,#fb7185)",
     "keywords": ["桌面宠物", "kurocat", "vpet", "桌面精灵", "宠物", "airi", "project airi"]},
    {"name": "影音播放", "emoji": "🎬", "gradient": "linear-gradient(135deg,#ec4899,#f43f5e)",
     "keywords": ["potplayer", "kodi", "qqplayer", "音乐", "播放", "影视", "视频", "algermusic",
                  "cloudmusic", "网易云", "酷狗", "影音", "jellyfin"]},
    {"name": "媒体素材", "emoji": "🖼️", "gradient": "linear-gradient(135deg,#f43f5e,#fb923c)",
     "keywords": ["eagle", "素材", "图库", "漫画", "阅读", "yacreader", "folio flow", "videocat",
                  "cataloger", "dufs", "媒体中心", "相册", "图片", "filebrowser"]},
    {"name": "录屏特效", "emoji": "🎥", "gradient": "linear-gradient(135deg,#fb7185,#f59e0b)",
     "keywords": ["evcapture", "录屏", "录制", "beyondeffects", "特效", "obs", "截图", "snipaste"]},
    {"name": "下载工具", "emoji": "⬇️", "gradient": "linear-gradient(135deg,#3b82f6,#06b6d4)",
     "keywords": ["bbdown", "idm", "qbittorrent", "迅雷", "download", "下载", "gopeed", "motrix",
                  "aria2", "you-get", "cat-catch", "torrent", "xdm", "abdownloadmanager",
                  "misterdownloadmanager"]},
    {"name": "网络代理", "emoji": "🌐", "gradient": "linear-gradient(135deg,#0ea5e9,#6366f1)",
     "keywords": ["clash", "verge", "代理", "vpn", "加速器", "netease", "uu", "kwifi"]},
    {"name": "远程互联", "emoji": "🔗", "gradient": "linear-gradient(135deg,#22d3ee,#3b82f6)",
     "keywords": ["todesk", "crossdesk", "远程", "局域网", "互传", "meshcentral", "meshc",
                  "anydesk", "teamviewer", "lenovoonelite", "remote-control", "mdm", "tabbit"]},
    {"name": "浏览器", "emoji": "🧭", "gradient": "linear-gradient(135deg,#38bdf8,#2563eb)",
     "keywords": ["chrome", "edge", "firefox", "turbo", "浏览器", "browser", "nacl64"]},
    {"name": "网盘同步", "emoji": "☁️", "gradient": "linear-gradient(135deg,#60a5fa,#818cf8)",
     "keywords": ["网盘", "夸克", "quark", "百度", "ecloud", "阿里云盘", "onedrive",
                  "同步", "cloud drive", "cronicle"]},
    {"name": "开发编程", "emoji": "💻", "gradient": "linear-gradient(135deg,#0ea5e9,#6366f1)",
     "keywords": ["vscode", "visual studio code", "trae", "python", "node", "git", "docker",
                  "idea", "intellij", "notepad++", "编程", "开发", "编辑器", "sdk", "jdk",
                  "数据库", "ffmpeg", "markmira", "xtools", " happ"]},
    {"name": "AI 大模型", "emoji": "🤖", "gradient": "linear-gradient(135deg,#6366f1,#a855f7)",
     "keywords": ["大模型", "deepseek", "kimi", "豆包", "doubao", "chatgpt", "llm", "trae", "ai助手"]},
    {"name": "办公文档", "emoji": "📄", "gradient": "linear-gradient(135deg,#2563eb,#0ea5e9)",
     "keywords": ["wps", "office", "kingsoft", "金山", "typora", "notion", "pdfgear", "xmind",
                  "文档", "笔记", "md文件", "办公", "表格", "pdf", "拾放时"]},
    {"name": "系统维护", "emoji": "🛠️", "gradient": "linear-gradient(135deg,#f59e0b,#f97316)",
     "keywords": ["清理", "管家", "autoruns", "hibit", "startup", "argus", "驱动",
                  "driver", "右键管家", "系统", "维护", "备份", "迁移", "filee",
                  "pcmanager", "opecomupter", "总控", "xtools", "quicklook", "dism"]},
    {"name": "压缩归档", "emoji": "📦", "gradient": "linear-gradient(135deg,#64748b,#475569)",
     "keywords": ["7-zip", "winrar", "压缩", "解压", "安装包", "installer", "setup", "iso",
                  "ultraiso", "归档", "_installers"]},
    {"name": "输入法", "emoji": "⌨️", "gradient": "linear-gradient(135deg,#14b8a6,#22c55e)",
     "keywords": ["输入法", "搜狗", "sogou", "ime", "微软拼音"]},
    {"name": "通讯社交", "emoji": "💬", "gradient": "linear-gradient(135deg,#22c55e,#10b981)",
     "keywords": ["telegram", "微信", "wechat", "weiixn", "qq", "火柴", "huochat", "黑盒",
                  "heybox", "discord", "社交", "聊天", "qingfeng", "语音"]},
    {"name": "桌面美化", "emoji": "✨", "gradient": "linear-gradient(135deg,#a78bfa,#f0abfc)",
     "keywords": ["桌面美化", "wacos", "灵动岛", "island-", "悬浮球", "droppoint", "floatyball",
                  "悬浮宇宙", "floatinguniverse", "quicklook", "快速预览", "美化", "壁纸",
                  "主题", "虚拟桌面", "工具灵动岛"]},
    {"name": "安全隐私", "emoji": "🔒", "gradient": "linear-gradient(135deg,#ef4444,#f97316)",
     "keywords": ["360", "火绒", "安全", "杀毒", "防护", "mitmproxy", "密码", "隐私"]},
]

TAG_MAP = {d["name"]: d for d in TAG_DEFS}
DEFAULT_TAG = "其他"
DEFAULT_META = {"name": DEFAULT_TAG, "emoji": "✨",
                "gradient": "linear-gradient(135deg,#a78bfa,#f0abfc)", "keywords": []}

ROOT_LABELS = {
    "d:\\no-steamtool-steam\\steamapps\\common": "Steam 游戏库",
    "d:\\exe\\桌面宠物": "桌面宠物工具集",
    "d:\\exe": "D:\\exe 软件区",
    "d:\\exe\\downloadtool\\idm": "IDM 组件",
    "d:\\exe\\局域网工具": "局域网工具",
    "d:\\exe\\大模型": "大模型工具",
}

_TAG_CLEAN_RE = re.compile(r"[\\/\s,，;；|]+")
_CAT_FALLBACK = {
    "游戏娱乐": "游戏本体", "影音娱乐": "影音播放", "通讯社交": "通讯社交",
    "开发办公": "开发编程", "系统工具": "系统维护", "网络网盘": "远程互联",
    "下载工具": "下载工具", "安装包": "压缩归档",
}


def sanitize_tags(raw) -> list[str]:
    """把用户提交的标签数组清洗为去重、限长、限量的字符串列表。"""
    if not isinstance(raw, (list, tuple)):
        return []
    out, seen = [], set()
    for x in raw:
        s = str(x or "").strip()
        s = _TAG_CLEAN_RE.sub(" ", s).strip()
        if not s or len(s) > 18:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
        if len(out) >= 12:
            break
    return out


def infer_tags(app: dict) -> list[str]:
    """返回该软件的有效标签列表（用户显式 tags 优先，否则自动推断）。"""
    manual = sanitize_tags(app.get("tags"))
    if manual:
        return manual
    exe = str(app.get("exe") or "")
    d = str(app.get("dir") or "")
    cat = str(app.get("category") or "")
    # 只用「局部语义」字段，绝不把扫描根完整路径纳入关键词匹配
    parts = [
        str(app.get("name") or ""),
        os.path.basename(exe),
        os.path.basename(d.rstrip("\\/")),
        str(app.get("folder") or ""),
    ]
    rel = str(app.get("rel_dir") or "")
    if rel:
        parts.append(rel.replace("\\", " / ").replace("/", " / ").split(" / ")[0])
    hay = " ".join(parts).lower()
    found = []
    for td in TAG_DEFS:
        for kw in td["keywords"]:
            if kw.strip() and kw in hay:
                found.append(td["name"])
                break
    if "steamapps\\common" in d.lower() or "steamapps/common" in d.lower():
        if "游戏本体" not in found:
            found.append("游戏本体")
    if not found and cat in _CAT_FALLBACK:
        found.append(_CAT_FALLBACK[cat])
    return found[:6] or [DEFAULT_TAG]


def tag_meta(name: str) -> dict:
    return TAG_MAP.get(name, DEFAULT_META)


def _root_of(app: dict) -> str:
    root = str(app.get("root") or "").rstrip("\\/")
    d = str(app.get("dir") or "").rstrip("\\/")
    if root and d.lower().startswith(root.lower()):
        return root
    if root:
        return root
    drive = os.path.splitdrive(d)[0].rstrip("\\/")
    return drive or d


def _rel_segments(app: dict) -> list[str]:
    root = _root_of(app)
    d = str(app.get("dir") or "").rstrip("\\/")
    if d and root and d.lower().startswith(root.lower()):
        rel = d[len(root):].lstrip("\\/")
        if rel:
            return [seg for seg in rel.replace("/", "\\").split("\\") if seg]
    # root 不在 dir 前缀里（大小写/盘符差异），退化为取末级目录名
    base = os.path.basename(d)
    return [base] if base else []


def root_label(root: str) -> str:
    return ROOT_LABELS.get(root.lower() + "\\") or ROOT_LABELS.get(root.lower()) or (
        os.path.basename(root.rstrip("\\/")) or root)


def dir_group_of(app: dict) -> tuple[str, str]:
    """返回 (扫描根路径, 友好名)。"""
    root = _root_of(app)
    return root, root_label(root)


def enrich_apps(apps: list[dict]) -> list[dict]:
    """给 /api/apps 的每条记录只增分类辅助字段（不修改 config.json 原对象）。"""
    out = []
    for a in apps:
        item = dict(a)
        item["tags"] = infer_tags(a)
        item["tags_manual"] = bool(sanitize_tags(a.get("tags")))
        group, label = dir_group_of(a)
        segs = _rel_segments(a)
        item["dir_group"] = group
        item["dir_label"] = label
        item["dir_rel"] = " / ".join(segs[:2]) if segs else ""
        out.append(item)
    return out


def _tree_node(path: str, label: str):
    return {"path": path, "label": label, "count": 0, "children": {}}


def build_taxonomy(apps: list[dict]) -> dict:
    """构建双维度分类索引：目录树（扫描根 → 子目录层级）× 功能标签。"""
    tree: dict[str, dict] = {}
    roots: dict[str, dict] = {}
    tags: dict[str, dict] = {}

    for a in apps:
        if a.get("enabled") is False:
            continue
        root = _root_of(a)
        segs = _rel_segments(a)
        rnode = tree.setdefault(root, _tree_node(root, root_label(root)))
        rnode["count"] += 1
        roots.setdefault(root, {"path": root, "label": root_label(root), "count": 0})
        roots[root]["count"] += 1
        cur = rnode
        acc = root
        for seg in segs[:6]:
            acc = os.path.join(acc, seg)
            k = acc.lower()
            if k not in cur["children"]:
                cur["children"][k] = _tree_node(acc, _rules.clean_folder_name(seg) or seg)
            cur = cur["children"][k]
            cur["count"] += 1

        for t in infer_tags(a):
            meta = dict(tag_meta(t))
            meta["builtin"] = t in TAG_MAP
            slot = tags.setdefault(t, {**meta, "count": 0})
            slot["count"] += 1

    def _freeze(node: dict) -> dict:
        return {
            "path": node["path"],
            "label": node["label"],
            "count": node["count"],
            "children": [_freeze(c) for c in sorted(
                node["children"].values(), key=lambda x: (-x["count"], x["label"].lower()))],
        }

    tree_list = [_freeze(n) for n in sorted(
        tree.values(), key=lambda x: (-x["count"], x["label"].lower()))]
    dir_list = []
    for rn in tree_list:
        for child in rn["children"]:
            dir_list.append({**child, "root": rn["path"]})
    dir_list.sort(key=lambda x: (-x["count"], x["label"].lower()))

    tag_list = sorted(tags.values(), key=lambda x: (-x["count"], x["name"]))
    return {
        "dirs": dir_list,
        "roots": sorted(roots.values(), key=lambda x: (-x["count"], x["path"].lower())),
        "tree": tree_list,
        "tags": tag_list,
        "tag_defs": [{"name": d["name"], "emoji": d["emoji"], "gradient": d["gradient"]}
                     for d in TAG_DEFS],
    }
