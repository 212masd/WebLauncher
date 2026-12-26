# WebLauncher 开机自启脚本（新增，不改动原有文件）

本文件夹是**新增**的，项目里原有的 `install_autostart.bat`、`uninstall_autostart.bat`、
`start_hidden.vbs`、`stop_server.bat`、`启动软件中心.bat` 等一律没动。

## 用法

**GitHub 下载后的新机器**：直接双击项目根目录的 `一键安装为开机自启.bat`（UAC 点「是」），
它会自动创建 `.venv`、安装 `requirements.txt`、注册 ONLOGON 任务计划并立即启动一次，无需手动准备环境。

已有的 7 个脚本（右键「以管理员身份运行」注册/卸载类）：

| 脚本 | 作用 |
|---|---|
| `1_一键注册开机自启.bat` | 注册到任务计划程序，当前用户登录时无窗口启动，并立即启动一次（**日常用这个**） |
| `2_注册为Windows服务_NSSM.bat` | 可选：注册为真正的 Windows 服务（需先把 nssm.exe 放进本文件夹） |
| `3_一键卸载.bat` | 同时移除任务计划 + 服务，不删项目文件 |
| `4_启动.bat` | 手动启动（无窗口） |
| `5_停止.bat` | 停止（含按 8765 端口兜底清进程） |
| `6_查看状态.bat` | 查任务计划 / 服务 / 端口 / 登录页 HTTP 状态 |
| `7_前台调试运行.bat` | 前台带窗口运行，看报错用 |

## 关键适配点（和参考项目 0823BDown 不同）

1. **触发器用 ONLOGON，不是 ONSTART + SYSTEM。**
   参考项目是纯后台下载服务，跑在 SYSTEM 下没问题；WebLauncher 是「网页点一下启动本机软件」，
   跑到 SYSTEM 会话里，被启动的软件你看不见也点不到。所以这里用「当前用户登录时」触发。
2. **解释器优先用项目自带虚拟环境** `.venv\Scripts\pythonw.exe`，没有才退回 PATH 里的 pythonw。
3. **入口是 `run.py`**，监听端口 `8765`，日志在 `logs\server.log`。
4. 服务名/任务名统一为 `WebLauncherServer`，不和参考项目的 `BDownScheduleCore` 冲突。

## 自检

注册后双击 `6_查看状态.bat`：任务计划显示“就绪/正在运行”、端口 8765 在监听、
`HTTP=200` 即成功。
