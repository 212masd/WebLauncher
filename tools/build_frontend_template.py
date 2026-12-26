#!/usr/bin/env python3
"""用 AdminLTE 3.2.0 官方模板生成 WebLauncher 页面（最小改动，可重复运行）。

来源（MIT License）：
  - https://unpkg.com/admin-lte@3.2.0/starter.html
  - https://unpkg.com/admin-lte@3.2.0/pages/examples/login.html
原文保存在 frontend/static/adminlte/templates/*.upstream.html。

本脚本只做「替换/注入」：页面骨架、navbar、sidebar、content、footer、脚本区全部来自
官方模板；只有业务容器（搜索框 id、卡片网格、管理抽屉）替换成 WebLauncher 原有 DOM 契约，
保证 frontend/static/app.js 与 login.js 无需重写即可继续工作。
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
TPL = ROOT / "frontend" / "static" / "adminlte" / "templates"


def sub_once(text: str, pattern: str, repl: str, label: str) -> str:
    new, n = re.subn(pattern, repl, text, count=1, flags=re.S)
    if n != 1:
        raise SystemExit(f"[FAIL] 模板锚点未命中：{label}")
    return new


def build_index() -> None:
    t = (TPL / "starter.upstream.html").read_text(encoding="utf-8")

    t = t.replace('<html lang="en">', '<html lang="zh-CN">', 1)
    t = t.replace("<title>AdminLTE 3 | Starter</title>",
                  "<title>WebLauncher · 软件召唤阵</title>", 1)

    # 在线字体移除（离线可用），本地化 CSS
    t = sub_once(t, r"  <!-- Google Font: Source Sans Pro -->\s*<link[^>]+>\n",
                 "", "google-font")
    t = t.replace("plugins/fontawesome-free/css/all.min.css",
                  "/static/adminlte/plugins/fontawesome-free/css/all.min.css", 1)
    t = t.replace("dist/css/adminlte.min.css",
                  "/static/adminlte/css/adminlte.min.css", 1)
    t = t.replace("/static/adminlte/css/adminlte.min.css\">",
                  "/static/adminlte/css/adminlte.min.css\">\n"
                  "  <!-- WebLauncher 业务样式：仅作用于内容区，避免污染 AdminLTE -->\n"
                  "  <link rel=\"stylesheet\" href=\"/static/wl-adminlte.css?v=7\">\n"
                  "  <link rel=\"stylesheet\" href=\"/static/explorer.css?v=2\">", 1)

    navbar = '''  <nav class="main-header navbar navbar-expand navbar-white navbar-light">
    <ul class="navbar-nav">
      <li class="nav-item">
        <a class="nav-link" data-widget="pushmenu" href="#" role="button"><i class="fas fa-bars"></i></a>
      </li>
      <li class="nav-item d-none d-sm-inline-block">
        <a href="/" class="nav-link">首页</a>
      </li>
    </ul>
    <form class="form-inline ml-3" onsubmit="return false">
      <div class="input-group input-group-sm">
        <input id="search" class="form-control form-control-navbar" type="search"
               placeholder="搜索本机软件…" autocomplete="off" aria-label="搜索本机软件">
        <div class="input-group-append">
          <button class="btn btn-navbar" type="button"><i class="fas fa-search"></i></button>
        </div>
      </div>
    </form>
    <ul class="navbar-nav ml-auto">
      <li class="nav-item">
        <a class="nav-link" href="javascript:void(0)" id="btn-admin" title="管理">
          <i class="fas fa-cog"></i><span class="d-none d-sm-inline"> 管理</span></a>
      </li>
      <li class="nav-item d-none d-sm-inline-block">
        <a href="/apps/app-manager/" class="nav-link" title="应用管家（SQLite + Vue 3）">
          <i class="fas fa-th-large"></i> 应用管家</a>
      </li>
      <li class="nav-item">
        <a class="nav-link" href="javascript:void(0)" id="btn-logout" title="退出">
          <i class="fas fa-sign-out-alt"></i><span class="d-none d-sm-inline"> 退出</span></a>
      </li>
      <li class="nav-item">
        <a class="nav-link" data-widget="fullscreen" href="#" role="button"><i class="fas fa-expand-arrows-alt"></i></a>
      </li>
    </ul>
  </nav>'''
    t = sub_once(t,
                 r'  <nav class="main-header navbar navbar-expand navbar-white navbar-light">.*?  </nav>',
                 navbar, "navbar")

    sidebar = '''  <aside class="main-sidebar sidebar-dark-primary elevation-4">
    <a href="/" class="brand-link">
      <span class="brand-text font-weight-light">🌸 WebLauncher</span>
    </a>
    <div class="sidebar">
      <div class="user-panel mt-3 pb-3 mb-3 d-flex">
        <div class="info"><a href="/" class="d-block">局域网启动中心</a></div>
      </div>
      <nav class="mt-2">
        <ul class="nav nav-pills nav-sidebar flex-column" data-widget="treeview" role="menu" data-accordion="false">
          <li class="nav-item"><a href="#wl-app-root" class="nav-link active" id="nav-apps">
            <i class="nav-icon fas fa-th"></i><p>本机软件</p></a></li>
          <li class="nav-item"><a href="#plugins" class="nav-link" id="nav-plugins">
            <i class="nav-icon fas fa-puzzle-piece"></i><p>插件应用</p></a></li>
          <li class="nav-item"><a href="/apps/app-manager/" class="nav-link">
            <i class="nav-icon fas fa-database"></i><p>应用管家 <span class="right badge badge-info">新</span></p></a></li>
          <li class="nav-item"><a href="/apps/toolbox-logaudit/" class="nav-link">
            <i class="nav-icon fas fa-chart-line"></i><p>日志分析台</p></a></li>
          <li class="nav-item"><a href="/apps/toolbox-notes/" class="nav-link">
            <i class="nav-icon fas fa-code"></i><p>轻代码编辑器 <span class="right badge badge-info">新</span></p></a></li>
          <li class="nav-item"><a href="javascript:void(0)" id="nav-admin" class="nav-link">
            <i class="nav-icon fas fa-cogs"></i><p>扫描与插件管理</p></a></li>
        </ul>
        <ul id="side-plugins" class="nav nav-pills nav-sidebar flex-column" role="menu"></ul>
      </nav>
    </div>
  </aside>'''
    t = sub_once(t,
                 r'  <aside class="main-sidebar sidebar-dark-primary elevation-4">.*?  </aside>',
                 sidebar, "sidebar")

    content = '''  <!-- Content Header (Page header) -->
  <div class="content-header">
    <div class="container-fluid">
      <div class="row mb-2">
        <div class="col-sm-8">
          <h1 class="m-0">软件召唤阵 <small class="text-muted">WebLauncher · 局域网启动中心</small></h1>
        </div>
        <div class="col-sm-4 text-sm-right mt-2 mt-sm-0">
          <div class="wl-header-tools">
            <button id="btn-live" class="rt-toggle active" type="button" title="实时刷新已开启（点击暂停）">
              <span class="rt-dot"></span><span id="rt-text">实时</span></button>
            <button id="btn-manual-refresh" class="btn ghost" type="button" title="立即刷新">🔄</button>
            <div class="wl-view-switch" role="group" aria-label="视图切换">
              <button id="btn-view-explorer" class="btn" type="button" title="按目录多窗格浏览">📂 目录浏览</button>
              <button id="btn-view-cards" class="btn" type="button" title="全部应用卡片网格">▦ 卡片视图</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
  <!-- /.content-header -->

  <!-- Main content -->
  <section class="content" id="wl-app-root">
    <div class="container-fluid">
      <div id="drive-banner" class="banner hidden"></div>
      <section id="plugin-section" class="plugin-section hidden">
        <div class="plugin-head">
          <h2 class="section-title">🧩 插件应用 <span id="plugin-count" class="count"></span></h2>
          <div class="plugin-tools">
            <input id="plugin-search" class="plugin-search" type="search"
                   placeholder="搜索插件…" autocomplete="off" aria-label="搜索插件">
            <button id="plugin-back" class="btn ghost hidden" type="button">← 返回分类</button>
          </div>
        </div>
        <div id="plugin-crumb" class="plugin-crumb hidden"></div>
        <nav id="plugin-cat-bar" class="cat-bar plugin-cat-bar hidden"></nav>
        <div id="plugin-grid" class="plugin-cats"></div>
      </section>
      <section id="explorer" class="explorer hidden">
        <div class="exp-bar">
          <button id="exp-up" class="btn ghost exp-nav" type="button" title="上一级 (Backspace)">⬆</button>
          <button id="exp-home" class="btn ghost exp-nav" type="button" title="回到扫描根">🏠</button>
          <nav id="exp-crumb" class="exp-crumb" aria-label="当前目录路径"></nav>
          <div class="exp-bar-right">
            <span id="exp-stat" class="exp-stat"></span>
            <span id="exp-sync" class="exp-sync"></span>
            <button id="exp-toggle-tree" class="btn ghost exp-nav" type="button" title="显示/隐藏目录树">🌲</button>
          </div>
        </div>
        <div class="exp-panes" id="exp-panes">
          <aside class="exp-pane exp-tree" id="exp-tree-pane">
            <div class="exp-pane-head"><span>🗂️ 目录树</span><small>扫描根</small></div>
            <div class="exp-pane-body" id="exp-tree"></div>
          </aside>
          <section class="exp-pane exp-dirs">
            <div class="exp-pane-head"><span>📁 子文件夹</span><small id="exp-dir-count">0</small></div>
            <div class="exp-pane-body" id="exp-dirs"></div>
          </section>
          <section class="exp-pane exp-apps">
            <div class="exp-pane-head"><span>🚀 应用 / EXE</span><small id="exp-app-count">0</small></div>
            <div class="exp-pane-body" id="exp-apps"></div>
          </section>
          <aside class="exp-pane exp-detail">
            <div class="exp-pane-head"><span>ℹ️ 详情</span><small>快捷操作</small></div>
            <div class="exp-pane-body" id="exp-detail"></div>
          </aside>
        </div>
      </section>
      <div id="card-view">
        <h2 id="app-title" class="section-title">📦 本机软件 <span id="count" class="count"></span></h2>
        <nav id="cat-bar" class="cat-bar"></nav>
        <section id="grid" class="grid"></section>
        <p id="empty" class="empty hidden">没有匹配的应用 —— 试试「管理 → 重新扫描」</p>
      </div>
    </div>
  </section>
  <!-- /.content -->'''
    t = sub_once(t,
                 r'  <!-- Content Header \(Page header\) -->.*?  <!-- /\.content -->',
                 content, "content")

    t = sub_once(t,
                 r'  <aside class="control-sidebar control-sidebar-dark">.*?  </aside>',
                 '''  <aside class="control-sidebar control-sidebar-dark">
    <div class="p-3">
      <h5>快捷入口</h5>
      <p><a href="/apps/app-manager/" class="text-white">应用管家 · SQLite CRUD</a></p>
      <p><a href="/apps/toolbox-logaudit/" class="text-white">日志分析台 · 安全审计</a></p>
    </div>
  </aside>''', "control-sidebar")

    t = sub_once(t,
                 r'  <footer class="main-footer">.*?  </footer>',
                 '''  <footer class="main-footer">
    <div class="float-right d-none d-sm-inline">基于 AdminLTE 3.2.0 官方模板</div>
    <strong>WebLauncher · 局域网软件启动中心</strong>
  </footer>''', "footer")

    overlays = '''
<!-- WebLauncher 管理抽屉 / 编辑浮层 / 提示条（DOM 契约与 app.js 一致） -->
<aside id="drawer" class="drawer hidden">
  <div class="drawer-head"><h2>⚙️ 管理</h2><button id="btn-close-drawer" class="btn ghost">✕</button></div>
  <div class="drawer-body">
    <h3>扫描目录（按盘符稳健扫描，浅层识别主程序）</h3>
    <ul id="roots-list" class="roots-list"></ul>
    <div class="row">
      <input id="new-root" class="input" placeholder="添加目录，如 E:\\Tools">
      <button id="btn-add-root" class="btn primary">添加</button>
    </div>
    <div id="new-drives" class="new-drives"></div>
    <button id="btn-rescan" class="btn primary wide">🔄 重新扫描（手动触发，保留收藏）</button>

    <h3>导入应用（EXE / 快捷方式 / 批量）</h3>
    <p class="hint">单条：粘贴 EXE 或 .lnk / .url 快捷方式的绝对路径。批量：每行一个路径或目录；勾选递归可收录子目录内可启动文件（单目录最多 200 条）。</p>
    <div class="row">
      <input id="import-exe" class="input" placeholder="D:\\Tools\\App\\App.exe 或 .lnk">
      <button id="btn-import-one" class="btn primary">导入</button>
    </div>
    <textarea id="import-lines" class="input" rows="5"
      placeholder="每行一个路径（# 开头为注释）&#10;D:\\Tools\\A\\A.exe&#10;D:\\Games\\B"></textarea>
    <label class="hint"><input id="import-recursive" type="checkbox"> 目录行递归查找 exe / 快捷方式</label>
    <button id="btn-import-batch" class="btn primary wide">📥 批量导入</button>

    <h3>插件</h3>
    <ul id="plugin-list" class="roots-list"></ul>
    <button id="btn-reload-plugins" class="btn ghost wide">♻️ 重新加载插件</button>

    <h3>修改密码</h3>
    <input id="old-pwd" class="input" type="password" placeholder="旧密码">
    <input id="new-pwd" class="input" type="password" placeholder="新密码（≥6 位）">
    <button id="btn-change-pwd" class="btn primary wide">保存新密码</button>

    <h3>应用条目</h3>
    <p class="hint">编辑名称 / 分类，保存后生效（自定义条目不会被扫描覆盖）。</p>
    <ul id="edit-list" class="edit-list"></ul>
    <button id="btn-save-apps" class="btn primary wide">💾 保存条目修改</button>
  </div>
</aside>

<div id="wl-modal" class="wl-modal hidden">
  <div class="wl-modal-card">
    <div class="wl-modal-head">
      <h3 id="wl-modal-title">编辑应用</h3>
      <button id="wl-modal-close" class="btn ghost" title="关闭">✕</button>
    </div>
    <p id="wl-modal-sub" class="hint"></p>
    <label class="hint">名称</label>
    <input id="wl-edit-name" class="input" placeholder="显示名称">
    <label class="hint">分类</label>
    <select id="wl-edit-cat" class="input"></select>
    <label class="hint"><input id="wl-edit-enabled" type="checkbox"> 在首页显示（取消勾选＝停用）</label>
    <label class="hint"><input id="wl-edit-pinned" type="checkbox"> 置顶</label>
    <label class="hint"><input id="wl-edit-favorite" type="checkbox"> ⭐ 收藏</label>
    <p class="hint">⚠️「从列表移除」只改 config.json，不会删除磁盘上的任何文件。</p>
    <div class="row">
      <button id="wl-edit-save" class="btn primary">保存</button>
      <button id="wl-edit-del" class="btn danger">从列表移除</button>
    </div>
  </div>
</div>
<div id="toast" class="toast hidden"></div>
'''
    t = t.replace("<!-- REQUIRED SCRIPTS -->", overlays + "\n<!-- REQUIRED SCRIPTS -->", 1)

    scripts = '''<!-- jQuery -->
<script src="/static/adminlte/js/jquery.min.js"></script>
<!-- Bootstrap 4 -->
<script src="/static/adminlte/js/bootstrap.bundle.min.js"></script>
<!-- AdminLTE App -->
<script src="/static/adminlte/js/adminlte.min.js"></script>
<!-- WebLauncher 插件分类配置（先于业务逻辑加载） -->
<script src="/static/plugin-categories.js?v=1"></script>
<!-- WebLauncher 业务逻辑 -->
<script src="/static/app.js?v=10"></script>
<script src="/static/explorer.js?v=3"></script>'''
    t = sub_once(t,
                 r'<!-- jQuery -->.*?<script src="dist/js/adminlte\.min\.js"></script>',
                 scripts, "scripts")

    out = ROOT / "frontend" / "index.html"
    out.write_text(t, encoding="utf-8")
    print("generated:", out, len(t))


def build_login() -> None:
    t = (TPL / "login.upstream.html").read_text(encoding="utf-8")
    t = t.replace('<html lang="en">', '<html lang="zh-CN">', 1)
    t = t.replace("<title>AdminLTE 3 | Log in</title>",
                  "<title>登录 · WebLauncher</title>", 1)
    t = sub_once(t, r'  <!-- Google Font: Source Sans Pro -->\s*<link[^>]+>\n', "", "google-font")
    t = t.replace("../../plugins/fontawesome-free/css/all.min.css",
                  "/static/adminlte/plugins/fontawesome-free/css/all.min.css", 1)
    t = sub_once(t, r'  <!-- icheck bootstrap -->\s*<link[^>]+>\n',
                 "  <style>.hidden{display:none!important}</style>\n", "icheck")
    t = t.replace("../../dist/css/adminlte.min.css",
                  "/static/adminlte/css/adminlte.min.css", 1)
    t = t.replace('<a href="../../index2.html"><b>Admin</b>LTE</a>',
                  '<a href="/"><b>Web</b>Launcher</a>', 1)
    t = t.replace('<p class="login-box-msg">Sign in to start your session</p>',
                  '<p class="login-box-msg">🌸 软件召唤阵 · 局域网启动中心</p>', 1)
    t = t.replace('<form action="../../index3.html" method="post">',
                  '<form id="login-form" autocomplete="off">', 1)
    t = t.replace('<input type="email" class="form-control" placeholder="Email">',
                  '<input id="username" name="username" class="form-control" placeholder="用户名" required>', 1)
    t = t.replace('<span class="fas fa-envelope"></span>', '<span class="fas fa-user"></span>', 1)
    t = t.replace('<input type="password" class="form-control" placeholder="Password">',
                  '<input id="password" name="password" type="password" class="form-control" placeholder="密码" required>', 1)
    t = sub_once(t, r'        <div class="row">.*?        </div>\s*      </form>',
                 '''        <div class="row">
          <div class="col-12">
            <button type="submit" class="btn btn-primary btn-block">进入</button>
          </div>
        </div>
        <p id="login-error" class="text-danger hidden"></p>
        <p id="access-info" class="text-muted text-sm"></p>
      </form>''', "login-form")
    t = sub_once(t,
                 r'      <div class="social-auth-links text-center mb-3">.*?      <!-- /\.social-auth-links -->\s*',
                 "", "social")
    t = sub_once(t, r'\s*<p class="mb-1">.*?</p>\s*<p class="mb-0">.*?</p>\s*',
                 "\n", "login-links")
    scripts = '''<!-- jQuery -->
<script src="/static/adminlte/js/jquery.min.js"></script>
<!-- Bootstrap 4 -->
<script src="/static/adminlte/js/bootstrap.bundle.min.js"></script>
<!-- AdminLTE App -->
<script src="/static/adminlte/js/adminlte.min.js"></script>
<script src="/static/login.js?v=2"></script>'''
    t = sub_once(t,
                 r'<!-- jQuery -->.*?<script src="\.\./\.\./dist/js/adminlte\.min\.js"></script>',
                 scripts, "scripts")
    out = ROOT / "frontend" / "login.html"
    out.write_text(t, encoding="utf-8")
    print("generated:", out, len(t))


if __name__ == "__main__":
    build_index()
    build_login()
