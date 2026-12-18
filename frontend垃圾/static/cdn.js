/* cdn.js · CDN 兜底加载器
   首选 jsDelivr（按需求指定）；若不可达（国内网络常见），自动依次切换到
   国内可达镜像，仍为 CDN 引用，不落地任何文件。
   全部失败时置标记：CSS 失败 → 加 wl-no-bs 降级类；JS 失败 → __wlJsFail。
   注意：<script> 元素一旦加载失败，改 src 不会重新执行，必须克隆新节点。 */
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

  function nextUrl(el, key) {
    var list = CANDIDATES[key] || [];
    var idx = parseInt(el.getAttribute("data-wl-cdn-idx") || "0", 10) + 1;
    if (idx < list.length) {
      el.setAttribute("data-wl-cdn-idx", String(idx));
      return list[idx];
    }
    return null;
  }

  function markFail(key) {
    if (key === "bs-css") {
      window.__wlCssFail = true;
      document.documentElement.classList.add("wl-no-bs");
    } else if (key === "bs-js") {
      window.__wlJsFail = true;
    } else if (key === "bs-icons") {
      window.__wlIconFail = true;
    }
  }

  window.wlCdnRetry = function (el) {
    var key = el.getAttribute("data-wl-cdn");
    var url = nextUrl(el, key);
    if (!url) {
      markFail(key);
      return;
    }
    if (el.tagName === "LINK") {
      el.href = url;                       // CSS：改 href 即重新加载
      return;
    }
    // JS：克隆新节点插入（原节点已失败，改 src 不会执行）
    var s = document.createElement("script");
    s.src = url;
    s.async = false;
    s.setAttribute("data-wl-cdn", key);
    s.setAttribute("data-wl-cdn-idx", el.getAttribute("data-wl-cdn-idx"));
    s.setAttribute("onerror", "wlCdnRetry(this)");
    s.onerror = function () { window.wlCdnRetry(s); };
    s.onload = function () {
      if (key === "bs-js" && window.bootstrap) {
        window.__wlJsFail = false;
      }
    };
    (el.parentNode || document.head).insertBefore(s, el.nextSibling);
  };
})();
