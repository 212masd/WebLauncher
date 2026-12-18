# 小浣熊工作 · 交付说明

> 这是「软件召唤阵 WebLauncher」（`D:\WebLauncher`）的配套工具目录，由商汤小浣熊于 2026-12-18 交付。
> **约束遵守**：除本 `小浣熊工作/` 目录外，未对 `D:\WebLauncher` 做任何增、删、改、移动（核验方式见文末）。

## 1. 这是什么

基于对 WebLauncher **新版 FastAPI 服务**（`weblauncher/api.py`，v2.0 重构版）12 个 REST 接口的只读分析，开发的一组**零第三方依赖**（纯 Python 标准库）实用工具：

| 文件 | 类型 | 用途 |
| --- | --- | --- |
| `wl_client.py` | 核心库 | `WebLauncherClient`：12 个接口的完整客户端封装 + 名称解析/过滤/探活 + 401 自动重登 + 结构化异常。可直接 `import` 复用 |
| `wl_cli.py` | 命令行 | `ping/me/login/logout/apps/launch/open/rescan/roots/drives` 十个子命令 |
| `wl_batch_launch.py` | 命令行 | 批量启动器：按清单/名称/分类批量启动，**默认 dry-run，`--yes` 才真正执行** |
| `monitor.py` | 命令行 | 多目标服务监控：探活/延迟/条目数/可选登录核验，`--watch` 循环，`--state-file` 供面板读取 |
| `接口分析.md` | 文档 | 项目结构、模块职责、12 个接口契约、数据模型、安全模型，以及给重构方的问题反馈 |
| `开发日志.md` | 文档 | 开发过程遇到的全部问题、挫折与处理（任务点名要求） |
| `_qa/test_wl_client.py` | QA | 48 项端到端断言（真实服务端代码 + 内存桩配置 + 127.0.0.1 隔离实例） |

## 2. 快速上手

工具只依赖 Python 标准库（3.8+），把本目录加入 `PYTHONPATH` 或直接在本目录内运行即可：

```bash
cd D:\WebLauncher\小浣熊工作

# 方式一：环境变量（密码不落盘）
set WL_URL=http://192.168.1.3:8765
set WL_USER=admin
set WL_PASS=你的密码

python wl_cli.py ping                 # 探活 + 延迟
python wl_cli.py apps                 # 列出全部软件
python wl_cli.py apps --category 开发办公
python wl_cli.py launch vscode --dry-run   # 先看会启动什么
python wl_cli.py launch vscode             # 真正启动
python wl_cli.py open vscode               # 打开所在文件夹
python wl_cli.py rescan                    # 重新扫描
python wl_cli.py drives --add G:           # 把 G 盘加入扫描根

python wl_batch_launch.py --items "VS Code,PotPlayer"     # 预览（dry-run）
python wl_batch_launch.py --items "VS Code,PotPlayer" --yes

python monitor.py --targets http://127.0.0.1:8765 http://192.168.1.3:8765

# 方式二：作为库使用
python -c "from wl_client import WebLauncherClient; \
c=WebLauncherClient('http://192.168.1.3:8765','admin','你的密码'); \
print([a['name'] for a in c.find_apps(category='开发办公')])"
```

## 3. 设计决策

- **零第三方依赖**：服务端哲学是"轻量"，客户端也只用 `urllib` + `http.cookiejar`，不引入 requests；
- **凭据不落盘**：密码只从 `--password` / 环境变量 `WL_PASS` / 交互输入读取，不写入任何文件；
- **401 自动重登**：服务端会话存内存（auth.py:17），重启即全员掉线；客户端默认收到 401 自动用已存凭据重登一次再重试（`--no-auto-relogin` 可关）；
- **批量启动默认 dry-run**：批量拉起程序是高危操作，必须显式 `--yes`；
- **名称解析安全**：`resolve_app` 按 id 精确 → 名称精确 → 子串三级匹配，歧义时报错并列出候选，绝不"猜一个就启动"。

## 4. 已知问题与规避（详见《接口分析.md》§6 与《开发日志.md》）

| 问题 | 影响 | 规避 |
| --- | --- | --- |
| 服务端 `main.py:55-59` 的 404 处理 bug（本次分析期间已由重构方修复；旧版表现） | 旧版下 `launch(未知app_id)` 返回 500 而非 404 | 工具全部走"先解析名称"路径，两种服务端版本下都能得到干净错误；已记录完整时间线 |
| `GET /api/apps` 无需登录 | 局域网内可匿名枚举软件清单 | 客户端按现状使用；已建议服务端加 `require_auth` |
| 服务端会话存内存 | 重启后所有客户端掉线 | 客户端 401 自动重登已适配 |
| 旧版 `server.py` API 与新版不兼容 | 若服务跑的是旧版，工具报 404/异常 | 工具仅面向新版；请确认服务以 `run.py` 运行 |
| 服务端处于活跃重构中（移动靶） | 接口行为可能随重构变化 | QA 对不稳定点做了双状态断言；契约以《接口分析.md》§4 为准并注明观察日期 |

## 5. 运行 QA

```bash
cd D:\WebLauncher\小浣熊工作
python _qa\test_wl_client.py
```

- 需要 Python 环境装有 `fastapi` + `uvicorn`（QA 会加载真实服务端代码起隔离实例；本次已装入托管运行时，与项目 `.venv` 无关）；
- 全程不读写真实 `config.json`、不真启动任何程序（Popen/os.startfile 打桩）、不占用 8765 端口；
- 退出码 0 = 全部通过（最近一次运行：**PASS=48，FAIL=0**）。

## 6. 只读承诺的核验方式

```bash
git -C D:\WebLauncher status --porcelain
```

实测（2026-12-18）：输出中的 `M` 条目（`weblauncher/main.py`、`frontend/*` 等）与 `tools/e2e_launcher.py`、`重构与测试报告.md` 等未跟踪项是**重构方的在途工作**（仓库工作区本就处于重构中）；小浣熊产生的唯一变化是新增 `小浣熊工作/` 目录，未改动任何既有文件。

## 7. 待用户确认

- 工作子目录名 `小浣熊工作` 来自指令的可推断默认值（原指令在"该目录为"处截断），如需改名请直接说明，整体重命名即可。
