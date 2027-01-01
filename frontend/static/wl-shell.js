/* WebLauncher · v6 外壳交互（日间/夜间主题 + 侧栏 + 视图路由） */
(function () {
  "use strict";
  const $ = s => document.querySelector(s);
  const THEME_KEY = "wl_theme";
  const VIEW_KEY = "wl_shell_view";

  /* ---------- 主题：夜间 / 日间 ---------- */
  function applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    try { localStorage.setItem(THEME_KEY, t); } catch (e) { /* ignore */ }
    const btn = $("#btn-theme");
    if (btn) {
      btn.textContent = t === "light" ? "🌙" : "☀";
      btn.title = t === "light" ? "切换到夜间模式" : "切换到日间模式";
    }
  }
  function initTheme() {
    let saved = "dark";
    try { saved = localStorage.getItem(THEME_KEY) || "dark"; } catch (e) { /* ignore */ }
    applyTheme(saved);
    const btn = $("#btn-theme");
    if (btn) btn.onclick = () => applyTheme(document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light");
  }
  window.WLTheme = { apply: applyTheme, get: () => document.documentElement.getAttribute("data-theme") };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initTheme);
  else initTheme();

  /* ---------- 主页外壳（无 #wl-sidebar 时直接返回，供登录页复用主题逻辑） ---------- */
  if (!$("#wl-sidebar")) return;

  const TITLES = {
    library:   ["软件召唤阵", "按目录与用途标签，一秒找到要打开的软件"],
    dir:       ["按目录分类", "从扫描根一路展开到真实文件夹，按位置找软件"],
    tags:      ["按作用标签", "一个软件可拥有多个用途标签，多选组合筛选"],
    explorer:  ["四窗格目录浏览", "目录树 · 子文件夹 · 应用列表 · 详情，键盘 ↑↓ Enter Backspace"],
    plugins:   ["插件应用", "工具箱与内置插件，按分类直达"]
  };
  let current = "library";

  function closeSidebar() {
    $("#wl-sidebar").classList.remove("open");
    $("#sidebar-scrim").classList.remove("show");
  }
  function openSidebar() {
    $("#wl-sidebar").classList.add("open");
    $("#sidebar-scrim").classList.add("show");
  }

  function setView(mode) {
    current = Object.prototype.hasOwnProperty.call(TITLES, mode) ? mode : "library";
    const exp = $("#explorer"), cards = $("#card-view"), plug = $("#plugin-section");
    const isPlugins = current === "plugins";
    const isExplorer = current === "explorer";
    if (exp) exp.classList.toggle("hidden", !isExplorer);
    if (cards) cards.classList.toggle("hidden", isExplorer || isPlugins);
    if (plug) plug.classList.toggle("hidden", !isPlugins);

    const be = $("#btn-view-explorer"), bc = $("#btn-view-cards");
    if (be) be.classList.toggle("active", isExplorer);
    if (bc) bc.classList.toggle("active", !isExplorer);

    document.querySelectorAll("#main-nav .nav-item[data-view]").forEach(b => {
      b.classList.toggle("active", b.dataset.view === current);
    });
    const title = TITLES[current];
    if ($("#top-title")) $("#top-title").textContent = title[0];
    if ($("#top-sub")) $("#top-sub").textContent = title[1];

    if (isExplorer && window.WLExplorer) {
      window.WLExplorer.refresh();
    } else if (isPlugins && window.applyPluginRoute) {
      window.applyPluginRoute();
    }
    try { localStorage.setItem(VIEW_KEY, current); } catch (e) { /* ignore */ }
    closeSidebar();
  }
  window.WLShell = { setView, get view() { return current; } };

  // 覆盖 explorer.js 的视图切换与 app.js 的导航高亮，避免两套状态打架
  window.addEventListener("load", () => {
    const be = $("#btn-view-explorer"), bc = $("#btn-view-cards");
    if (be) be.onclick = () => setView("explorer");
    if (bc) bc.onclick = () => setView("library");
    window.syncNavActive = function () {
      const pluginView = String(location.hash || "").startsWith("#plugins") ||
        (window.WLState && (window.WLState.pluginCat || (window.WLState.pluginQ || "").trim()));
      if (pluginView) setView("plugins");
      else document.querySelectorAll("#main-nav .nav-item[data-view]").forEach(b => {
        b.classList.toggle("active", b.dataset.view === current);
      });
    };
    let saved = "library";
    try { saved = localStorage.getItem(VIEW_KEY) || "library"; } catch (e) { /* ignore */ }
    if (saved === "explorer" || saved === "plugins") setView(saved);
    else setView("library");
  });

  function initShell() {
    const menu = $("#btn-menu"), close = $("#btn-sidebar-close"), scrim = $("#sidebar-scrim");
    if (menu) menu.onclick = () => {
      $("#wl-sidebar").classList.contains("open") ? closeSidebar() : openSidebar();
    };
    if (close) close.onclick = closeSidebar;
    if (scrim) scrim.onclick = closeSidebar;

    document.querySelectorAll("#main-nav .nav-item[data-view]").forEach(b => {
      b.onclick = () => setView(b.dataset.view);
    });
    const navPlugins = $("#nav-plugins");
    if (navPlugins) navPlugins.onclick = () => { location.hash = "#plugins"; setView("plugins"); };
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initShell);
  else initShell();
})();
