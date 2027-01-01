# -*- coding: utf-8 -*-
"""接口宪法 · 集中式 Pydantic 模型。

约定（详见 docs/接口宪法.md）：
- 已发布字段不得改名、不得改语义；新行为只增字段；
- 前端只依赖宪法里声明的字段；
- 请求体一律在这里定义，api.py 不各自造模型。
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


# ---------------- 鉴权 ----------------
class LoginBody(BaseModel):
    username: str
    password: str


class PasswordBody(BaseModel):
    old_password: str
    new_password: str


# ---------------- 扫描 / 目录 ----------------
class RescanBody(BaseModel):
    roots: Optional[List[str]] = None
    force: bool = True


class RootsBody(BaseModel):
    scan_roots: List[str]


class DriveRootBody(BaseModel):
    drive: str


# ---------------- 应用条目 ----------------
class AppsBody(BaseModel):
    """旧版整表覆盖（保留兼容）。"""
    apps: List[dict]


class LaunchBody(BaseModel):
    app_id: str


class OpenPathBody(BaseModel):
    """按路径打开本机目录（或定位到文件），不启动程序。"""
    path: str
    reveal: bool = False


class RelocateBody(BaseModel):
    """失效条目重新定位：path 为空时按锚点自动查找，否则绑定到指定路径。"""
    app_id: str
    path: Optional[str] = None


class ImportOneBody(BaseModel):
    """单条导入：一个 EXE 的绝对路径。"""
    exe: str
    name: Optional[str] = None
    category: Optional[str] = None


class ImportBatchBody(BaseModel):
    """批量导入：多行清单，每行 = EXE 绝对路径 或 目录；目录可选递归。"""
    lines: str
    recursive: bool = False
    name_prefix: Optional[str] = None


class AppCreateBody(BaseModel):
    """POST /api/apps —— 新建单条（显式版 import-one）。"""
    exe: str = Field(..., description="EXE 绝对路径（也允许目录，走主程序识别）")
    name: Optional[str] = None
    category: Optional[str] = None
    icon: Optional[str] = None
    enabled: bool = True
    pinned: bool = False
    favorite: bool = False
    tags: Optional[List[str]] = None


class AppPatchBody(BaseModel):
    """PATCH /api/apps/{id} —— 允许改的字段（tags 为只增扩展）。"""
    name: Optional[str] = None
    category: Optional[str] = None
    icon: Optional[str] = None
    enabled: Optional[bool] = None
    pinned: Optional[bool] = None
    favorite: Optional[bool] = None
    tags: Optional[List[str]] = None
