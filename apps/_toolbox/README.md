# 🧰 apps/_toolbox · 工具箱公共内核（开发说明）

以 `_` 开头的目录**不会**被插件网关当作插件加载（见 `weblauncher/plugins.py` 的扫描规则），
这里只放 `toolbox-*` 系列插件共用的安全底座。

## 为什么要这一层

1. **登录态**：网关 `/apps/*` 只校验"来源是局域网"，不校验登录。而工具箱里的删文件、搬目录是危险操作，必须再校验一次登录 —— 统一用 `tb.require_session(request)`。
2. **路径闸**：`tb.check_target()` 拒绝盘符根、`C:\Windows`、`Program Files`、`ProgramData`、本程序目录等，避免一次误操作把系统或程序本体搞坏。
3. **预览-确认**：破坏性操作一律 `preview → token → apply`，token 由计划内容哈希而来（`tb.make_token`），计划被改就失效。
4. **可撤销**：删除默认进 `data/toolbox/_trash`（`tb.trash_move`），搬家记反向日志，都有撤销入口。
5. **审计**：所有写操作落 `data/toolbox/audit.jsonl`，前端可查。

## 目录约定

```
D:\WebLauncher\
├── apps\
│   ├── _toolbox\          ← 本目录：公共内核，不是插件
│   │   ├── __init__.py
│   │   └── core.py
│   ├── _shared\           ← 子进程托管适配层 + run_guarded.py（端口收编）
│   └── toolbox-*\         ← 各工具箱插件（plugin.py + static/index.html）
└── data\toolbox\          ← 运行时数据（自动创建，已被 .gitignore 忽略）
    ├── _trash\            回收站（含 index.json）
    ├── audit.jsonl        审计日志
    ├── reports\           导出的清单/CSV/Markdown
    └── *.json             各插件自己的状态库
```

## 插件里怎么用

```python
from __future__ import annotations
import sys
from pathlib import Path

_APPS = Path(__file__).resolve().parents[1]
if not (_APPS / "_toolbox").is_dir():          # 在暂存目录里自检时的回退
    _APPS = Path(r"D:\WebLauncher\apps")
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from _toolbox import core as tb

META = {"title": "…", "description": "…", "version": "1.0.0",
        "group": "toolbox", "icon": "🧰"}

def create_router():
    from fastapi import APIRouter, Request
    r = APIRouter()

    @r.post("/preview")                       # 实际地址：/apps/<name>/api/preview
    async def preview(request: Request, body: dict):
        tb.require_session(request)           # 写操作必须验登录
        ...
```

路由**不要**写 `/api` 前缀：网关把 `/apps/<name>/api/x` 映射到 router 的 `/x`。

## 常用 API 速查

| 函数 | 作用 |
| --- | --- |
| `tb.require_session(request)` | 未登录抛 401 |
| `tb.check_target(p, must_exist=True)` | 路径合法性 + 系统目录拦截，返回 `(Path, 错误串)` |
| `tb.is_dangerous(p)` / `tb.is_inside(p, parent)` | 高危目录判断 / 包含关系 |
| `tb.walk_files(root, exts, max_files, time_budget)` | 带预算遍历，返回 `(files, dirs, stats)` |
| `tb.Store("name")` | `data/toolbox/name.json` 原子读写 |
| `tb.JobRunner("plugin")` | 后台作业：`submit(kind, fn)` / `get(id)` / `cancel(id)` / `list()` |
| `tb.make_token(plugin, plan)` / `tb.verify_token(...)` | 计划令牌 |
| `tb.trash_move / trash_restore / trash_purge / trash_list` | 回收站四件套 |
| `tb.audit(plugin, action, **payload)` / `tb.audit_tail(n)` | 审计 |
| `tb.tcp_listeners()` | 监听端口 + 进程名（netstat 解析） |
| `tb.human_size / parse_exts / read_text_smart / run_cmd` | 杂项 |
