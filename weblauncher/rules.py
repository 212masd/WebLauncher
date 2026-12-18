# -*- coding: utf-8 -*-
"""WebLauncher · 分类规则加载层

职责：
- 定位并加载 ``config/分类规则.json``（路径相对项目根 ``BASE_DIR``，
  环境变量 ``WELLAUNCHER_RULES`` 可覆盖）；
- 带 mtime 缓存热加载：规则文件被修改后，下次访问自动刷新；
- 文件缺失 / JSON 损坏 / 结构异常时回退到内置默认字典并 ``logger.warning``，
  绝不抛异常导致服务起不来。

对外暴露：
- ``categories()``  有序分类名列表（含「全部」置顶）
- ``emoji()``       分类 -> emoji
- ``gradient()``    分类 -> CSS 渐变
- ``folder_map()``  目录名（小写）-> 分类
- ``keywords()``    分类 -> 关键词数组
- ``clean_folder_name(name)``  清洗目录名（去掉开头序号前缀等）
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
import re
import threading

from .config import BASE_DIR

logger = logging.getLogger("weblauncher.rules")

# ------------------------------------------------------------------
# 内置默认规则（与 config/分类规则.json 等价；JSON 缺失/损坏时回退使用）
# ------------------------------------------------------------------
_DEFAULT_RULES_JSON = "{\n  \"version\": 1,\n  \"categories\": [\n    \"全部\",\n    \"下载工具\",\n    \"影音娱乐\",\n    \"通讯社交\",\n    \"游戏娱乐\",\n    \"开发办公\",\n    \"系统工具\",\n    \"网络网盘\",\n    \"安装包\",\n    \"其他\"\n  ],\n  \"emoji\": {\n    \"下载工具\": \"⬇️\",\n    \"影音娱乐\": \"🎬\",\n    \"通讯社交\": \"💬\",\n    \"游戏娱乐\": \"🎮\",\n    \"开发办公\": \"💻\",\n    \"系统工具\": \"🛠️\",\n    \"网络网盘\": \"🌐\",\n    \"安装包\": \"📦\",\n    \"其他\": \"✨\"\n  },\n  \"gradient\": {\n    \"下载工具\": \"linear-gradient(135deg,#3b82f6,#06b6d4)\",\n    \"影音娱乐\": \"linear-gradient(135deg,#ec4899,#f43f5e)\",\n    \"通讯社交\": \"linear-gradient(135deg,#22c55e,#10b981)\",\n    \"游戏娱乐\": \"linear-gradient(135deg,#8b5cf6,#d946ef)\",\n    \"开发办公\": \"linear-gradient(135deg,#0ea5e9,#6366f1)\",\n    \"系统工具\": \"linear-gradient(135deg,#f59e0b,#f97316)\",\n    \"网络网盘\": \"linear-gradient(135deg,#6366f1,#3b82f6)\",\n    \"安装包\": \"linear-gradient(135deg,#64748b,#475569)\",\n    \"其他\": \"linear-gradient(135deg,#a78bfa,#f0abfc)\"\n  },\n  \"folder_map\": {\n    \"_installers\": \"安装包\",\n    \"11\": \"游戏娱乐\",\n    \"2\": \"系统工具\",\n    \"360\": \"系统工具\",\n    \"7-zip\": \"系统工具\",\n    \"安装包_软件\": \"安装包\",\n    \"按键精灵\": \"系统工具\",\n    \"大模型\": \"开发办公\",\n    \"局域网工具\": \"网络网盘\",\n    \"局域网互传工具\": \"网络网盘\",\n    \"新建文件夹\": \"其他\",\n    \"右键管家\": \"系统工具\",\n    \"桌面宠物\": \"游戏娱乐\",\n    \"beyondeffects\": \"影音娱乐\",\n    \"clash verge\": \"网络网盘\",\n    \"desktoplite\": \"系统工具\",\n    \"doubao\": \"开发办公\",\n    \"ea\": \"系统工具\",\n    \"eagle\": \"影音娱乐\",\n    \"ecloud\": \"网络网盘\",\n    \"evcapture\": \"影音娱乐\",\n    \"fastvideocataloger\": \"影音娱乐\",\n    \"flashcenter\": \"系统工具\",\n    \"game manager\": \"游戏娱乐\",\n    \"google\": \"网络网盘\",\n    \"htplatform\": \"游戏娱乐\",\n    \"huochat\": \"通讯社交\",\n    \"i18n\": \"其他\",\n    \"kedou\": \"其他\",\n    \"kingsoft\": \"开发办公\",\n    \"kodi\": \"影音娱乐\",\n    \"kwifi\": \"网络网盘\",\n    \"lenovoonelite\": \"网络网盘\",\n    \"meshcentral\": \"网络网盘\",\n    \"microsoft\": \"系统工具\",\n    \"microsoft vs code\": \"开发办公\",\n    \"microvirt\": \"游戏娱乐\",\n    \"netease\": \"游戏娱乐\",\n    \"notepad++\": \"开发办公\",\n    \"notion\": \"开发办公\",\n    \"opecomupter\": \"系统工具\",\n    \"openvr_driver\": \"游戏娱乐\",\n    \"pardox\": \"游戏娱乐\",\n    \"pcstory5.0\": \"游戏娱乐\",\n    \"pdfgear\": \"开发办公\",\n    \"potplayer\": \"影音娱乐\",\n    \"python\": \"开发办公\",\n    \"qbittorrent\": \"下载工具\",\n    \"qingfeng\": \"通讯社交\",\n    \"qqpcmgr\": \"系统工具\",\n    \"qqplayer\": \"影音娱乐\",\n    \"quark-cloud-drive\": \"网络网盘\",\n    \"sd\": \"游戏娱乐\",\n    \"sdk\": \"开发办公\",\n    \"sogou\": \"系统工具\",\n    \"sogoupinyin\": \"系统工具\",\n    \"steamtol\": \"游戏娱乐\",\n    \"steamvr_utils\": \"游戏娱乐\",\n    \"tabbit\": \"网络网盘\",\n    \"telegram desktop\": \"通讯社交\",\n    \"typora\": \"开发办公\",\n    \"ultraiso\": \"系统工具\",\n    \"videocat\": \"影音娱乐\",\n    \"vm\": \"系统工具\",\n    \"web download manager\": \"下载工具\",\n    \"weiixn\": \"通讯社交\",\n    \"xmind\": \"开发办公\",\n    \"yacreader\": \"影音娱乐\"\n  },\n  \"keywords\": {\n    \"下载工具\": [\n      \"bbdown\",\n      \"douyindownloader\",\n      \"downloadtool\",\n      \"qbittorrent\",\n      \"web download\",\n      \"idm\",\n      \"gopeed\",\n      \"abdm\",\n      \"xdm\",\n      \"you-get\",\n      \"cat-catch\",\n      \"torrent\",\n      \"aria2\",\n      \"motrix\",\n      \"迅雷\",\n      \"下载\",\n      \"抖音下载\"\n    ],\n    \"影音娱乐\": [\n      \"kodi\",\n      \"potplayer\",\n      \"qqplayer\",\n      \"video\",\n      \"影音\",\n      \"视频\",\n      \"播放\",\n      \"影视\",\n      \"哔哩\",\n      \"bilibili\",\n      \"iwara\",\n      \"pixiv\",\n      \"漫画\",\n      \"yacreader\",\n      \"reader\",\n      \"cataloger\",\n      \"videocat\",\n      \"evcapture\",\n      \"beyondeffects\",\n      \"eagle\",\n      \"录屏\",\n      \"特效\",\n      \"音乐\",\n      \"cloudmusic\",\n      \"网易云\",\n      \"酷狗\",\n      \"qq音乐\"\n    ],\n    \"通讯社交\": [\n      \"telegram\",\n      \"huochat\",\n      \"qingfeng\",\n      \"heybox\",\n      \"黑盒\",\n      \"火柴\",\n      \"wechat\",\n      \"weiixn\",\n      \"微信\",\n      \"discord\",\n      \"社交\",\n      \"语音\",\n      \"qq\"\n    ],\n    \"游戏娱乐\": [\n      \"steam\",\n      \"paradox\",\n      \"pardox\",\n      \"htplatform\",\n      \"红警\",\n      \"尤里\",\n      \"游戏\",\n      \"game\",\n      \"microvirt\",\n      \"模拟器\",\n      \"openvr\",\n      \"steamvr\",\n      \"steamtol\",\n      \"pcstory\",\n      \"租号\",\n      \"zuhaowan\",\n      \"桌面宠物\",\n      \"doom\",\n      \"p社\",\n      \"钢铁雄心\",\n      \"欧陆风云\",\n      \"城市天际线\",\n      \"手柄\",\n      \"赛车\",\n      \"pxn\"\n    ],\n    \"开发办公\": [\n      \"vscode\",\n      \"visual studio code\",\n      \"idea\",\n      \"intellij\",\n      \"python\",\n      \"node\",\n      \"git\",\n      \"docker\",\n      \"studio\",\n      \"office\",\n      \"wps\",\n      \"kingsoft\",\n      \"金山\",\n      \"xmind\",\n      \"typora\",\n      \"notion\",\n      \"pdfgear\",\n      \"notepad\",\n      \"编辑器\",\n      \"开发\",\n      \"编程\",\n      \"jdk\",\n      \"数据库\",\n      \"sdk\",\n      \"大模型\",\n      \"deepseek\",\n      \"kimi\",\n      \"wand\",\n      \"harness\",\n      \"ffmpeg\",\n      \"macro\",\n      \"宏\",\n      \"按键精灵\",\n      \"文档\",\n      \"笔记\"\n    ],\n    \"系统工具\": [\n      \"pcmanager\",\n      \"联想\",\n      \"lenovo\",\n      \"电脑管家\",\n      \"360\",\n      \"autoruns\",\n      \"hibit\",\n      \"startup\",\n      \"rogue\",\n      \"opecomupter\",\n      \"右键管家\",\n      \"清理\",\n      \"优化\",\n      \"驱动\",\n      \"driver\",\n      \"备份\",\n      \"压缩\",\n      \"7-zip\",\n      \"winrar\",\n      \"截图\",\n      \"输入法\",\n      \"sogou\",\n      \"搜狗\",\n      \"flashcenter\",\n      \"flash\",\n      \"desktoplite\",\n      \"vm\",\n      \"虚拟机\",\n      \"microsoft\",\n      \"ultraiso\",\n      \"系统\",\n      \"安全\",\n      \"杀毒\",\n      \"火绒\",\n      \"补丁\",\n      \"运行库\"\n    ],\n    \"网络网盘\": [\n      \"clash\",\n      \"verge\",\n      \"kwifi\",\n      \"代理\",\n      \"meshcentral\",\n      \"远程\",\n      \"局域网\",\n      \"网络\",\n      \"网盘\",\n      \"quark\",\n      \"ecloud\",\n      \"夸克\",\n      \"百度\",\n      \"阿里云盘\",\n      \"互传\",\n      \"传输\",\n      \"google\",\n      \"tabbit\",\n      \"浏览器\",\n      \"chrome\",\n      \"edge\",\n      \"firefox\",\n      \"vpn\",\n      \"加速器\"\n    ],\n    \"安装包\": [\n      \"_installers\",\n      \"安装包\",\n      \"installer\",\n      \"setup\"\n    ]\n  },\n  \"generic_names\": [\n    \"d\",\n    \"c\",\n    \"e\",\n    \"f\",\n    \"g\",\n    \"d:\",\n    \"c:\",\n    \"e:\",\n    \"f:\",\n    \"g:\",\n    \"根目录\",\n    \"新建文件夹\",\n    \"new folder\",\n    \"downloads\",\n    \"下载\",\n    \"app\",\n    \"apps\",\n    \"application\",\n    \"software\",\n    \"programs\",\n    \"program files\",\n    \"tools\",\n    \"tool\",\n    \"工具\",\n    \"desktop\",\n    \"桌面\",\n    \"root\",\n    \"data\",\n    \"backup\",\n    \"备份\",\n    \"misc\",\n    \"temp\",\n    \"tmp\",\n    \"软件\",\n    \"目录\",\n    \"other\",\n    \"其他\",\n    \"全部\"\n  ],\n  \"clean_rules\": {\n    \"prefix_patterns\": [\n      \"^\\\\s*\\\\d{1,3}\\\\s*[ 　_、.．:：)]\\\\s*\"\n    ],\n    \"max_passes\": 3\n  }\n}"


def _default_rules() -> dict:
    return json.loads(_DEFAULT_RULES_JSON)


def _resolve_path() -> pathlib.Path:
    """规则文件路径：环境变量优先，否则 BASE_DIR/config/分类规则.json。"""
    env = os.environ.get("WELLAUNCHER_RULES")
    if env:
        return pathlib.Path(env)
    return BASE_DIR / "config" / "分类规则.json"


_cache = {"path": None, "mtime": None, "data": None}
_lock = threading.Lock()


def _load() -> dict:
    """读取规则；mtime 未变则走缓存；任何异常都回退内置默认。"""
    path = _resolve_path()
    try:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None
        with _lock:
            if (_cache["data"] is not None and _cache["path"] == str(path)
                    and _cache["mtime"] == mtime):
                return _cache["data"]
            if mtime is None:
                logger.warning("分类规则文件缺失，回退内置默认规则：%s", path)
                data = _default_rules()
            else:
                raw = path.read_text(encoding="utf-8")
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("规则根节点必须是对象")
            _cache["path"] = str(path)
            _cache["mtime"] = mtime
            _cache["data"] = data
            return data
    except Exception as e:  # JSON 损坏 / 编码错误 / 结构异常等
        logger.warning("分类规则加载失败（%s），回退内置默认规则", e)
        with _lock:
            _cache["path"] = None
            _cache["mtime"] = None
            _cache["data"] = _default_rules()
            return _default_rules()


def categories() -> list:
    """有序分类名列表（「全部」置顶）。"""
    data = _load()
    return list(data.get("categories") or _default_rules()["categories"])


def emoji() -> dict:
    """分类 -> emoji 映射。"""
    data = _load()
    return dict(data.get("emoji") or _default_rules()["emoji"])


def gradient() -> dict:
    """分类 -> CSS 渐变映射。"""
    data = _load()
    return dict(data.get("gradient") or _default_rules()["gradient"])


def folder_map() -> dict:
    """目录名（小写）-> 分类映射（键统一小写）。"""
    data = _load()
    fmap = data.get("folder_map") or _default_rules()["folder_map"]
    return {str(k).lower(): v for k, v in fmap.items()}


def keywords() -> dict:
    """分类 -> 关键词数组。"""
    data = _load()
    kws = data.get("keywords") or _default_rules()["keywords"]
    return {str(k): list(v) for k, v in kws.items()}


def generic_names() -> set:
    """通用/噪音目录名（小写集合）：第一层目录命中时不当作分类名。"""
    data = _load()
    names = data.get("generic_names") or _default_rules()["generic_names"]
    return {str(n).lower() for n in names}


def clean_folder_name(name: str) -> str:
    """清洗目录名：去掉开头的序号前缀（如 ``01 `` ``02_`` ``03.`` ``1、``）。"""
    if not name:
        return ""
    text = str(name).strip()
    data = _load()
    rules = data.get("clean_rules") or _default_rules()["clean_rules"]
    patterns = rules.get("prefix_patterns") or []
    max_passes = int(rules.get("max_passes", 3))
    for _ in range(max_passes):
        changed = False
        for pat in patterns:
            new_text = re.sub(pat, "", text, count=1)
            if new_text != text:
                text, changed = new_text, True
        if not changed:
            break
    return text.strip()
