/* theme.js · 深色模式初始化（在 head 中同步执行，避免闪白）
   规则：localStorage 记忆优先，首次进入跟随系统 prefers-color-scheme */
(function () {
  "use strict";
  var KEY = "wl-theme";
  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) { saved = null; }
  var theme = saved;
  if (theme !== "dark" && theme !== "light") {
    var mql = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    theme = mql && mql.matches ? "dark" : "light";
  }
  document.documentElement.setAttribute("data-bs-theme", theme);
  document.documentElement.setAttribute("data-wl-theme", theme);
  window.wlSetTheme = function (next) {
    document.documentElement.setAttribute("data-bs-theme", next);
    document.documentElement.setAttribute("data-wl-theme", next);
    try { localStorage.setItem(KEY, next); } catch (e) { /* 忽略隐私模式限制 */ }
  };
})();
