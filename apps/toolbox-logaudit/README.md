# 📊 toolbox-logaudit · 日志分析台

参照 cPanel / Plesk / 宝塔面板的「网站日志分析」模块实现的 WebLauncher 插件。
**只读分析**：不修改、删除、移动任何日志文件。

## 能力

- 解析 nginx / Apache `combined` / `common` 与 IIS W3C 扩展日志
- 统计总行数、独立 IP、独立 URL、总流量、状态码分布、小时分布
- Top IP / Top URL / Top User-Agent 排行
- 识别 SQL 注入、目录穿越、命令执行、脚本注入、扫描器 UA（含二次 URL 编码绕过），**只标注不拦截**
- 大文件支持后台作业（`JobRunner`），前端轮询进度
- 导出 Markdown / JSON 报告到 `data/toolbox/reports/`，写操作验登录并记审计

## 安装 / 热加载

把本目录放到 `D:\WebLauncher\apps\toolbox-logaudit\` 即可。后台监视线程每 10 秒自动发现；
也可在管理面板点「♻️ 重新加载插件」，或 `POST /apps/reload`。**无需重启主程序**。

访问：`http://<本机IP>:8765/apps/toolbox-logaudit/`

## 目录约定

```
apps/toolbox-logaudit/
├── plugin.py           # META + create_router() + 纯函数 + 自检
├── static/index.html   # 单文件前端（内联 CSS/JS，无框架）
└── README.md           # 本文件
```

## 对外接口（网关把 /api 前缀剥掉后交给 router）

| 方法 | 实际地址 | 作用 | 登录 |
| --- | --- | --- | --- |
| GET | `/apps/toolbox-logaudit/api/env` | 环境信息、支持格式、上限 | 否（只读） |
| POST | `/apps/toolbox-logaudit/api/scan` | 扫描目录内日志文件 | 是 |
| POST | `/apps/toolbox-logaudit/api/analyze` | 分析指定日志，返回统计报告 | 是 |
| POST | `/apps/toolbox-logaudit/api/job` | 提交后台分析作业 | 是 |
| GET | `/apps/toolbox-logaudit/api/job/{id}` | 查询作业进度与结果 | 是 |
| GET | `/apps/toolbox-logaudit/api/jobs` | 作业列表 | 是 |
| POST | `/apps/toolbox-logaudit/api/export` | 导出 md / json 报告 | 是 |
| GET | `/apps/toolbox-logaudit/api/audit` | 本插件审计记录 | 是 |

## 主要函数

| 函数 | 作用 |
| --- | --- |
| `detect_format(line)` | 判断日志格式（combined / common / iis_w3c / unknown） |
| `parse_line(line)` | 单行 → 统一结构（ip/ts/hour/method/path/status/bytes/ua） |
| `status_bucket(status)` | 状态码归档 2xx/3xx/4xx/5xx |
| `suspicious_reason(rec)` | 可疑特征标注（解码两遍防编码绕过） |
| `analyze_lines(lines, job=None)` | 核心聚合统计，支持作业进度与取消 |
| `scan_log_files(root, exts, max_files)` | 带预算递归扫描日志文件 |
| `read_log_lines(path, max_lines)` | 智能编码读取 + 行数截断 |
| `build_markdown(report, source)` | 报告渲染 |
| `export_report(report, source, fmt)` | 原子落盘到 reports 目录 |
| `create_router()` | 组装 FastAPI 路由 |

## 安全设计

- 路径闸 `tb.check_target()`：拒绝盘符根、`C:\Windows`、Program Files、本程序目录
- 写操作 `tb.require_session(request)`：网关只验局域网，插件再验登录 Cookie
- 遍历预算 `tb.walk_files()`：深度/文件数/时间三重上限，不会卡死
- 审计 `tb.audit()`：scan / analyze / job / export 全部落 `data/toolbox/audit.jsonl`
- 只读保证：插件代码中没有任何写源日志的调用

## 自检

```bat
.venv\Scripts\python.exe apps\toolbox-logaudit\plugin.py
```

会打印格式检测、统计结果、可疑请求与 Markdown 报告预览。
