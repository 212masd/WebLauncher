# ranger-toolbox · 小浣熊工作工具库只读桥接

把既有客户端工具库 `D:\WebLauncher\小浣熊工作\` 作为**只读工具库**接进 WebLauncher WebUI。
后端只做 `sys.path` 插入 + `import wl_client`，**不复制、不改写、不 fallback 到副本**；
`小浣熊工作\` 下所有原文件保持原样。

## 文件

| 文件 | 说明 |
| --- | --- |
| `plugin.py` | 插件后端：`META` + `create_router()`，只读引用 `wl_client`，优雅降级 |
| `static/index.html` | 单文件前端（内联 CSS/JS，深色玻璃拟态，无外链 CDN，相对路径 `api/xxx`） |

## 路由（router 内不带 `/api` 前缀，网关映射到 `/apps/ranger-toolbox/api/...`）

| 方法 | 路径 | 鉴权 | 说明 |
| --- | --- | --- | --- |
| GET | `/status` | 只读 | wl_client 可用性、模块路径、版本与能力清单 |
| GET | `/ping` | 只读 | 探活 + 往返延迟（毫秒），单次超时 2.5s；不可达给原因 |
| GET | `/apps-count` | 只读 | 条目数 + 前 N 条名称/分类预览 + 可用字段清单 |
| POST | `/launch` | **需登录** | 按名称/分类批量启动；默认 dry-run，二次确认硬闸后才真启动 |
| GET | `/monitor` | 只读 | 服务快照：探活/延迟/条目数/会话信息 + 本机监听端口 |

### `POST /launch` 请求体

```json
{"mode": "name", "value": "AoCII", "dry_run": true, "confirm": ""}
```

- `mode`：`name`（按名称/ID，走 wl_client.resolve_app 三级匹配）或 `category`（按分类，仅启用条目）。
- `dry_run`：缺省/`true` → 只回命中清单，**零副作用**。
- `dry_run=false` 且 `confirm` 精确等于字符串 `确认启动` 才真启动；否则硬闸拒绝、零副作用。

### 响应示例（dry-run）

```json
{
  "ok": true, "degraded": false, "dry_run": true,
  "mode": "category", "value": "下载工具", "plan_count": 9,
  "plan": [{"id": "qbittorrent", "name": "qBittorrent", "category": "下载工具",
            "kind": "exe", "enabled": true, "source": "分类"}]
}
```

### 响应示例（拒绝路径）

```json
{
  "ok": false, "degraded": false, "rejected": true,
  "mode": "name", "value": "AoCII", "plan_count": 1,
  "error": "二次确认未通过：confirm 必须精确输入「确认启动」，已拒绝启动，零副作用"
}
```

### 降级响应（import 失败 / 依赖缺失）

```json
{"ok": false, "degraded": true, "reason": "ModuleNotFoundError: No module named 'wl_client'"}
```

插件仍可加载、落地页正常打开；不抛 500、不吐栈。

## 鉴权与审计

- 写接口（真启动）经 `tb.require_session(request)` 校验登录态，未登录返回 401。
- 所有动作（`launch_dry_run` / `launch_rejected` / `launch_resolve_error` /
  `launch_executed`）经 `tb.audit` 落 `data/toolbox/audit.jsonl`。

## 凭据与连接

- 目标地址：环境变量 `WL_URL` 优先；否则 `http://127.0.0.1:<config.port>`（默认 8765）。
- 凭据只从环境变量 `WL_USER` / `WL_PASS` 读取，不落盘；未配置时只读接口（`/api/me`、
  `/api/apps`）仍可匿名访问，真启动会在服务端 401 上被结构化返回。

## 约束（已遵守）

- 仅标准库；Python 3.9 兼容（`from __future__ import annotations`，无 3.10+ 语法）。
- 不调用 wl_client 的写/删类危险方法：`rescan` / `set_scan_roots` / `add_scan_root` /
  `update_apps` / `change_password` / `open_folder` 均不调用。
- 不起常驻监听端口、不起常驻子进程；不改 `config.json`、`apps/_toolbox/**`、
  `frontend/**`、`weblauncher/**`。
