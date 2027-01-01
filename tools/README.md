# 🧰 tools/ · 开发期脚本导读

> **先分清两个目录**
> - `apps/` 是**线上插件**：登录后在网页里点开就用，说明见 [docs/工具箱说明.md](../docs/工具箱说明.md)。
> - `tools/` 是**开发期脚本**：自检、端到端测试、页面构建、环境诊断，只在命令行手动运行。
>   服务启动（`run.py` → FastAPI + uvicorn → `weblauncher/`）时**不会加载**这里任何文件。

## 0. 项目本体是什么（先回答“它用什么实现的”）

- **后端**：Python 3.9 + **FastAPI** + **uvicorn**，单进程、单端口（默认 8765）；
  入口 `run.py`，宿主代码在 `weblauncher/`（`main` / `api` / `auth` / `config` / `plugins` / `scanner` / `rules` / `match` / `contract`）。
- **前端**：`frontend/` 下的原生 JS + **AdminLTE 3.2.0**；`apps/app-manager` 等插件自带 Vue 3。
- **插件**：`apps/<name>/plugin.py` 暴露 FastAPI `APIRouter`，宿主挂到 `/apps/<name>/`，支持热加载。
- **`tools/` 不是运行链路的一部分**：它只是开发/验收工具，删掉也不影响服务启动。

---

## 1. 我想做什么 → 用哪个

| 场景 | 脚本 | 组 |
| --- | --- | --- |
| 环境不对、依赖缺失、端口被占 | `doctor.py` | fast |
| 看看每个脚本的参数说明 | `tools_index.py` | fast |
| 改了搜索匹配 / 分类规则 / 锚点重绑 / 路径收藏夹 | `test_match.py`、`test_rules.py`、`test_relocator.py`、`test_favorites.py` | fast |
| 改了前端 `fetch` 或后端路由 | `lint_contract.py` | fast |
| 一次跑完上面这些 | `run_checks.py` | fast |
| 新装了插件，想确认都能打开、未登录 POST 都是 401 | `selfcheck_plugins.py` | server |
| 改了登录 / 导入 / 路由兜底 | `e2e_launcher.py` | server |
| 改了单条 CRUD / 搜索镜像 / 旧接口 | `e2e_crud.py` | server |
| 改了任一 `toolbox-*` 插件 | `e2e_toolbox.py` | server |
| 改了锚点修复 / 路径导入 / 快捷方式工坊 | `new_plugins_test.py` | server |
| 上线前全量回归 | `full_function_test.py` | full |
| 想看真实浏览器里的样子 | `browser_smoke.py`、`browser_template_test.py`、`browser_explorer_test.py`、`live_editor_test.py` | browser |
| 检查手机 / 平板适配 | `mobile_audit.py` | browser |
| 批量导入软件，不想手写 JSON | `build_import.py` | 构建 |
| 重新生成 AdminLTE 版首页 / 登录页 | `build_frontend_template.py` | 构建 |

---

## 2. 脚本分组一览

### fast · 几秒完成（改完代码先跑）

| 脚本 | 做什么 | 命令 |
| --- | --- | --- |
| `doctor.py` | 只读体检：Python、四个依赖、config.json、分类规则、插件数、8765 端口、Edge、目录可写 | `.venv\Scripts\python.exe tools\doctor.py` |
| `tools_index.py` | 扫描本目录，从 docstring + argparse 生成 Markdown/JSON 索引；`--check` 做文档体检 | `.venv\Scripts\python.exe tools\tools_index.py` |
| `test_match.py` | 搜索匹配纯函数单测（`weblauncher/match.py`），并静态检查前端 `matchApp` 是否同规则 | `.venv\Scripts\python.exe tools\test_match.py -v` |
| `test_rules.py` | 分类规则单测：序号清洗、目录映射、关键词、JSON 损坏回退、mtime 热加载 | `.venv\Scripts\python.exe tools\test_rules.py -v` |
| `test_relocator.py` | 稳定锚点单测：目录移动/改名重绑、收藏保留、快捷方式识别、僵尸条目清理 | `.venv\Scripts\python.exe tools\test_relocator.py -v` |
| `test_favorites.py` | `toolbox-favorites` 插件回归：容错解析、导入去重、改名、打开目录/启动、导出恢复、401 | `.venv\Scripts\python.exe tools\test_favorites.py` |
| `fast_name_rebind.py` | 命令行版文件名快速重绑：按 EXE 名秒级索引，`--apply` 自动备份后重绑，`--unmatched` 列无候选条目 | `.venv\Scripts\python.exe tools\fast_name_rebind.py "D:\目录" [--apply]` |
| `lint_contract.py` | 扫描前端 `fetch`/`api` 路径，核对是否都在 `docs/接口宪法.md` 登记 | `.venv\Scripts\python.exe tools\lint_contract.py` |
| `run_checks.py` | 按组串行跑上面的检查，汇总通过/失败/耗时 | `.venv\Scripts\python.exe tools\run_checks.py` |

### server · 自己起临时 uvicorn（不碰 8765）

| 脚本 | 端口 | 覆盖 |
| --- | --- | --- |
| `selfcheck_plugins.py` | 8899（可传参） | 全部插件落地页、GET 路由、工具箱 POST 未登录必须 401 |
| `e2e_launcher.py` | 8897 | 登录鉴权、单条/批量导入、路由兜底、插件落地页；用临时配置副本 |
| `e2e_crud.py` | 8892 | 单条 CRUD、搜索镜像、小浣熊插件、旧接口兼容；收尾校验真 config.json 未被改 |
| `e2e_relocate.py` | 8891 | 手动扫描、收藏保留、目录改名重绑、启动前实时定位、失效与重新定位、快捷方式导入 |
| `new_plugins_test.py` | 18788 | 锚点修复中心 / 路径导入生成器 / 快捷方式工坊三插件端到端（临时配置副本，真 config.json 不变） |
| `e2e_toolbox.py` | 8898（可传参） | video / clean / move / bat / links / watch / doctor 真实请求 + 真实临时文件 |

### browser · 需要本机 Edge（路径写死为 `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`）

| 脚本 | 端口 | 说明 |
| --- | --- | --- |
| `browser_smoke.py` | 连现有 8765 + CDP 9333 | 真登录、真搜索、输入法/Esc；截图到 `docs/screenshots/<tag>_*.png` |
| `browser_template_test.py` | 18772 + CDP 9344 | 进程内起服务并注入会话 Cookie，验证 AdminLTE 模板页与原有 JS |
| `browser_explorer_test.py` | 18777 + CDP 9347 | 多窗格目录浏览器：`/api/browse` 越界防护、四窗格导航、键盘、视图切换、390px 移动端 |
| `live_editor_test.py` | 18779 + CDP 9351 | SSE 实时刷新、EXE 收藏与同步、轻代码编辑器全链路（目录树/读写/备份/搜索/回收站/安全），用临时配置副本 |
| `mobile_audit.py` | 18773 + CDP 9346 | iPhone/iPad 视口，检查横向溢出、小触控目标；输出 `mobile_report.json` |

### 构建 / 导入

| 脚本 | 写什么 | 注意 |
| --- | --- | --- |
| `build_import.py` | 可选 `-o import.json` | 只读扫描路径，生成应用管家「批量导入」可直接粘贴的 JSON |
| `build_frontend_template.py` | **覆盖** `frontend/index.html`、`frontend/login.html` | 依赖 `frontend/static/adminlte/templates/*.upstream.html`；先提交或备份再跑 |

---

## 3. 运行前提

- **用项目 venv**：`.venv\Scripts\python.exe`（Python 3.9.1）。宿主机 Python 3.12 不一定装齐 fastapi/uvicorn，server/browser 组建议统一用 venv。
- **依赖**：`fastapi`、`uvicorn[standard]`、`pydantic`、`Flask`（见 `requirements.txt`）。
- **Edge**：五个 browser 脚本需要本机 Edge；`doctor.py` 会告诉你路径是否存在。
- **端口**：所有自检都用临时端口（8891/8892/8897/8898/8899/18771/18772/18773/18777/18779/18788），只有 `browser_smoke.py` 需要 8765 上已经跑着服务。
- **临时数据**：e2e 脚本在 `%TEMP%\wl_*` 下建临时目录，跑完自删；`e2e_toolbox.py` 会往 `data/toolbox/` 写少量导出文件。

---

## 4. 会写盘吗？（跑之前心里有数）

| 脚本 | 写盘行为 |
| --- | --- |
| `test_match.py`、`test_rules.py`、`test_relocator.py`、`test_favorites.py`、`lint_contract.py`、`tools_index.py`、`doctor.py`、`run_checks.py` | 不写业务文件（`tools_index.py --write` 除外；这几个单测只写临时目录，并自动备份/恢复 `data/toolbox/` 状态） |
| `selfcheck_plugins.py`、`e2e_launcher.py`、`e2e_crud.py`、`e2e_relocate.py` | 临时目录 / 临时配置副本；不碰真 `config.json` |
| `e2e_toolbox.py` | 临时测试文件 + `data/toolbox/` 下的导出/状态；自检规则会清掉 |
| `full_function_test.py` | **会临时修改真 `config.json`**（先备份、`finally` 恢复）；中途强杀有残留风险 |
| `browser_*.py`、`mobile_audit.py` | 只写 `docs/screenshots/` |
| `build_import.py` | 只有加 `-o` 才写文件 |
| `build_frontend_template.py` | **覆盖** `frontend/index.html`、`frontend/login.html` |

> `full_function_test.py` 如果被 Ctrl+C 打断，先看 `%TEMP%\wl_test_*\config.json`，必要时手工恢复；或者直接 `git diff config.json` 确认。

---

## 5. 推荐流程

```bat
:: 1) 改完代码，先跑快的
.venv\Scripts\python.exe tools\run_checks.py

:: 2) 改了插件 / 路由，再跑 server 组
.venv\Scripts\python.exe tools\run_checks.py --group server

:: 3) 改了页面样式，跑 browser 组
.venv\Scripts\python.exe tools\run_checks.py --group browser

:: 4) 上线前全量
.venv\Scripts\python.exe tools\run_checks.py --group all
```

`run_checks.py --list` 可看全部检查项；`--only rules,contract` 只跑指定项；`--verbose` 实时看子脚本日志。

---

## 6. 已知问题（当前基线）

- `test_match.py::test_static_version_bumped` 仍断言 `app.js?v=4` / `app.css?v=4`，
  而 `frontend/index.html` 已是 `app.js?v=5`。这是**断言没同步**，不是搜索匹配逻辑错误；
  在修好之前，`run_checks.py` 的 fast 组会显示 1 项失败（脚本会打印「已知问题」提示）。
- `apps/app/` 是历史嵌套应用目录，不是插件；`doctor.py` 不会把它算作缺 `plugin.py`。

---

## 7. 本次新增的三个脚本

| 脚本 | 为什么加 | 常用命令 |
| --- | --- | --- |
| `tools_index.py` | 脚本一多，参数容易忘；直接从源码生成索引，避免文档和代码脱节 | `--check` 做体检，`--json` 给别的工具用 |
| `doctor.py` | 出问题先排除环境：解释器、依赖、配置、端口、Edge 一次看完 | `--json` 便于贴日志 |
| `run_checks.py` | 十几个脚本逐个敲太麻烦；按组串行跑并汇总，失败时只打印尾部日志 | `--group server`、`--only`、`--list` |

---

## 8. 相关文档

- [使用说明.md](../使用说明.md) — 普通用户怎么用
- [docs/工具箱说明.md](../docs/工具箱说明.md) — 七个（及后续）工具箱插件
- [docs/接口宪法.md](../docs/接口宪法.md) — 前端/后端接口契约
- [说明-测试与自检.md](说明-测试与自检.md) — 每个自检脚本的细节
- [说明-浏览器与构建.md](说明-浏览器与构建.md) — 浏览器实测与构建脚本的细节
