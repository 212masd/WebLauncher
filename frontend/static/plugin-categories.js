/* WebLauncher · 插件分类配置
 *
 * 目的：把 /apps 返回的插件清单先归类，主页面只展示分类卡片；
 * 打开某个分类后才列出该分类下的插件，避免几十上百个卡片一次性铺满页面。
 *
 * 扩展方式：
 *   1. 新插件优先在 map 里写 "插件目录名": "分类id"（最准确）；
 *   2. 未登记的插件会按 keywords 在 name/title/description 中匹配；
 *   3. 仍未命中则进入 other。
 *
 * 分类 id 会出现在 URL hash 中（#plugins/<id>），请保持简短、稳定。
 */
window.WL_PLUGIN_CATS = {
  version: 1,
  order: ["files", "data", "system", "media", "tools", "apps", "demo", "other"],
  cats: {
    files: {
      name: "文件与磁盘",
      icon: "📁",
      desc: "占用分析、重复文件、哈希校验、批量改名、备份与压缩包",
      gradient: "linear-gradient(135deg,#6366f1,#22d3ee)"
    },
    data: {
      name: "文本与数据",
      icon: "📊",
      desc: "编码转换、CSV/JSON 分析、正则、文本对比与日志",
      gradient: "linear-gradient(135deg,#0ea5e9,#6366f1)"
    },
    system: {
      name: "系统与网络",
      icon: "🛠️",
      desc: "软件清单、环境变量、网络诊断、系统体检与目录监视",
      gradient: "linear-gradient(135deg,#f59e0b,#f97316)"
    },
    media: {
      name: "媒体与整理",
      icon: "🎬",
      desc: "图片资产、视频库、按类型/日期归类搬家",
      gradient: "linear-gradient(135deg,#ec4899,#f43f5e)"
    },
    tools: {
      name: "效率与安全",
      icon: "⚡",
      desc: "Cron 解析、口令生成、便签、链接清洗与批量打开",
      gradient: "linear-gradient(135deg,#22c55e,#10b981)"
    },
    apps: {
      name: "应用与入口",
      icon: "🚀",
      desc: "应用管家、锚点修复、路径导入、快捷方式、路径收藏夹、下载调度与仓库推送",
      gradient: "linear-gradient(135deg,#8b5cf6,#d946ef)"
    },
    demo: {
      name: "示例与演示",
      icon: "🧪",
      desc: "插件模板、热加载示例与最小演示",
      gradient: "linear-gradient(135deg,#64748b,#475569)"
    },
    other: {
      name: "其他",
      icon: "✨",
      desc: "尚未归类的插件",
      gradient: "linear-gradient(135deg,#a78bfa,#f0abfc)"
    }
  },

  /* 当前 41 个插件的显式归属 */
  map: {
    "toolbox-sizes": "files",
    "toolbox-dupes": "files",
    "toolbox-hash": "files",
    "toolbox-rename": "files",
    "toolbox-names": "files",
    "toolbox-backup": "files",
    "toolbox-archive": "files",
    "toolbox-clean": "files",
    "toolbox-filegen": "files",

    "toolbox-encoding": "data",
    "toolbox-csv": "data",
    "toolbox-json": "data",
    "toolbox-regex": "data",
    "toolbox-diff": "data",
    "toolbox-codec": "data",
    "toolbox-logaudit": "data",

    "toolbox-installed": "system",
    "toolbox-env": "system",
    "toolbox-net": "system",
    "toolbox-doctor": "system",
    "toolbox-bat": "system",
    "toolbox-watch": "system",

    "toolbox-image": "media",
    "toolbox-video": "media",
    "toolbox-move": "media",

    "toolbox-cron": "tools",
    "toolbox-secret": "tools",
    "toolbox-notes": "tools",
    "toolbox-links": "tools",

    "app-manager": "apps",
    "toolbox-relink": "apps",
    "toolbox-nameindex": "apps",
    "toolbox-importer": "apps",
    "toolbox-shortcuts": "apps",
    "toolbox-favorites": "apps",
    "ranger-toolbox": "apps",
    "01manager": "apps",
    "bbdown": "apps",
    "repo-launcher": "apps",

    "demo-greet": "demo",
    "sample-clock": "demo"
  },

  /* 新插件兜底关键词：按 order 顺序匹配，命中即归类 */
  keywords: {
    files: [
      "文件", "磁盘", "目录", "占用", "重复", "哈希", "校验", "重命名", "改名",
      "备份", "压缩", "清理", "归档", "大小", "file", "disk", "hash", "backup",
      "rename", "archive", "dupe"
    ],
    data: [
      "文本", "编码", "表格", "数据", "正则", "对比", "日志", "解析", "编解码",
      "csv", "json", "regex", "diff", "log", "encode", "decode", "text"
    ],
    system: [
      "系统", "软件", "环境变量", "网络", "端口", "诊断", "体检", "监视", "注册表",
      "bat", "env", "network", "installed", "doctor", "watch", "registry"
    ],
    media: [
      "图片", "视频", "媒体", "相册", "影音", "归类", "搬家", "整理",
      "image", "video", "media", "photo"
    ],
    tools: [
      "口令", "密码", "定时", "便签", "链接", "效率", "安全", "cron", "secret",
      "password", "note", "link", "token"
    ],
    apps: [
      "应用管家", "下载", "仓库", "遥控", "启动", "桥接", "launcher", "manager",
      "download", "repo", "remote"
    ],
    demo: ["示例", "演示", "模板", "demo", "sample"]
  }
};
