# 🌸 软件召唤阵 · WebLauncher

跑在自己电脑上的 **局域网 Web 软件启动器**：手机/平板/另一台电脑连同一个 WiFi，打开网页点卡片，本机软件就被启动。
单进程单端口（默认 `8765`），所有插件在宿主进程内或回环反向代理里完成，不再各自占用独立端口。

![主界面](docs/screenshots/final_02_main.png)

## 快速开始

```bat
双击 启动软件中心.bat          :: 或  python run.py
```

- 本机：<http://127.0.0.1:8765> ｜ 局域网：`http://<你的LAN IP>:8765`（默认账号 `admin`，密码在管理抽屉里改）
- 首次手机打不开：双击 `① 首次设置_放行防火墙.bat` 并在 UAC 点“是”

## 目录结构（要点）

```
run.py                  入口（uvicorn 启动宿主）
weblauncher/            宿主模块：main / api / auth / config / plugins / scanner / rules / match / contract
frontend/               index.html、login.html、static/{app.js,app.css,login.js}
apps/                   插件目录：7 个 toolbox-* + ranger-toolbox + 01manager / bbdown / repo-launcher
apps/_toolbox/core.py   工具箱公共内核（鉴权、审计、回收站、JobRunner…）
apps/_shared/           端口收编（run_guarded.py）与安全 spawn（spawn.py）
config/                 分类规则 JSON（分类名/emoji/渐变/目录映射，可整目录搬走）
config.json             运行配置（含密码哈希与条目；不进版本库）
docs/                   接口宪法、工具箱说明、测试截图
tools/                  自检脚本（见下）
legacy/                 历史单文件 server.py（已弃用，仅存档）
小浣熊工作/             商汤小浣熊交付的只读客户端库（被 ranger-toolbox 只读引用，禁止改动）
```

## 文档导航

| 想看什么 | 去哪 |
|---|---|
| 怎么用、怎么改密码、手机怎么访问 | [使用说明.md](使用说明.md) |
| 七个工具箱插件怎么用、安全护栏 | [docs/工具箱说明.md](docs/工具箱说明.md) |
| 接口契约（字段冻结 / 端点 / 错误码） | [docs/接口宪法.md](docs/接口宪法.md) |
| 本轮改了什么、测试结果 | [重构与测试报告.md](重构与测试报告.md) |
| 真浏览器测试截图 | [docs/screenshots/](docs/screenshots/) |

## 自检（全部用临时端口，不占 8765）

```bat
.venv\Scripts\python.exe tools\selfcheck_plugins.py 8899   :: 插件全量 HTTP 自检
.venv\Scripts\python.exe tools\e2e_launcher.py 8897        :: 宿主层 e2e（导入/鉴权/兜底）
.venv\Scripts\python.exe tools\e2e_crud.py 8892            :: 单条 CRUD / 搜索镜像 / 小浣熊插件
.venv\Scripts\python.exe tools\test_rules.py               :: 分类规则单测
.venv\Scripts\python.exe tools\test_match.py               :: 搜索匹配单测
.venv\Scripts\python.exe tools\lint_contract.py            :: 接口宪法体检
```

## 安全说明

- 仅局域网网段可访问；登录失败限速；启动路径白名单校验（用户导入条目除外）。
- 删除类操作一律「只改 config.json，不删磁盘文件」，UI 上明示。

## 许可证

MIT，见 [LICENSE](LICENSE)。
