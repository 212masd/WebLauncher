/* cdn.js · CDN 兜底加载器
   首选 jsDelivr（按需求指定）；若不可达（国内网络常见），自动依次切换到
   国内可达镜像，仍为 CDN 引用，不落地任何文件。
   全部失败时置标记：CSS 失败 → 加 wl-no-bs 降级类；JS 失败 → __wlJsFail。 */
(function () {
  "use strict";

  var CANDIDATES = {
    "bs-css": [
      "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css",
      "https://cdn.bootcdn.net/ajax/libs/twitter-bootstrap/5.3.3/css/bootstrap.min.css",
      "https://cdn.staticfile.net/bootstrap/5.3.3/css/bootstrap.min.css"
    ],
    "bs-icons": [
      "https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/bootstrap-icons.min.css",
      "https://cdn.bootcdn.net/ajax/libs/bootstrap-icons/1.11.3/font/bootstrap-icons.min.css",
      "https://cdn.staticfile.net/bootstrap-icons/1.11.3/font/bootstrap-icons.min.css"
    ],
    "bs-js": [
      "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js",
      "https://cdn.bootcdn.net/ajax/libs/twitter-bootstrap/5.3.3/js/bootstrap.bundle.min.js",
      "https://cdn.staticfile.net/bootstrap/5.3.3/js/bootstrap.bundle.min.js"
    ]
  };

  window.wlCdnRetry = function (el) {
    var key = el.getAttribute("data-wl-cdn");
    var list = CANDIDATES[key] || [];
    var idx = parseInt(el.getAttribute("data-wl-cdn-idx") || "0", 10) + 1;
    if (idx < list.length) {
      el.setAttribute("data-wl-cdn-idx", String(idx));
      if (el.tagName === "LINK") { el.href = list[idx]; } else { el.src = list[idx]; }
      return;
    }
    // 所有候选都失败
    if (key === "bs-css") {
      window.__wlCssFail = true;
      document.documentElement.classList.add("wl-no-bs");
    } else if (key === "bs-js") {
      window.__wlJsFail = true;
    } else if (key === "bs-icons") {
      window.__wlIconFail = true;
    }
  };
})();
