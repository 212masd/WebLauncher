# 🗂️ app-manager · 应用管家（Vue 3 + SQLite）

这是证明 WebLauncher **插件层已解耦**的样板：宿主代码一行未改，只靠 `META + create_router()` 契约就接入了 20 条新路由，并把应用的增删改查从写死的 `config.json` 迁到 SQLite。

## 目录

```
apps/app-manager/
├── plugin.py               # META + create_router()，20 条路由
├── db.py                   # SQLite 数据层：CRUD / 迁移 / 统计 / 审计
├── static/
│   ├── index.html          # Vue 3 单页应用（Options API，无构建步骤）
│   └── vendor/
│       └── vue.global.prod.js   # Vue 3.5.13 本地副本，离线可用（MIT）
└── README.md
```

访问：`http://<IP>:8765/apps/app-manager/`

## 首次使用

1. 插件随 10 秒热加载自动出现（或点管理面板「重新加载插件」）。
2. 打开页面，点右上角 **「📥 从 config.json 迁移」**：把现有 247 条应用导入 SQLite。按 id 幂等，重复点不会重复导入，也不会覆盖已修改的数据。
3. 之后所有增删改查都走 SQLite，**不再写 config.json**（config.json 仅保留服务设置，供旧前端/旧插件兼容读取）。

## 20 条路由

| 方法 | 路由（完整前缀 `/apps/app-manager/api`） | 作用 |
| --- | --- | --- |
| GET | `/env` | 环境、DB 路径、Vue 版本、迁移时间 |
| GET | `/apps` | 分页列表，支持 q/category/kind/tag/enabled/pinned/sort/order |
| GET | `/apps/{id}` | 单条查询 |
| POST | `/apps` | 新建（自动 id、标签规范化、审计） |
| PATCH | `/apps/{id}` | 局部更新（事务 + updated_at） |
| DELETE | `/apps/{id}` | 软删除 → 回收站 |
| POST | `/apps/{id}/restore` | 从回收站恢复 |
| DELETE | `/apps/{id}/purge` | 彻底删除 |
| POST | `/apps/{id}/toggle` | 切换 enabled / pinned |
| POST | `/apps/{id}/launch` | 启动并累加 play_count、记录 last_launched |
| POST | `/apps/{id}/rate` | 评分 0-5 |
| GET | `/stats` | 总数、分类分布、热门、最近更新、累计启动 |
| GET | `/categories` | 分类 + 计数 |
| GET | `/trash` | 回收站清单 |
| POST | `/migrate` | 从 config.json 幂等迁移 |
| GET | `/export?fmt=json\|csv` | 导出（CSV 带 BOM，Excel 直接打开不乱码） |
| POST | `/import` | 批量导入（`{"apps":[...]}`，≤1000 条） |
| GET | `/audit` | 操作审计，可按 action 过滤 |
| GET | `/suggest?q=` | 名称联想（革新原前端本地搜索） |

（`/env` 与 `/apps` 等只读路由无需登录；所有写操作经 `_toolbox.core.require_session` 验登录。）

## 相比原函数的革新

| 原实现（`api.py`） | 本插件 |
| --- | --- |
| `api_apps` 整表返回，只在前端过滤 | 后端分页 + 6 维筛选 + 5 种排序 |
| `api_app_create` 依赖外部传 id | 自动生成 id、时间戳、标签规范化 |
| `api_app_patch` 全表覆盖 | 局部字段事务更新 |
| `api_app_delete` 只从 JSON 移除 | 软删除 + 回收站 + 恢复 + 彻底删除 |
| 无使用统计 | play_count / last_launched / 热门榜 |
| 无审计 | 每个写动作落 audit 表 |
| 数据在单一 JSON 文件 | SQLite + 4 个索引，WAL 模式 |

## 技术选型

- **SQLite**：Python 标准库内置，零依赖；索引/事务/聚合查询正是 CRUD 需要的；比 YAML/TOML 更适合「可查询的数据」，比 PostgreSQL 更适合单端口局域网工具。
- **Vue 3 全局构建**：用官方 `vue.global.prod.js` 本地副本，Options API + in-DOM 模板，**不需要 npm / Vite / 构建步骤**，符合项目「改完刷新即可」的定位，同时获得响应式、组件化、`v-model` 表单绑定。

## 安全

沿用宿主与工具箱底座：`lan_only` 中间件 → `require_session` → 启动路径闸 `scanner.is_inside_any` → `audit` 留痕。Vue 前端不做安全判断，只负责展示与发请求。

## 自检

```bat
.venv\Scripts\python.exe apps\app-manager\db.py
.venv\Scripts\python.exe apps\app-manager\plugin.py
```
