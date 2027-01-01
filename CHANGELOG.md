# WebLauncher 更新日志

> 软件召唤阵 · 局域网 Web 软件启动中心
> 最近核对：2027-01-01

## 当前版本速览

| 维度 | 状态 |
|---|---|
| 功能/界面代号 | **v8**（轻量统一前端重构；功能层面延续 v6 双维度分类） |
| 插件规模 | 41 个已注册插件（v6 新增 `toolbox-nameindex`、`toolbox-filegen`） |
| 自检结果 | `run_checks.py --group fast` **7/7 通过**；插件自检 41/41 通过（本轮重构后） |

---

## v8（2027-01-01，前端轻量统一重构）

### 视觉与结构
- **全新设计系统**（`wl-ui.css` 全量重写，45 KB → 34 KB）：单蓝色主色 + 中性灰表面，扁平卡片，深浅双主题仅换 CSS 令牌；字号收敛为 11/12/13/15 档；去掉全部装饰渐变、♡/眉题装饰字与玻璃质感。
- **零 `backdrop-filter`**：卡片、KPI、面板、四窗格、侧栏、顶栏共 10 类元素的模糊层全部移除（滚动卡顿的最大根因）；同时删掉 `body::before` 全屏光晕、`.content` 平滑滚动与 60px 悬停大阴影。
- **Hero + KPI 大区合并为一条统计栏**（`.statline`）：首屏直达筛选与软件卡片；重复出现 3 次的「收录软件」计数只保留一处。
- 403/404 错误页去除 Bootstrap CDN 外链，改用本站统一样式（无外网也能正常渲染）。

### 性能（app.js 全量重构，994 → 约 900 行但渲染路径大幅缩短）
- 搜索输入 **180ms 防抖**，且只重绘卡片网格——不再每次按键重建目录树 / 标签条 / 分类条 / 统计。
- 卡片、目录树、标签条全部改**事件委托**：268 张卡片的 2000+ 个 onclick 闭包 → 每容器 1 个 listener。
- 筛选+排序结果按 `(搜索词, 分类, 目录, 标签, 收藏, 数据版本)` **签名缓存**，重复渲染零计算。
- 网格**分批渲染**：每批 120 条 +「显示更多」增量加载；删掉「渲染后联动刷新 explorer」的跨视图全量重建。
- `explorer.js`：浏览缓存加 **LRU 上限（80 条）**，详情面板改为纯色图标位；与 `app.js` 共享 `WLUtil` 工具（去重 `esc`/`$`）。
- 删除 3 个未被引用的死 CSS：`app.css`、`explorer.css`、`wl-adminlte.css`。

### 修复与收尾
- `tools/test_match.py` 静态版本断言从 `wl-adminlte.css` 更新为 `wl-ui.css`（修复 v6 遗留失败）。
- `fast_name_rebind.py` 登记进 `tools/README.md`（修复 v6 遗留「工具文档体检」失败）。
- `plugin-categories.js` 补 `toolbox-filegen` → 「文件与磁盘」映射，注释更正为 41 个插件。
- 验证：fast 自检 7/7、插件自检 41/41、JS 语法全过、87 个 JS 引用 DOM ID 与 HTML 全对齐、本地起服冒烟（页面/静态资源/API/404）全部 200。

---

## v6（2026-12-27，已随 `0890c4f` 基线快照入库）

### 双维度分类体系（目录 × 功能标签）
- 新增 `weblauncher/taxonomy.py`：以扫描根 / 盘符为顶层构建真实目录树与计数；按用途标签推断软件属性（显式 `app.tags` 优先，未设置时仅依据显示名、主程序名、末级目录名、第一层子目录名与标准分类推断，避免扫描根路径污染标签）。
- 新增只读接口 `GET /api/taxonomy`，返回 `dirs`、`roots`、`tags`、`tag_defs`。
- `/api/apps` 的每条 app 只增 `tags[]`、`tags_manual`、`dir_group`、`dir_label`，不改动既有字段语义；`POST /api/apps`、`PATCH /api/apps/{id}` 支持 `tags`（传空数组恢复自动推断）；`scanner.py` 的 `_USER_FIELDS` 增加 `tags` 以免重扫丢失。
- `docs/接口宪法.md` 追加 2026-12-27「只增」变更记录。

### 前端 v6 外壳
- 新增 `frontend/static/wl-shell.js`（主题切换、侧栏开合、视图路由）与 `frontend/static/wl-ui.css`（45 KB 全新样式）。
- 重写 `frontend/index.html`、`frontend/login.html` 与 `frontend/static/app.js`：侧栏含「软件召唤阵 / 按目录分类 / 按作用标签 / 四窗格目录浏览 / 插件应用」视图；主页提供目录维度可展开树、功能标签多选叠加筛选、标签编辑器、插件搜索与统计卡片；支持日间/夜间主题并持久化到 `localStorage`。
- 保留原四窗格目录浏览的全部 DOM ID 与既有交互。
- `frontend/static/plugin-categories.js` 将 `toolbox-nameindex` 归入「应用与入口」，注释更新为「40 个插件」（实际已注册 41 个，注释与映射待同步）。

### 新插件与工具
- `apps/toolbox-nameindex/`（含 `nameindex_core.py`）：文件名快速索引重绑。从 `config.json` 提取已绑定软件的 EXE/LNK/目录名，只扫描用户指定的单个目录，命中同名文件生成高置信重绑计划，确认后逐条调用宿主 `/api/relocate`，不直接写配置、不常驻后台。
- `tools/fast_name_rebind.py`：上述能力的命令行版，支持 `--apply`（自动备份后写回）、`--unmatched`、`--save-index` / `--use-index`、`--json`。
- `apps/toolbox-filegen/`：批量文件生成器，支持数字列表/区间、内置与自定义后缀、`{n}` 内容模板、路径记忆与预览；当前版本依赖本机外部脚本 `D:\下载\01\filegen.py` 与 BDown 站点配置路径。

---

## 2026-12-26（已提交 `c40f7c6`、`efcc0f5`）

- 目录浏览 EXE 详情增强：同时显示磁盘原始文件名、显示名（可就地改名并持久化）、完整路径；新增 `POST /api/open-path`，未导入 EXE 也能在资源管理器打开所在目录并选中文件，不启动程序。
- 修复 `app.js` 未把 `launch` / `openFolder` / `openEdit` 挂载到 `window` 导致目录浏览按钮报错的问题。
- 新增 `apps/toolbox-favorites`（路径收藏夹）：容错粘贴 360 文件管理器等来源的任意绝对路径，预览/导入去重、别名、失效标记、打开目录/启动、JSON 导出与恢复；配套 `tools/test_favorites.py` 接入 fast 自检。
- 补齐 `toolbox-importer`、`toolbox-relink`、`toolbox-shortcuts` 三个原生插件与 `weblauncher/anchor.py` 稳定锚点模块。
- 开机自启便携化：新增 `一键安装为开机自启.bat`（自动建 venv、装依赖、注册 ONLOGON 无窗口任务），清除 `start_hidden.vbs` / `install_autostart.bat` 的硬编码路径；新增 `一键推送到GitHub.bat`。
- `.gitignore` 忽略 `config_backups/`（含密码哈希与个人软件清单）与 `pvz-hybrid-analysis/`。

## 2026-12-22（已提交 `c0d49e1`、`af4756f`、`390d7ab`）

- 新增 20 个原生工具箱插件；插件中心分类导航与 AdminLTE 移动端适配。
- 新增 `doctor.py`、`run_checks.py`、`tools_index.py` 与工具文档体系。

## 2026-12-19（已提交 `7bb3b7a`）

- 新增「应用管家」「日志分析台」插件、AdminLTE 模板改版、六份技术文档与导入格式工具。

## v2.3（2026-12-18，已提交 `aad86c2` 等）

- 搜索按名称 + IME + 纯函数一致（计数 v4）；分类规则 JSON 化并清洗第一层目录。
- 单条 EXE/批量清单/目录导入与 CRUD、编辑浮层；`ranger-toolbox` 只读接入。
- 建立《接口宪法》、`contract.py` 与 `lint_contract.py`，文档瘦身与 legacy 存档。

## 初始版本（2026-12-16 ~ 12-17）

- `a6ded8d` Initial release：FastAPI 单端口 8765 + 原生前端的局域网软件启动器。

---

## 提交前评估（2027-01-01，v8 重构时复核）

| 优先级 | 事项 | 状态 |
|---|---|---|
| ~~高~~ | `test_match.py` 版本断言失败 | ✅ 已修复（断言改为 `wl-ui.css`） |
| ~~高~~ | `fast_name_rebind.py` 未登记文档 | ✅ 已修复（写入 `tools/README.md`，体检 7/7 通过） |
| ~~中~~ | 插件分类注释与映射不一致 | ✅ 已修复（补 `toolbox-filegen` 映射） |
| 中 | `toolbox-filegen/plugin.py` 硬编码个人绝对路径 | ⏳ 待处理：`D:\下载\01\filegen.py`、BDown 站点配置路径仍为本机依赖，推 GitHub 后他人不可用 |
| 低 | 无 Git tag | 建议 v8 入库时打 `v8.0.0` 标签 |

**建议的提交拆分**（全部验证通过后再推送）：
1. `feat(v6): 目录 × 标签双维度分类与 GET /api/taxonomy` — 后端 + 接口宪法 + 单测
2. `feat(v6): 前端新外壳、深浅主题与双维度筛选` — 前端 + 更新 `test_match.py` 版本断言
3. `feat(toolbox): 新增 nameindex 与 filegen 插件及 CLI 工具` — 插件 + `tools/README.md` + 分类映射

推送前确认 `config.json`、`config_backups/`、`data/` 仍被 `.gitignore` 排除。
