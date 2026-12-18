# -*- coding: utf-8 -*-
"""应用名称匹配规则 —— 纯函数，前端 frontend/static/app.js 里的 matchApp 必须与此完全同规则。

规则（2026-12-18 用户确认）：
1. 只按「名称」匹配，绝不看路径/目录/分类；
2. 忽略首尾空格；
3. 忽略大小写（中文不受影响）；
4. 空查询（或只有空格）→ 全部命中。
"""

from __future__ import annotations

from typing import Mapping


def normalize_query(q: str) -> str:
    """查询词归一化：去首尾空白 + 转小写。"""
    return (q or "").strip().lower()


def match_name(name: str, q: str) -> bool:
    """名称是否命中查询词。空查询恒为 True。"""
    nq = normalize_query(q)
    if not nq:
        return True
    return nq in (name or "").lower()


def match_app(app: Mapping, q: str) -> bool:
    """对 apps 条目做匹配（只看 name 字段）。"""
    return match_name(str(app.get("name") or ""), q)
