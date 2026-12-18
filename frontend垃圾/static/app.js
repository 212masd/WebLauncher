/* app.js · WebLauncher 前端逻辑（原生 JS，Bootstrap 5.3 增强） */
(function () {
  "use strict";

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var hasBS = function () { return !!window.bootstrap; };

  var state = {
    apps: [],
    cats: [],
    emoji: {},
    gradient: {},
    cat: "全部",
    q: "",
    loading: false,
    loadError: ""
  };

  /* ---------------- 基础工具 ---------------- */
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function debounce(fn, ms) {
    var t = null;
    return function () {
      var args = arguments, self = this;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(self, args); }, ms);
    };
  }

  /* ---------------- Toast ---------------- */
  function toast(msg, type) {
    var area = $("#toast-area");
    if (!area) { return; }
    type = type || "primary";
    var iconMap = {
      success: "bi-check-circle", danger: "bi-exclamation-triangle",
      warning: "bi-exclamation-circle", primary: "bi-info-circle"
    };
    if (hasBS() && window.bootstrap.Toast) {
      var wrap = document.createElement("div");
      wrap.className = "toast align-items-center text-bg-" + type + " border-0";
      wrap.setAttribute("role", "alert");
      wrap.innerHTML =
        '<div class="d-flex">' +
        '<div class="toast-body"><i class="bi ' + (iconMap[type] || "bi-info-circle") + ' me-2"></i>' +
        esc(msg) + "</div>" +
        '<button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="关闭"></button>' +
        "</div>";
      area.appendChild(wrap);
      var t = new window.bootstrap.Toast(wrap, { delay: 2800 });
      wrap.addEventListener("hidden.bs.toast", function () { wrap.remove(); });
      t.show();
      return;
    }
    // 兜底：无 Bootstrap 时用简单提示条
    var fb = document.createElement("div");
    fb.className = "alert alert-" + type + " shadow-sm py-2 px-3 mb-0 small";
    fb.textContent = msg;
    area.appendChild(fb);
    setTimeout(function () { fb.remove(); }, 2800);
  }

  /* ---------------- API ---------------- */
  function api(path, body) {
    var opts = { method: body ? "POST" : "GET", headers: {} };
    if (body) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) {
          var err = new Error((data && data.detail) || ("请求失败（" + res.status + "）"));
          err.status = res.status;
          throw err;
        }
        return data;
      });
    });
  }

  /* ---------------- 状态渲染 ---------------- */
  function showLoading() {
    var grid = $("#grid");
    grid.innerHTML = "";
    var frag = document.createDocumentFragment();
    for (var i = 0; i < 8; i++) {
      var sk = document.createElement("div");
      sk.className = "skeleton";
      sk.innerHTML =
        '<div class="sk-icon"></div>' +
        '<div class="sk-line" style="width:70%"></div>' +
        '<div class="sk-line short"></div>' +
        '<div class="sk-line" style="height:2.1rem;margin-top:1rem"></div>';
      frag.appendChild(sk);
    }
    grid.appendChild(frag);
    $("#empty").classList.add("d-none");
    $("#error-state").classList.add("d-none");
  }

  function showError(title, detail) {
    $("#grid").innerHTML = "";
    $("#empty").classList.add("d-none");
    var box = $("#error-state");
    box.classList.remove("d-none");
    $("#error-title").textContent = title || "加载失败";
    $("#error-detail").textContent = detail || "";
  }

  function filtered() {
    var q = state.q;
    return state.apps.filter(function (a) {
      if (a.enabled === false) { return false; }
      if (state.cat !== "全部" && a.category !== state.cat) { return false; }
      if (!q) { return true; }
      return (String(a.name || "") + " " + String(a.dir || "")).toLowerCase().indexOf(q) !== -1;
    });
  }

  function renderCats() {
    var bar = $("#cat-bar");
    bar.innerHTML = "";
    state.cats.forEach(function (c) {
      var count = c === "全部" ? state.apps.length
        : state.apps.filter(function (a) { return a.category === c; }).length;
      if (c !== "全部" && count === 0) { return; }
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cat-chip" + (c === state.cat ? " active" : "");
      btn.setAttribute("aria-pressed", c === state.cat ? "true" : "false");
      btn.innerHTML = (state.emoji[c] ? state.emoji[c] + " " : "") + esc(c) +
        (count ? ' <span class="badge rounded-pill text-bg-light text-dark">' + count + "</span>" : "");
      btn.addEventListener("click", function () {
        state.cat = c;
        // 只切换状态类，不重建胶囊（保留滚动位置与焦点）
        Array.prototype.forEach.call(bar.children, function (node) {
          var on = node.dataset.cat === c;
          node.classList.toggle("active", on);
          node.setAttribute("aria-pressed", on ? "true" : "false");
        });
        renderGrid();
      });
      btn.dataset.cat = c;
      bar.appendChild(btn);
    });
  }

  function cardEl(a) {
    var grad = state.gradient[a.category] || state.gradient["其他"] || "linear-gradient(135deg,#6366f1,#22d3ee)";
    var icon = state.emoji[a.category] || "✨";
    var fileName = a.exe ? String(a.exe).split("\\").pop() : "📁 文件夹";
    var card = document.createElement("div");
    card.className = "app-card";
    card.dataset.id = a.id;
    card.innerHTML =
      '<div class="app-strip" style="background:' + grad + '"></div>' +
      '<div class="p-3 d-flex flex-column h-100 position-relative">' +
        '<div class="d-flex align-items-start gap-2">' +
          '<div class="app-icon">' + esc(icon) + "</div>" +
          '<div class="min-w-0 flex-grow-1">' +
            '<div class="app-name text-truncate" title="' + esc(a.name) + '">' + esc(a.name) + "</div>" +
            '<div class="app-path text-secondary text-truncate" title="' + esc(a.dir || "") + '">' +
              esc(fileName) + "</div>" +
          "</div>" +
          '<div class="dropdown flex-shrink-0">' +
            '<button class="app-menu-btn" type="button" data-bs-toggle="dropdown" aria-expanded="false" aria-label="更多操作">' +
              '<i class="bi bi-three-dots-vertical"></i></button>' +
            '<ul class="dropdown-menu dropdown-menu-end">' +
              '<li><button class="dropdown-item" type="button" data-act="folder">' +
                '<i class="bi bi-folder2-open me-2"></i>打开所在文件夹</button></li>' +
            "</ul>" +
          "</div>" +
        "</div>" +
        '<div class="mt-auto pt-3">' +
          '<button class="btn btn-primary w-100" type="button" data-act="launch">' +
            '<i class="bi bi-play-fill me-1"></i>启动</button>' +
        "</div>" +
      "</div>";

    var launchBtn = $('[data-act="launch"]', card);
    var folderBtn = $('[data-act="folder"]', card);

    launchBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      doLaunch(a, launchBtn);
    });
    folderBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      doOpenFolder(a, folderBtn);
    });
    card.addEventListener("click", function () { doLaunch(a, launchBtn); });
    return card;
  }

  function renderGrid() {
    var grid = $("#grid");
    grid.innerHTML = "";
    var list = filtered();
    var empty = $("#empty");
    if (!list.length) {
      empty.classList.remove("d-none");
      var msg = empty.querySelector("p");
      if (msg) {
        msg.textContent = state.q || state.cat !== "全部"
          ? "没有匹配「" + (state.q || state.cat) + "」的应用，试试更换关键词或分类。"
          : "还没有应用，请到「管理 → 重新扫描」扫描软件目录。";
      }
      return;
    }
    empty.classList.add("d-none");
    var frag = document.createDocumentFragment();
    list.forEach(function (a) { frag.appendChild(cardEl(a)); });
    grid.appendChild(frag);
  }

  function render() {
    renderCats();
    renderGrid();
  }

  /* ---------------- 动作 ---------------- */
  function setBusy(btn, busy, text) {
    if (!btn) { return; }
    if (busy) {
      btn.dataset.orig = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status" aria-hidden="true"></span>' +
        esc(text || "处理中…");
    } else {
      btn.disabled = false;
      if (btn.dataset.orig) { btn.innerHTML = btn.dataset.orig; }
    }
  }

  function doLaunch(a, btn) {
    setBusy(btn, true, "启动中…");
    api("/api/launch", { app_id: a.id }).then(function (r) {
      toast(r.message || ("已启动「" + a.name + "」"), "success");
    }).catch(function (e) {
      toast(e.message || "启动失败", "danger");
    }).finally(function () {
      setBusy(btn, false);
    });
  }

  function doOpenFolder(a, btn) {
    setBusy(btn, true, "打开中…");
    api("/api/open-folder", { app_id: a.id }).then(function (r) {
      toast(r.message || "已打开所在文件夹", "success");
    }).catch(function (e) {
      toast(e.message || "打开失败", "danger");
    }).finally(function () {
      setBusy(btn, false);
    });
  }

  /* ---------------- 数据加载 ---------------- */
  function load(silent) {
    if (state.loading) { return Promise.resolve(); }
    state.loading = true;
    if (!silent) { showLoading(); }
    return api("/api/apps").then(function (data) {
      state.apps = data.apps || [];
      state.cats = data.categories || [];
      state.emoji = data.category_emoji || {};
      state.gradient = data.category_gradient || {};
      state.loadError = "";
      if (state.cats.indexOf(state.cat) === -1) { state.cat = "全部"; }
      render();
      renderDriveBanner(data.new_drives || []);
    }).catch(function (e) {
      state.loadError = e.message || "网络错误";
      if (e.status === 401) {
        showError("会话已过期", "请重新登录后继续使用。");
      } else {
        showError("加载失败", e.message || "无法连接服务，请确认服务仍在运行。");
      }
    }).finally(function () {
      state.loading = false;
    });
  }

  function renderDriveBanner(drives) {
    var banner = $("#drive-banner");
    banner.innerHTML = "";
    if (!drives.length) {
      banner.classList.add("d-none");
      return;
    }
    banner.classList.remove("d-none");
    banner.appendChild(Object.assign(document.createElement("span"), {
      className: "me-1",
      innerHTML: '<i class="bi bi-device-hdd me-1"></i><strong>检测到新盘符：</strong>'
    }));
    drives.forEach(function (d) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-sm btn-outline-dark";
      btn.innerHTML = '<i class="bi bi-plus-lg me-1"></i>' + esc(d.drive) +
        '（' + esc(d.type || "磁盘") + (d.free_gb ? "，剩余 " + esc(d.free_gb) + " GB" : "") + "）";
      btn.addEventListener("click", function () {
        setBusy(btn, true, "加入中…");
        api("/api/drives/add-root", { drive: d.drive }).then(function () {
          toast("已把 " + d.drive + " 加入扫描目录，请点「重新扫描」", "success");
          banner.classList.add("d-none");
          openDrawer();
        }).catch(function (e) {
          toast(e.message || "加入失败", "danger");
        }).finally(function () {
          setBusy(btn, false);
        });
      });
      banner.appendChild(btn);
    });
  }

  /* ---------------- 管理抽屉 ---------------- */
  var drawerData = null;

  function openDrawer() {
    if (hasBS() && window.bootstrap.Offcanvas) {
      var oc = window.bootstrap.Offcanvas.getOrCreateInstance($("#drawer"));
      oc.show();
    } else {
      $("#drawer").classList.add("show");
      $("#drawer").style.visibility = "visible";
    }
    refreshDrawer();
  }

  function refreshDrawer() {
    api("/api/apps").then(function (data) {
      drawerData = data;
      renderRoots(data);
      renderEditList(data);
    }).catch(function (e) {
      toast("管理数据加载失败：" + (e.message || ""), "danger");
    });
    renderPlugins();
  }

  function renderRoots(data) {
    var ul = $("#roots-list");
    ul.innerHTML = "";
    (data.per_root || []).forEach(function (r) {
      var li = document.createElement("li");
      li.className = "wl-list-item";
      li.innerHTML =
        '<i class="bi bi-folder2 ' + (r.exists ? "text-warning" : "text-danger") + '"></i>' +
        '<span class="path" title="' + esc(r.root) + '">' + esc(r.root) +
        (r.exists ? "" : "（不存在）") + "</span>" +
        '<span class="badge text-bg-secondary">' + (r.count || 0) + "</span>";
      var del = document.createElement("button");
      del.type = "button";
      del.className = "btn btn-sm btn-outline-danger";
      del.innerHTML = '<i class="bi bi-trash3"></i>';
      del.title = "移除该扫描目录";
      del.addEventListener("click", function () {
        var roots = (data.scan_roots || []).filter(function (x) { return x !== r.root; });
        if (!roots.length) { toast("至少保留一个扫描目录", "warning"); return; }
        setBusy(del, true, "");
        api("/api/scan-roots", { scan_roots: roots }).then(function () {
          toast("已移除，重新扫描后生效", "success");
          return load(true);
        }).then(function () {
          refreshDrawer();
        }).catch(function (e) {
          toast(e.message || "移除失败", "danger");
          setBusy(del, false);
        });
      });
      li.appendChild(del);
      ul.appendChild(li);
    });

    var nd = $("#new-drives");
    nd.innerHTML = "";
    (data.new_drives || []).forEach(function (d) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "btn btn-sm btn-outline-warning";
      b.innerHTML = '<i class="bi bi-plus-lg me-1"></i>' + esc(d.drive) + "（" + esc(d.type || "磁盘") + "）";
      b.addEventListener("click", function () {
        setBusy(b, true, "加入中…");
        api("/api/drives/add-root", { drive: d.drive }).then(function () {
          toast("已加入扫描目录", "success");
          return load(true);
        }).then(function () {
          refreshDrawer();
        }).catch(function (e) {
          toast(e.message || "加入失败", "danger");
          setBusy(b, false);
        });
      });
      nd.appendChild(b);
    });
  }

  function renderPlugins() {
    var ul = $("#plugin-list");
    ul.innerHTML = '<li class="wl-list-item"><span class="path text-secondary">加载中…</span></li>';
    api("/apps").then(function (list) {
      ul.innerHTML = "";
      if (!list.length) {
        ul.innerHTML = '<li class="wl-list-item"><span class="path text-secondary">暂无插件</span></li>';
        return;
      }
      list.forEach(function (p) {
        var li = document.createElement("li");
        li.className = "wl-list-item";
        li.innerHTML =
          '<i class="bi bi-puzzle ' + (p.error ? "text-danger" : "text-info") + '"></i>' +
          '<span class="path">' +
            '<a class="link-body-emphasis text-decoration-none" href="/apps/' + encodeURIComponent(p.name) + '/" target="_blank" rel="noopener">' +
              esc(p.title || p.name) + "</a>" +
            (p.error ? ' <span class="badge text-bg-danger">加载失败</span>' : "") +
            (p.description ? '<br><span class="text-secondary" style="font-size:.75rem">' + esc(p.description) + "</span>" : "") +
          "</span>";
        ul.appendChild(li);
      });
    }).catch(function (e) {
      ul.innerHTML = '<li class="wl-list-item"><span class="path text-danger">插件列表加载失败：' + esc(e.message) + "</span></li>";
    });
  }

  function renderEditList(data) {
    var ul = $("#edit-list");
    ul.innerHTML = "";
    (state.apps || []).forEach(function (a) {
      var li = document.createElement("li");
      li.className = "wl-edit-row";
      var name = document.createElement("input");
      name.className = "form-control form-control-sm";
      name.value = a.name || "";
      name.setAttribute("aria-label", "应用名称");
      var cat = document.createElement("select");
      cat.className = "form-select form-select-sm";
      cat.setAttribute("aria-label", "分类");
      state.cats.filter(function (c) { return c !== "全部"; }).forEach(function (c) {
        var o = document.createElement("option");
        o.value = c;
        o.textContent = (state.emoji[c] ? state.emoji[c] + " " : "") + c;
        if (c === a.category) { o.selected = true; }
        cat.appendChild(o);
      });
      name.addEventListener("input", function () { a.name = name.value; });
      cat.addEventListener("change", function () { a.category = cat.value; });
      li.appendChild(name);
      li.appendChild(cat);
      ul.appendChild(li);
    });
    if (!(state.apps || []).length) {
      ul.innerHTML = '<li class="wl-list-item"><span class="path text-secondary">暂无应用条目</span></li>';
    }
  }

  /* ---------------- 事件绑定 ---------------- */
  function bind() {
    // 搜索（防抖 + 清空）
    var search = $("#search");
    var clearBtn = $("#btn-clear-search");
    var onSearch = debounce(function () {
      state.q = search.value.trim().toLowerCase();
      clearBtn.classList.toggle("d-none", !search.value);
      renderGrid();
    }, 200);
    search.addEventListener("input", onSearch);
    clearBtn.addEventListener("click", function () {
      search.value = "";
      state.q = "";
      clearBtn.classList.add("d-none");
      renderGrid();
      search.focus();
    });

    $("#btn-empty-reset").addEventListener("click", function () {
      state.cat = "全部";
      state.q = "";
      search.value = "";
      clearBtn.classList.add("d-none");
      render();
    });

    $("#btn-retry").addEventListener("click", function () { load(); });

    $("#btn-admin").addEventListener("click", function (e) {
      if (hasBS()) { return; }  // Bootstrap 自行处理 offcanvas
      e.preventDefault();
      openDrawer();
    });
    // Bootstrap 打开抽屉时刷新管理数据
    var drawerEl = $("#drawer");
    drawerEl.addEventListener("show.bs.offcanvas", function () {
      refreshDrawer();
    });
    $("#btn-close-drawer").addEventListener("click", function () {
      if (hasBS()) { return; }
      $("#drawer").classList.remove("show");
    });

    $("#btn-logout").addEventListener("click", function () {
      api("/api/logout", {}).catch(function () {}).then(function () {
        location.href = "/login";
      });
    });

    $("#menu-change-pwd").addEventListener("click", function () {
      $("#pwd-error").classList.add("d-none");
      $("#old-pwd").value = "";
      $("#new-pwd").value = "";
      if (hasBS() && window.bootstrap.Modal) {
        window.bootstrap.Modal.getOrCreateInstance($("#passwordModal")).show();
      } else {
        $("#passwordModal").classList.add("show");
        $("#passwordModal").style.display = "block";
      }
    });

    // 密码可见性切换
    $$(".wl-eye").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var input = document.getElementById(btn.dataset.target);
        if (!input) { return; }
        var show = input.type === "password";
        input.type = show ? "text" : "password";
        btn.innerHTML = '<i class="bi ' + (show ? "bi-eye-slash" : "bi-eye") + '"></i>';
      });
    });

    $("#pwd-form").addEventListener("submit", function (e) {
      e.preventDefault();
      var errBox = $("#pwd-error");
      var btn = $("#btn-change-pwd");
      errBox.classList.add("d-none");
      setBusy(btn, true, "保存中…");
      api("/api/change-password", {
        old_password: $("#old-pwd").value,
        new_password: $("#new-pwd").value
      }).then(function (r) {
        toast(r.message || "密码已修改", "success");
        if (hasBS() && window.bootstrap.Modal) {
          window.bootstrap.Modal.getOrCreateInstance($("#passwordModal")).hide();
        }
        $("#old-pwd").value = "";
        $("#new-pwd").value = "";
      }).catch(function (err) {
        errBox.textContent = err.message || "修改失败";
        errBox.classList.remove("d-none");
      }).finally(function () {
        setBusy(btn, false);
      });
    });

    // 重新扫描
    $("#btn-rescan").addEventListener("click", function () {
      var btn = $("#btn-rescan");
      setBusy(btn, true, "正在扫描（按目录分批，带时间预算）…");
      api("/api/rescan", { force: true }).then(function (r) {
        toast("扫描完成，共 " + r.count + " 个应用", "success");
        return load(true);
      }).then(function () {
        refreshDrawer();
      }).catch(function (e) {
        toast(e.message || "扫描失败", "danger");
      }).finally(function () {
        setBusy(btn, false);
      });
    });

    // 添加扫描目录
    $("#btn-add-root").addEventListener("click", function () {
      var input = $("#new-root");
      var v = input.value.trim();
      if (!v) { toast("请输入目录路径", "warning"); return; }
      var btn = $("#btn-add-root");
      setBusy(btn, true, "添加中…");
      api("/api/apps").then(function (d) {
        var roots = (d.scan_roots || []).slice();
        if (roots.indexOf(v) === -1) { roots.push(v); }
        return api("/api/scan-roots", { scan_roots: roots });
      }).then(function () {
        input.value = "";
        toast("已添加，请点「重新扫描」", "success");
        return load(true);
      }).then(function () {
        refreshDrawer();
      }).catch(function (e) {
        toast(e.message || "添加失败", "danger");
      }).finally(function () {
        setBusy(btn, false);
      });
    });

    // 重新加载插件
    $("#btn-reload-plugins").addEventListener("click", function () {
      var btn = $("#btn-reload-plugins");
      setBusy(btn, true, "重载中…");
      api("/apps/reload", {}).then(function (r) {
        toast("已重新加载插件（" + r.count + " 个）", "success");
        renderPlugins();
      }).catch(function (e) {
        toast(e.message || "重载失败", "danger");
      }).finally(function () {
        setBusy(btn, false);
      });
    });

    // 保存条目
    $("#btn-save-apps").addEventListener("click", function () {
      var btn = $("#btn-save-apps");
      setBusy(btn, true, "保存中…");
      api("/api/update-apps", { apps: state.apps }).then(function () {
        toast("条目已保存", "success");
        return load(true);
      }).then(function () {
        refreshDrawer();
      }).catch(function (e) {
        toast(e.message || "保存失败", "danger");
      }).finally(function () {
        setBusy(btn, false);
      });
    });

    // 深色模式
    var themeBtn = $("#btn-theme");
    themeBtn.addEventListener("click", function () {
      var cur = document.documentElement.getAttribute("data-bs-theme") === "dark" ? "light" : "dark";
      if (window.wlSetTheme) { window.wlSetTheme(cur); }
      syncThemeIcon();
    });
    syncThemeIcon();
  }

  function syncThemeIcon() {
    var dark = document.documentElement.getAttribute("data-bs-theme") === "dark";
    var icon = $("#theme-icon");
    if (icon) { icon.className = "bi " + (dark ? "bi-sun" : "bi-moon-stars"); }
    var btn = $("#btn-theme");
    if (btn) { btn.title = dark ? "切换到浅色模式" : "切换到深色模式"; }
  }

  /* ---------------- 图标字体保护 ---------------- */
  function guardIcons() {
    if (!document.fonts || !document.fonts.check) { return; }
    document.fonts.ready.then(function () {
      try {
        if (!document.fonts.check('16px "bootstrap-icons"')) {
          document.documentElement.classList.add("wl-no-icons");
        }
      } catch (e) { /* 忽略 */ }
    });
  }

  /* ---------------- 启动 ---------------- */
  function boot() {
    guardIcons();
    // Bootstrap 加载状态标记（CSS 兜底选择器依赖）
    if (hasBS()) { document.documentElement.setAttribute("data-wl-bs", "1"); }
    if (window.__wlCssFail || window.__wlJsFail) {
      var warn = document.createElement("div");
      warn.className = "wl-cdn-warn";
      warn.textContent = "样式资源加载失败（CDN 不可达），界面已降级为简洁模式，功能不受影响。";
      document.body.appendChild(warn);
    }

    bind();
    api("/api/me").then(function (me) {
      if (me && me.username) { $("#me-username").textContent = me.username; }
    }).catch(function () { /* 忽略：列表接口会给出真实错误 */ });
    load();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
