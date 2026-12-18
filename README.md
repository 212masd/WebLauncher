# 🌸 软件召唤阵 · WebLauncher

一个跑在你自己电脑上的**局域网 Web 软件启动器**。手机、平板或同一局域网内的另一台电脑打开网页，点一下卡片，就能远程启动这台电脑上的软件。

- **零第三方依赖**：只使用 Python 标准库，无需 `pip install`
- **自动扫描**：扫描指定目录（默认 `D:\EXE`）下的程序，按分类生成卡片
- **网页管理**：分类筛选、搜索、打开所在文件夹、添加/编辑/删除条目、重新扫描
- **登录保护**：PBKDF2 密码哈希、Session Cookie、登录失败限速
- **访问控制**：仅接受私有局域网地址，启动路径白名单校验，不接受任意命令

> 详细使用说明见 [使用说明.md](使用说明.md)。

## 界面预览

| 主界面 | 登录页 |
| --- | --- |
| ![主界面](界面预览_主界面.png) | ![登录页](界面预览_登录页.png) |

## 快速开始

环境：Windows + Python 3.8 及以上（安装时勾选 **Add Python to PATH**）。

1. 克隆或下载本项目到任意目录，例如 `D:\WebLauncher`。
2. 双击 `启动软件中心.bat`；命令行下也可以运行：

   ```bash
   python server.py
   ```2026

3. 首次运行会在项目目录自动生成 `config.json`，初始账号为 `admin`，初始密码为 `Soft@2026`。
4. 浏览器打开终端显示的地址（例如 `http://192.168.1.3:8765`），登录后**请立即在网页中修改密码**。
5. 把自己的软件放到扫描目录（默认 `D:\EXE`），或在网页管理界面里修改条目。

> `config.json` 是运行时生成的私人配置，包含密码哈希与个人软件清单，已被 `.gitignore` 忽略，不会随仓库发布。`config.example.json` 仅用于说明配置字段格式，不要直接复制它来登录。

## 可选脚本

| 脚本 | 作用 |
| --- | --- |
| `① 首次设置_放行防火墙.bat` | 以管理员权限添加 TCP 8765 入站规则 |
| `启动软件中心.bat` | 前台启动，带控制台窗口，关闭窗口即停止服务 |
| `stop_server.bat` | 停止监听 8765 端口的服务进程 |
| `install_autostart.bat` | 开机后静默启动（无控制台窗口） |
| `uninstall_autostart.bat` | 取消开机自启 |

> 注意：`start_hidden.vbs` 中写有示例安装路径 `D:\WebLauncher`，如果你把项目放在别的位置，请按实际路径修改后再安装自启。

## 目录结构

```text
WebLauncher/
├── server.py                  # 服务端 + Web UI（单文件）
├── config.example.json        # 配置字段示例
├── 使用说明.md                 # 详细中文使用说明
├── 启动软件中心.bat            # 前台启动
├── start_hidden.vbs           # 静默启动（配合开机自启）
├── install_autostart.bat      # 安装开机自启
├── uninstall_autostart.bat    # 卸载开机自启
├── stop_server.bat            # 停止服务
├── ① 首次设置_放行防火墙.bat   # 添加防火墙规则
└── 界面预览_*.png              # 界面截图
```

## 安全说明

- 本工具面向**可信家庭 / 办公室局域网**，请不要把 8765 端口直接暴露到公网。
- 默认密码仅用于首次登录，使用前请务必修改；密码以 PBKDF2-HMAC-SHA256 哈希保存。
- 服务只接受 `10.x`、`172.16-31.x`、`192.168.x`、`127.x` 等私有地址访问。
- 启动路径必须经过白名单校验，网页端不接受任意系统命令。

## 许可证

[MIT](LICENSE) © 2026 212masd

---

## 🆕 v2.0 · 现代化重构（2026-12）

旧版单文件 `server.py`（标准库 + 内嵌 HTML + bat 脚本）已重构为模块化 FastAPI 应用：

```text
WebLauncher/
├── run.py                  # 新入口（替代旧 bat 逻辑）
├── requirements.txt        # fastapi + uvicorn
├── weblauncher/
│   ├── main.py             # FastAPI 应用工厂（局域网白名单中间件）
│   ├── api.py              # REST API（登录/扫描/启动/管理）
│   ├── scanner.py          # 稳健扫描器（按盘符、三重预算、结果缓存）
│   ├── plugins.py          # 插件网关（热加载）
│   ├── auth.py             # PBKDF2 + Session + 登录限速
│   └── config.py           # 原子读写配置
├── frontend/               # 现代化前端（深色玻璃拟态，原生 JS 无构建）
└── apps/                   # 🔌 插件目录：放入即自动挂载 /apps/<name>/
    ├── _插件模板/           # 复制此目录开发你的插件
    └── sample-clock/       # 示例插件
```

### 插件开发

两种插件形态（`apps/` 下新建目录即生效，约 10 秒内自动热加载）：

**1. 轻量插件** —— 复制 `apps/_插件模板/`，写 `plugin.py`（`META` + `create_router()`）和 `static/index.html`：
- API 挂载在 `/apps/<名字>/api/...`，前端页面在 `/apps/<名字>/`

**2. 子进程托管插件**（把现有独立应用挂进来，零代码修改）—— 参考 `apps/01manager/`、`apps/bbdown/`、`apps/repo-launcher/`：
- `plugin.py` 声明 `META`（含 `mount_all: True`、`group: "legacy"`）+ 应用文件路径与端口，用 `spawn.AppManager` 托管子进程
- 落地页 `/apps/<名字>/`（启动/停止按钮 + iframe 嵌入），控制接口 `ctrl/{status,start,stop}`，应用本体代理在 `/apps/<名字>/app/...`
- 适配层自动注入 fetch/XHR 路径补丁 + `<base>`，旧应用里根绝对路径的请求会自动落到代理前缀下
- 共享适配层源码在 `apps/_shared/spawn.py`（`_` 开头目录不作为插件扫描）

**3. 工具箱插件**（`apps/toolbox-*`）—— 全部**进程内**，不开监听端口、不起常驻子进程，
公共安全底座在 `apps/_toolbox/core.py`（登录态校验、路径闸、预览-令牌-执行、回收站、审计、后台作业）。
详见 [工具箱说明.md](工具箱说明.md)。

### 端口收编（v2.1）

托管型插件的子进程**只允许绑本机回环**：`apps/_shared/run_guarded.py` 在目标脚本启动前给
`socket.bind` 打补丁，把 `0.0.0.0` / `::` 的通配绑定强制改成 `127.0.0.1` / `::1`，
老应用一行代码都不用改。这样局域网里只有 `8765`（带登录）可达，子进程端口只供反向代理使用。
`/ctrl/status` 会返回 `bind: "127.0.0.1"` 与 `loopback_only: true` 以便核对。

### 稳健扫描（不狂扫）

- 按盘符/扫描根目录分批扫描，每目录受 **深度（默认 3 层）+ 目录数（500）+ 时间（2 秒）** 三重预算约束
- 跳过 `$RECYCLE.BIN`、`System Volume Information`、`node_modules` 等系统/噪音目录
- 结果按根目录 mtime 缓存，未变化时增量跳过
- 检测到新固定磁盘（如 C:、G:）时页面顶部提示，**由你点击决定**是否加入扫描，绝不自动全盘扫描

### 启动

```bash
双击 启动软件中心.bat        # 自动创建 .venv 并安装依赖
python run.py               # 或手动运行
stop_server.bat             # 停止服务

# 插件自检（改完插件先跑这两条，都在 127.0.0.1 临时端口，不占用 8765）
.venv\Scripts\python.exe tools\selfcheck_plugins.py
.venv\Scripts\python.exe tools\e2e_toolbox.py
```

旧版单文件 `server.py` 保留作参考，不再被任何脚本引用。

---

## 🧰 v2.1 · 工具箱（2026-12-18）

把 `tool-bat` 工具库的 BAT/Python 小工具收进 WebUI，做成同端口的七个原生插件：
🎬 视频库管家、👁️ 目录监视、🗑️ 批量删除管家、📦 媒体搬家、🧪 BAT 体检与修复、
🩺 系统体检（端口/启动项/PATH/磁盘）、🔗 链接工坊。

- 全部**进程内**，不开新端口、不起常驻服务；写操作统一校验登录态
- 破坏性操作统一"预览 → 令牌 → 执行"，删除进回收站可撤销，全程审计
- 与本次一起完成的**端口收编**：托管插件的老应用子进程被强制只绑 `127.0.0.1`

详细说明见 [工具箱说明.md](工具箱说明.md)。

---

## 📥 v2.2 · 应用导入 + 路由兜底 + 便携化（2026-12-18）

### 应用的两种导入方式

| 方式 | 入口 | 说明 |
|---|---|---|
| 单条 | `POST /api/import-one` `{exe, name?, category?}` | 粘贴一个 **EXE 绝对路径**即可入库；非 `.exe`→400、不存在→400、已存在→409 |
| 批量 | `POST /api/import-batch` `{lines, recursive?, name_prefix?}` | **多行清单**，每行一个 EXE 绝对路径或目录；`#` 开头为注释；≤500 行；目录默认只识别主程序，`recursive=true` 递归收录（单目录 ≤200） |
| 目录扫描 | `POST /api/scan-roots` + `POST /api/rescan` | 批量发现：把目录加入扫描根后增量重扫，带深度/目录数/时间预算 |

网页里的位置：**⚙️ 管理 → 导入应用（单条 EXE / 批量）**。导入的条目 `custom=true`，
不受重扫覆盖，且启动时不会被"必须位于扫描根内"的越界拦截挡住（自动扫描的条目仍严格受限）。

### 其他改进

- **404 兜底修正**：`/api/*`、`/apps/*` 的未知路径统一返回 JSON 404（此前在异常处理器里二次 `raise` 会导致 500 + 刷栈）
- **配置更便携**：`CONFIG_PATH` 相对项目根定位，可用环境变量 `WELLAUNCHER_CONFIG` 覆盖；新装默认扫描根改为**项目自身目录**，不写死盘符
- **新增宿主层自检** `tools/e2e_launcher.py`：登录 401/200、导入全分支、`/api/apps`、`/api/rescan`、404 兜底、12 插件落地页、`run_guarded` 改写表；使用 `%TEMP%` 配置副本，**绝不写你的 config.json**

```bash
# 三套自检（全部用临时端口，不占用 8765，可反复跑）
.venv\Scripts\python.exe tools\selfcheck_plugins.py 8899   # 12 插件 74 项
.venv\Scripts\python.exe tools\e2e_toolbox.py    8898      # 工具箱业务流 23 项
.venv\Scripts\python.exe tools\e2e_launcher.py   8897      # 宿主层 27 项
```

实测结果、端口前后对比与遗留风险见 [重构与测试报告.md](重构与测试报告.md)。
