/* WebLauncher · 多窗格目录浏览器（Explorer View）
 *
 * 数据源：
 *   - /api/apps   ：已有应用索引（构建虚拟目录树 / 分组 / 计数）
 *   - /api/browse ：扫描根内只读实时目录（发现尚未导入的 EXE 与空子文件夹）
 * 与卡片视图共享 state.q / state.cat / state.apps；不改动任何后端契约字段。
 */
(function () {
  "use strict";
  const U = window.WLUtil || {};
  const $ = U.$ || (s => document.querySelector(s));
  const esc = U.esc || (s => String(s == null ? "" : s).replace(/[&<>"']/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])));
  const keyOf = p => String(p || "").replace(/\//g, "\\").replace(/\\+$/, "").toLowerCase();
  const VIEW_KEY = "wl_view_mode";

  function parentOf(p) {
    const s = String(p || "").replace(/\//g, "\\").replace(/\\+$/, "");
    const i = s.lastIndexOf("\\");
    if (i < 0) return null;
    if (i === 2) return s.slice(0, 3) + "\\";
    return s.slice(0, i);
  }
  function baseName(p) {
    const s = String(p || "").replace(/\//g, "\\").replace(/\\+$/, "");
    const i = s.lastIndexOf("\\");
    return i >= 0 ? s.slice(i + 1) : s;
  }
  function segmentsOf(dir) {
    const s = String(dir || "").replace(/\//g, "\\").replace(/\\+$/, "");
    const m = s.match(/^([A-Za-z]:)/);
    if (!m) return [];
    const drive = m[1] + "\\";
    const out = [{ name: drive, path: drive }];
    const rest = s.slice(m[1].length).split("\\").filter(Boolean);
    let cur = drive;
    for (const part of rest) {
      cur = cur.replace(/\\+$/, "") + "\\" + part;
      out.push({ name: part, path: cur });
    }
    return out;
  }

  const EX = {
    view: "explorer",
    path: "",
    selected: null,
    treeVisible: true,
    treeOpen: new Set(),
    cache: new Map(),
    index: { appsByDir: new Map(), appByExe: new Map(), countByDir: new Map(), tree: new Map() },
    initialized: false,
    seq: 0,
    diskSig: "",
  };
  const CACHE_MAX = 80;   // 浏览缓存 LRU 上限，防止长时间使用内存膨胀

  function cachePut(k, v) {
    if (EX.cache.has(k)) EX.cache.delete(k);
    EX.cache.set(k, v);
    while (EX.cache.size > CACHE_MAX) {
      EX.cache.delete(EX.cache.keys().next().value);
    }
  }

  function buildIndex() {
    const idx = { appsByDir: new Map(), appByExe: new Map(), countByDir: new Map(), tree: new Map() };
    for (const a of (window.WLState ? window.WLState.apps : []) || []) {
      const dir = a.dir || "";
      const dk = keyOf(dir);
      if (!idx.appsByDir.has(dk)) idx.appsByDir.set(dk, []);
      idx.appsByDir.get(dk).push(a);
      if (a.exe) idx.appByExe.set(keyOf(a.exe), a);
      let cur = dir;
      const guard = new Set();
      while (cur && !guard.has(keyOf(cur))) {
        guard.add(keyOf(cur));
        idx.countByDir.set(keyOf(cur), (idx.countByDir.get(keyOf(cur)) || 0) + 1);
        cur = parentOf(cur);
      }
      let node = { dirs: idx.tree };
      for (const seg of segmentsOf(dir)) {
        const k = keyOf(seg.path);
        if (!node.dirs.has(k)) node.dirs.set(k, { name: seg.name, path: seg.path, dirs: new Map() });
        node = node.dirs.get(k);
      }
    }
    EX.index = idx;
  }

  function roots() {
    const st = window.WLState || {};
    return (st.scanRoots && st.scanRoots.length) ? st.scanRoots :
      Array.from(EX.index.tree.values()).map(n => n.path);
  }
  /** 选一个开箱即用的目录：扫描根中程序最多的分支，下钻到首个直接含程序的目录 */
  function defaultPath() {
    const r = roots();
    const candidates = r.length ? r : Array.from(EX.index.tree.values()).map(n => n.path);
    let best = "", bestCount = -1;
    for (const c of candidates) {
      const n = EX.index.countByDir.get(keyOf(c)) || 0;
      if (n > bestCount) { bestCount = n; best = c; }
    }
    let cur = best;
    for (let depth = 0; depth < 5 && cur; depth++) {
      if ((EX.index.appsByDir.get(keyOf(cur)) || []).length > 0) return cur;
      const node = nodeAt(cur);
      const children = node ? Array.from(node.dirs.values()) : [];
      if (!children.length) break;
      children.sort((a, b) =>
        (EX.index.countByDir.get(keyOf(b.path)) || 0) - (EX.index.countByDir.get(keyOf(a.path)) || 0));
      if (!(EX.index.countByDir.get(keyOf(children[0].path)) || 0)) break;
      cur = children[0].path;
    }
    return cur || best || "D:\\";
  }

  function diskSignature(data) {
    return JSON.stringify([(data.dirs || []).map(d => d.path), (data.exes || []).map(e => e.path)]);
  }

  async function browse(path) {
    const k = keyOf(path);
    if (EX.cache.has(k)) return EX.cache.get(k);
    try {
      const data = await window.api("/api/browse?path=" + encodeURIComponent(path));
      cachePut(k, data);
      if (path === EX.path) EX.diskSig = diskSignature(data);
      return data;
    } catch (e) {
      cachePut(k, { path, parent: parentOf(path), dirs: [], exes: [] });
      return null;
    }
  }

  /* 合成当前目录：真实磁盘子目录 ∪ 已知应用虚拟目录树 */
  function compose(path) {
    const cached = EX.cache.get(keyOf(path));
    const dirMap = new Map();
    for (const d of (cached && cached.dirs) || []) {
      dirMap.set(keyOf(d.path), { name: d.name, path: d.path, appCount: EX.index.countByDir.get(keyOf(d.path)) || 0, disk: true });
    }
    const vnode = nodeAt(path);
    if (vnode) {
      for (const child of vnode.dirs.values()) {
        const k = keyOf(child.path);
        if (!dirMap.has(k)) dirMap.set(k, { name: child.name, path: child.path, appCount: EX.index.countByDir.get(k) || 0, disk: false });
        else dirMap.get(k).appCount = EX.index.countByDir.get(k) || 0;
      }
    }
    const dirs = Array.from(dirMap.values()).sort((a, b) =>
      (b.appCount > 0) - (a.appCount > 0) || a.name.localeCompare(b.name, "zh-CN"));

    const st = window.WLState || {};
    const q = window.normalizeQ ? window.normalizeQ(st.q) : String(st.q || "").trim().toLowerCase();
    let items = [];
    if (q) {
      // 搜索态：跨目录列出所有命中的应用，方便从目录视角定位
      items = (st.apps || []).filter(a => a.enabled !== false && (!window.matchApp || window.matchApp(a, q)))
        .filter(a => !st.favOnly || !!a.favorite)
        .map(a => Object.assign({}, a, { _search: true }));
      items.sort((a, b) => (!!b.favorite - !!a.favorite) ||
        String(a.name).localeCompare(String(b.name), "zh-CN"));
    } else {
      const apps = (EX.index.appsByDir.get(keyOf(path)) || [])
        .filter(a => a.enabled !== false)
        .filter(a => st.cat === "全部" || !st.cat || a.category === st.cat)
        .filter(a => !st.favOnly || !!a.favorite);
      items = apps.map(a => Object.assign({}, a, { _imported: true }));
      if ((!st.cat || st.cat === "全部") && !st.favOnly && cached && cached.exes) {
        for (const e of cached.exes) {
          if (e.imported) continue;
          items.push({ id: "", name: e.name.replace(/\.[^.]+$/, ""), dir: path, exe: e.path,
            category: "", enabled: true, pinned: false, favorite: false, _imported: false });
        }
      }
      items.sort((a, b) => (!!b.favorite - !!a.favorite) || (!!b.pinned - !!a.pinned) ||
        String(a.name).localeCompare(String(b.name), "zh-CN"));
    }
    return { dirs, items, searching: !!q };
  }

  function nodeAt(path) {
    const segs = segmentsOf(path);
    let node = { dirs: EX.index.tree };
    for (const seg of segs) {
      const next = node.dirs.get(keyOf(seg.path));
      if (!next) return null;
      node = next;
    }
    return node;
  }

  function renderCrumb(path, data) {
    const box = $("#exp-crumb");
    if (!box) return;
    const segs = segmentsOf(path);
    let html = "";
    segs.forEach((s, i) => {
      if (i) html += '<span class="exp-sep">›</span>';
      html += `<button class="exp-crumb-btn${i === segs.length - 1 ? " current" : ""}" data-path="${esc(s.path)}">${esc(s.name)}</button>`;
    });
    if (!segs.length) html = `<span class="exp-sep">${esc(path)}</span>`;
    box.innerHTML = html;
    box.querySelectorAll("[data-path]").forEach(b => {
      b.onclick = () => navigate(b.dataset.path);
    });
    const stat = $("#exp-stat");
    if (stat) {
      const c = compose(path);
      stat.textContent = `${c.dirs.length} 个文件夹 · ${c.items.length} 个程序`;
    }
    const up = $("#exp-up");
    if (up) up.disabled = !parentOf(path);
  }

  function renderTree(path) {
    const box = $("#exp-tree");
    if (!box) return;
    const rootNodes = Array.from(EX.index.tree.values());
    if (!rootNodes.length) {
      box.innerHTML = '<div class="exp-empty">暂无扫描结果</div>';
      return;
    }
    // 自动展开当前路径的所有祖先
    let cur = path;
    while (cur) { EX.treeOpen.add(keyOf(cur)); cur = parentOf(cur); }
    const active = keyOf(path);
    function draw(node, depth) {
      const children = Array.from(node.dirs.values())
        .sort((a, b) => a.name.localeCompare(b.name, "zh-CN"));
      const k = keyOf(node.path);
      const opened = EX.treeOpen.has(k) || depth === 0;
      const isActive = k === active;
      let html = `<div class="tree-item${isActive ? " active" : ""}" style="--depth:${depth}">
        <button class="tree-caret" data-toggle="${esc(k)}" aria-label="展开或折叠">${children.length ? (opened ? "▾" : "▸") : "·"}</button>
        <button class="tree-name" data-path="${esc(node.path)}" title="${esc(node.path)}">
          <span class="tree-ico">${depth === 0 ? "💽" : "📁"}</span><span class="tree-label">${esc(node.name)}</span>
          <span class="tree-count">${EX.index.countByDir.get(k) || 0}</span>
        </button></div>`;
      if (opened && children.length && depth < 8) {
        html += '<div class="tree-children">' + children.map(c => draw(c, depth + 1)).join("") + "</div>";
      }
      return html;
    }
    box.innerHTML = rootNodes.map(n => draw(n, 0)).join("");
    box.querySelectorAll("[data-path]").forEach(b => { b.onclick = () => navigate(b.dataset.path); });
    box.querySelectorAll("[data-toggle]").forEach(b => {
      b.onclick = () => {
        const k = b.dataset.toggle;
        if (EX.treeOpen.has(k)) EX.treeOpen.delete(k); else EX.treeOpen.add(k);
        renderTree(EX.path);
      };
    });
    const activeEl = box.querySelector(".tree-item.active");
    if (activeEl && activeEl.scrollIntoView) activeEl.scrollIntoView({ block: "nearest" });
  }

  function renderDirs(dirs, path) {
    const box = $("#exp-dirs");
    const cnt = $("#exp-dir-count");
    if (cnt) cnt.textContent = dirs.length + " 个";
    if (!box) return;
    if (!dirs.length) {
      box.innerHTML = '<div class="exp-empty">此目录没有子文件夹</div>';
      return;
    }
    box.innerHTML = dirs.map(d => `
      <div class="exp-row dir-row" data-path="${esc(d.path)}" tabindex="0" title="${esc(d.path)}">
        <span class="row-ico">📁</span>
        <span class="row-main"><span class="row-name">${esc(d.name)}</span>
          <span class="row-sub">${d.appCount ? d.appCount + " 个程序" : (d.disk ? "空目录" : "")}</span></span>
        ${d.appCount ? `<span class="row-badge">${d.appCount}</span>` : ""}
        <span class="row-arrow">›</span>
      </div>`).join("");
    box.querySelectorAll(".dir-row").forEach(row => {
      row.onclick = () => navigate(row.dataset.path);
      row.ondblclick = () => navigate(row.dataset.path);
      row.onkeydown = e => { if (e.key === "Enter") navigate(row.dataset.path); };
    });
  }

  function renderItems(items, path, searching) {
    const box = $("#exp-apps");
    const cnt = $("#exp-app-count");
    if (cnt) cnt.textContent = items.length + " 项";
    if (!box) return;
    if (!items.length) {
      box.innerHTML = '<div class="exp-empty">该目录暂无程序 —— 点上方 ↖ 回到上级或切换扫描根</div>';
      return;
    }
    const st = window.WLState || {};
    const emoji = st.emoji || {};
    const activeKey = EX.selected ? keyOf(EX.selected.exe || EX.selected.path) : "";
    box.innerHTML = items.map((a, i) => {
      const unimported = a._imported === false;
      const k = keyOf(a.exe);
      const exeName = a.exe ? a.exe.split("\\").pop() : "";
      return `<div class="exp-row app-row${k === activeKey ? " selected" : ""}" data-idx="${i}"
          data-key="${esc(k)}" data-exe="${esc(a.exe || "")}" data-path="${esc(a.dir || path)}"
          data-id="${esc(a.id || "")}" data-unimported="${unimported ? "1" : "0"}" tabindex="0">
        <span class="row-ico">${unimported ? "💠" : esc(emoji[a.category] || "✨")}</span>
        <span class="row-main">
          <span class="row-name">${esc(a.name)}${a.pinned ? ' <span class="exp-pin">📌</span>' : ""}</span>
          <span class="row-sub">${esc(searching ? (a.dir || "") : (exeName || "文件夹"))}${searching && exeName ? " · " + esc(exeName) : ""}</span>
        </span>
        ${a.category ? `<span class="row-cat">${esc(a.category)}</span>` : ""}
        <span class="row-acts">
          <button class="exp-mini star${a.favorite ? " on" : ""}" data-act="fav"
            title="${a.favorite ? "取消收藏" : (unimported ? "收藏（自动导入）" : "收藏")}">${a.favorite ? "★" : "☆"}</button>
          ${unimported
            ? '<button class="exp-mini primary" data-act="import" title="加入启动列表">＋ 导入</button>'
            : '<button class="exp-mini primary" data-act="launch" title="启动">▶</button>' +
              '<button class="exp-mini" data-act="folder" title="打开文件夹">📂</button>' +
              '<button class="exp-mini" data-act="edit" title="编辑">✎</button>'}
        </span>
      </div>`;
    }).join("");
    box.querySelectorAll(".app-row").forEach(row => {
      const item = items[Number(row.dataset.idx)];
      row.onclick = e => {
        if (e.target.closest("[data-act]")) return;
        EX.selected = item;
        box.querySelectorAll(".app-row").forEach(x => x.classList.remove("selected"));
        row.classList.add("selected");
        renderDetail(item, path, items);
      };
      row.ondblclick = e => {
        if (e.target.closest("[data-act]")) return;
        if (item._imported === false) doImport(item);
        else window.launch(item);
      };
      row.onkeydown = e => { if (e.key === "Enter") { if (item._imported === false) doImport(item); else window.launch(item); } };
      const act = row.querySelector('[data-act="launch"]');
      if (act) act.onclick = e => { e.stopPropagation(); window.launch(item); };
      const fol = row.querySelector('[data-act="folder"]');
      if (fol) fol.onclick = e => { e.stopPropagation(); window.openFolder(item); };
      const ed = row.querySelector('[data-act="edit"]');
      if (ed) ed.onclick = e => { e.stopPropagation(); window.openEdit(item); };
      const imp = row.querySelector('[data-act="import"]');
      if (imp) imp.onclick = e => { e.stopPropagation(); doImport(item); };
      const fav = row.querySelector('[data-act="fav"]');
      if (fav) fav.onclick = e => { e.stopPropagation(); toggleFav(item); };
    });
  }

  async function toggleFav(item) {
    try {
      let target = item;
      if (item._imported === false) {
        try {
          const r = await window.api("/api/import-one", { exe: item.exe });
          const added = (r.added || [])[0];
          if (added) target = Object.assign({}, item, { id: added.id, _imported: true, favorite: false });
        } catch (e) {
          // 列表与磁盘短暂不一致：刷新后按 exe 路径找回已有条目
          await window.load({ quiet: true });
          const found = ((window.WLState || {}).apps || []).find(a => keyOf(a.exe) === keyOf(item.exe));
          if (!found) throw e;
          target = found;
        }
      }
      await window.api("/api/apps/" + encodeURIComponent(target.id),
        { favorite: !target.favorite }, "PATCH");
      window.toast(!target.favorite ? "⭐ 已收藏「" + target.name + "」" : "已取消收藏「" + target.name + "」");
      EX.cache.clear();
      if (window.WLState && window.WLState.apps) {
        const a = window.WLState.apps.find(x => x.id === target.id);
        if (a) a.favorite = !target.favorite;
      }
      await window.load({ quiet: true });
    } catch (e) { window.toast("❌ " + e.message); }
  }

  async function doImport(item) {
    try {
      await window.api("/api/import-one", { exe: item.exe });
      window.toast("✅ 已导入「" + item.name + "」");
      EX.cache.delete(keyOf(item.dir));
      EX.selected = null;
      await window.load();
    } catch (e) { window.toast("❌ " + e.message); }
  }

  function renderDetail(item, path, items) {
    const box = $("#exp-detail");
    if (!box) return;
    const st = window.WLState || {};
    if (!item) {
      const c = compose(path);
      const unimported = c.items.filter(x => x._imported === false).length;
      box.innerHTML = `
        <div class="detail-empty">
          <div class="detail-folder">📂</div>
          <h3>${esc(baseName(path) || path.replace(/\\+$/, ""))}</h3>
          <p class="detail-path">${esc(path)}</p>
          <div class="detail-metrics">
            <div><strong>${c.dirs.length}</strong><span>子文件夹</span></div>
            <div><strong>${c.items.length - unimported}</strong><span>已收录程序</span></div>
            <div><strong>${unimported}</strong><span>待导入 EXE</span></div>
          </div>
          <p class="detail-tip">在左侧选文件夹、中列点程序，双击即可启动；↑↓ 选择，Enter 启动，Backspace 返回上级。</p>
        </div>`;
      return;
    }
    const unimported = item._imported === false;
    const siblings = items.filter(x => x._imported !== false && x.exe && x.exe !== item.exe).length;
    box.innerHTML = `
      <div class="detail-card">
        <div class="detail-hero">
          <span>${esc((st.emoji || {})[item.category] || "🚀")}</span>
        </div>
        <h3>${esc(item.name)}${item.pinned ? " 📌" : ""}</h3>
        <div class="detail-tags">
          <span class="detail-tag">${unimported ? "💠 磁盘未导入" : (item.custom ? "✍️ 用户导入" : "🔍 扫描发现")}</span>
          ${item.stale ? '<span class="detail-tag">⚠️ 路径失效</span>' : ""}
          ${item.category ? `<span class="detail-tag">${esc(item.category)}</span>` : ""}
        </div>
        <label class="detail-label">原始文件名（磁盘）</label>
        <p class="detail-path">${esc(baseName(item.exe || item.dir || ""))}</p>
        <label class="detail-label">显示名称（改名后）</label>
        <p class="detail-path">${esc(item.name || "")}</p>
        <label class="detail-label">主程序路径</label>
        <p class="detail-path">${esc(item.exe || "（文件夹）")}</p>
        <label class="detail-label">所在目录</label>
        <p class="detail-path">${esc(item.dir || "")}</p>
        ${siblings ? `<p class="detail-tip">同目录另有 ${siblings} 个已收录程序</p>` : ""}
        <div class="detail-actions">
          ${unimported
            ? '<button class="btn primary wide" data-act="import">＋ 导入到启动列表</button>'
            : '<button class="btn primary wide" data-act="launch">🚀 启动程序</button>' +
              '<button class="btn ghost wide" data-act="rename">✎ 改名</button>' +
              '<button class="btn ghost wide" data-act="edit">✎ 编辑条目</button>' +
              (item.stale ? '<button class="btn wide" data-act="relocate">🔗 重新定位</button>' : "")}
          <button class="btn wide" data-act="folder">📂 打开所在文件夹</button>
          <button class="btn ghost wide" data-act="fav">${item.favorite ? "★ 取消收藏" : "☆ 收藏这个程序"}</button>
        </div>
      </div>`;
    const bind = (act, fn) => { const b = box.querySelector(`[data-act="${act}"]`); if (b) b.onclick = fn; };
    bind("launch", () => window.launch && window.launch(item));
    bind("folder", () => window.openPath && window.openPath(item.exe || item.dir, true));
    bind("rename", async () => {
      if (unimported) return doImport(item);
      const next = prompt("输入新的显示名称（不改动磁盘上的原文件名）：", item.name || "");
      if (next == null || !next.trim() || next.trim() === item.name) return;
      try {
        await window.api(`/api/apps/${encodeURIComponent(item.id)}`, { name: next.trim() }, "PATCH");
        item.name = next.trim();
        if (EX.selected) EX.selected.name = next.trim();
        if (window.load) await window.load({ quiet: true });
        renderDetail(item, path, items);
      } catch (e) { if (window.toast) window.toast("❌ " + e.message); }
    });
    bind("edit", () => window.openEdit && window.openEdit(item));
    bind("relocate", () => window.relocateFlow && window.relocateFlow(item, false));
    bind("import", () => doImport(item));
    bind("fav", () => toggleFav(item));
  }

  let renderSeq = 0;
  function renderPanes(path) {
    const seq = ++renderSeq;
    const data = compose(path);
    renderCrumb(path, data);
    if (EX.treeVisible) renderTree(path);
    renderDirs(data.dirs, path);
    renderItems(data.items, path, data.searching);
    if (EX.selected && !data.items.some(x => keyOf(x.exe) === keyOf(EX.selected.exe))) EX.selected = null;
    renderDetail(EX.selected, path, data.items);
    return seq;
  }

  async function navigate(path) {
    if (!path) return;
    EX.path = path;
    EX.selected = null;
    renderPanes(path);
    const seq = ++renderSeq;
    const data = await browse(path);
    if (seq === renderSeq && data) renderPanes(path);
  }

  /** 检测当前目录磁盘变化（新增/删除 EXE 或子文件夹），有变化才重绘 */
  async function checkDisk(force) {
    if (EX.view !== "explorer" || !EX.path) return false;
    try {
      const data = await window.api("/api/browse?path=" + encodeURIComponent(EX.path));
      const sig = diskSignature(data);
      if (force || sig !== EX.diskSig) {
        EX.diskSig = sig;
        cachePut(keyOf(EX.path), data);
        renderPanes(EX.path);
        return true;
      }
    } catch (e) { /* 目录暂时不可读时保持旧视图 */ }
    return false;
  }

  function setSync(label) {
    const box = $("#exp-sync");
    if (box) box.textContent = label ? "🕘 " + label : "";
  }

  function refresh(force) {
    if (EX.view !== "explorer") return;
    if (!window.WLState || !window.WLState.apps.length) return;
    if (force) EX.cache.clear();
    buildIndex();
    EX.initialized = true;
    const path = EX.path && (EX.index.countByDir.has(keyOf(EX.path)) || EX.cache.has(keyOf(EX.path)))
      ? EX.path : defaultPath();
    EX.path = path;
    renderPanes(path);
    browse(path).then(d => { if (d) renderPanes(path); });
  }

  function setView(mode) {
    EX.view = mode === "cards" ? "cards" : "explorer";
    try { localStorage.setItem(VIEW_KEY, EX.view); } catch (e) { /* ignore */ }
    const exp = $("#explorer"), cards = $("#card-view");
    if (exp) exp.classList.toggle("hidden", EX.view !== "explorer");
    if (cards) cards.classList.toggle("hidden", EX.view !== "cards");
    const be = $("#btn-view-explorer"), bc = $("#btn-view-cards");
    if (be) be.classList.toggle("active", EX.view === "explorer");
    if (bc) bc.classList.toggle("active", EX.view === "cards");
    if (EX.view === "explorer") refresh();
  }

  function bindKeyboard() {
    document.addEventListener("keydown", e => {
      if (EX.view !== "explorer") return;
      const ae = document.activeElement || {};
      const tag = (ae.tagName || "").toUpperCase();
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || ae.isContentEditable) return;
      if (!document.querySelector("#explorer").offsetParent) return;
      const rows = Array.from(document.querySelectorAll("#exp-apps .app-row"));
      const curIdx = rows.findIndex(r => r.classList.contains("selected"));
      if (e.key === "ArrowDown" && rows.length) {
        e.preventDefault();
        rows[Math.min(curIdx + 1, rows.length - 1)].click();
      } else if (e.key === "ArrowUp" && rows.length) {
        e.preventDefault();
        rows[Math.max(curIdx - 1, 0)].click();
      } else if (e.key === "Enter" && curIdx >= 0) {
        e.preventDefault();
        rows[curIdx].dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
      } else if (e.key === "Backspace" || e.key === "ArrowLeft") {
        const p = parentOf(EX.path);
        if (p) { e.preventDefault(); navigate(p); }
      }
    });
  }

  function init() {
    let saved = "explorer";
    try { saved = localStorage.getItem(VIEW_KEY) || "explorer"; } catch (e) { /* ignore */ }
    setView(saved);
    const be = $("#btn-view-explorer"), bc = $("#btn-view-cards");
    if (be) be.onclick = () => setView("explorer");
    if (bc) bc.onclick = () => setView("cards");
    const up = $("#exp-up");
    if (up) up.onclick = () => { const p = parentOf(EX.path); if (p) navigate(p); };
    const home = $("#exp-home");
    if (home) home.onclick = () => { const r = roots(); if (r.length) navigate(r[0]); };
    const toggle = $("#exp-toggle-tree");
    if (toggle) toggle.onclick = () => {
      EX.treeVisible = !EX.treeVisible;
      const pane = $("#exp-tree-pane");
      if (pane) pane.classList.toggle("hidden", !EX.treeVisible);
      toggle.classList.toggle("active", EX.treeVisible);
      if (EX.treeVisible) renderTree(EX.path);
    };
    if (toggle) toggle.classList.add("active");
    bindKeyboard();
    if (window.WLState && window.WLState.apps.length) refresh();
  }

  window.WLExplorer = {
    refresh, navigate, setView, checkDisk, setSync,
    invalidate() { EX.cache.clear(); EX.diskSig = ""; },
    get view() { return EX.view; },
    get path() { return EX.path; },
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
