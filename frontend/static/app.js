/* WebLauncher · 主逻辑（v8 轻量重构）
 * 性能设计：
 *   - 搜索输入 180ms 防抖，且只重绘网格（不重建目录树 / 标签条）
 *   - 卡片与筛选区全部事件委托，无逐卡闭包
 *   - 筛选+排序结果按 (q,cat,dir,tags,fav,数据版本) 签名缓存
 *   - 网格分批渲染（每批 120 条，「显示更多」增量加载）
 */
(function () {
"use strict";
const $ = s => document.querySelector(s);
const el = (t, cls, html) => { const n = document.createElement(t); if (cls) n.className = cls; if (html != null) n.innerHTML = html; return n; };
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
window.WLUtil = { $, el, esc };

const state = {
  apps: [], cats: [], emoji: {}, gradient: {}, cat: "全部", q: "",
  plugins: [], pluginCat: null, pluginQ: "", scanRoots: [],
  favOnly: false, autoRefresh: true, rtEvent: null, lastSync: "",
  taxonomy: { dirs: [], roots: [], tree: [], tags: [], tag_defs: [] },
  dirPath: "", selectedTags: [], tagEditor: [], dirOpen: new Set(),
  appsRev: 0, gridLimit: 120,
};
window.WLState = state;   // 供 explorer.js / wl-shell.js 共享
try { state.autoRefresh = localStorage.getItem("wl_auto_refresh") !== "0"; } catch (e) { /* ignore */ }

async function api(path, body, method) {
  const res = await fetch(path, {
    method: method || (body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || res.statusText);
  return data;
}

function toast(msg, ms = 2600) {
  const t = $("#toast"); t.textContent = msg; t.classList.remove("hidden");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), ms);
}

function debounce(fn, ms) {
  let h = 0;
  return function () { clearTimeout(h); const args = arguments, self = this;
    h = setTimeout(() => fn.apply(self, args), ms); };
}

/* ---------- 搜索匹配（与后端 weblauncher/match.py 完全同规则） ---------- */
function normalizeQ(q) { return String(q == null ? "" : q).trim().toLowerCase(); }
function matchApp(a, q) {
  const nq = normalizeQ(q);
  if (!nq) return true;
  return String((a && a.name) || "").toLowerCase().indexOf(nq) >= 0;
}
window.normalizeQ = normalizeQ;
window.matchApp = matchApp;

/* ---------- 双维度筛选（带签名缓存） ---------- */
let filterCache = null;
function filtered() {
  const sig = JSON.stringify([normalizeQ(state.q), state.cat, state.dirPath.toLowerCase(),
    state.selectedTags, state.favOnly, state.appsRev]);
  if (filterCache && filterCache.sig === sig) return filterCache.list;
  const q = normalizeQ(state.q);
  const dir = state.dirPath.toLowerCase();
  const tags = state.selectedTags;
  const list = state.apps.filter(a => a.enabled !== false)
    .filter(a => state.cat === "全部" || a.category === state.cat)
    .filter(a => !state.favOnly || !!a.favorite)
    .filter(a => !dir || String(a.dir || "").toLowerCase().startsWith(dir) ||
                 String(a.dir_group || "").toLowerCase() === dir)
    .filter(a => !tags.length || (a.tags || []).some(t => tags.indexOf(t) >= 0))
    .filter(a => matchApp(a, q))
    .sort((a, b) => (!!b.favorite - !!a.favorite) || (!!b.pinned - !!a.pinned) ||
                    String(a.name).localeCompare(String(b.name), "zh-CN"));
  filterCache = { sig, list };
  return list;
}

/* ---------- 目录维度（可展开树，事件委托） ---------- */
function renderDirTree() {
  const box = $("#dir-tree");
  if (!box) return;
  const tree = state.taxonomy.tree || [];
  const active = state.dirPath.toLowerCase();
  if (!tree.length) { box.innerHTML = '<div class="exp-empty">暂无扫描结果</div>'; return; }
  function drawChildren(node, depth) {
    if (depth > 3) return "";
    return (node.children || []).map(ch => `
      <button type="button" class="dt-child${active === ch.path.toLowerCase() ? " active" : ""}"
              data-dir="${esc(ch.path)}" title="${esc(ch.path)}">
        <span class="dt-ico">📁</span><span class="dt-name">${esc(ch.label)}</span><span class="dt-count">${ch.count}</span>
      </button>` + (ch.children && ch.children.length ? drawChildren(ch, depth + 1) : "")).join("");
  }
  box.innerHTML = tree.map(root => {
    const k = root.path.toLowerCase();
    const open = state.dirOpen.has(k) || active.startsWith(k);
    return `<div class="dt-root">
      <button type="button" class="dt-row root-row${active === k ? " active" : ""}" data-dir="${esc(root.path)}" title="${esc(root.path)}">
        <span class="dt-caret" data-toggle="${esc(k)}">${open ? "▾" : "▸"}</span>
        <span class="dt-ico">💽</span><span class="dt-name">${esc(root.label)}</span><span class="dt-count">${root.count}</span>
      </button>
      ${open ? '<div class="dt-children">' + drawChildren(root, 1) + "</div>" : ""}
    </div>`;
  }).join("");
  box.onclick = e => {
    const tog = e.target.closest("[data-toggle]");
    if (tog) {
      const k = tog.dataset.toggle;
      if (state.dirOpen.has(k)) state.dirOpen.delete(k); else state.dirOpen.add(k);
      renderDirTree();
      return;
    }
    const b = e.target.closest("[data-dir]");
    if (b) {
      state.dirPath = state.dirPath.toLowerCase() === b.dataset.dir.toLowerCase() ? "" : b.dataset.dir;
      renderDirTree();
      renderGrid();
    }
  };
  renderSideDirs(active);
}
function renderSideDirs(active) {
  const side = $("#side-dirs");
  if (!side) return;
  side.innerHTML = (state.taxonomy.roots || []).map(r => `
    <button type="button" class="side-dir${active === r.path.toLowerCase() ? " active" : ""}"
            data-dir="${esc(r.path)}" title="${esc(r.path)}">
      <span>💽</span><span class="sd-name">${esc(r.label)}</span><span class="sd-count">${r.count}</span>
    </button>`).join("");
  side.onclick = e => {
    const b = e.target.closest("[data-dir]");
    if (!b) return;
    state.dirPath = state.dirPath.toLowerCase() === b.dataset.dir.toLowerCase() ? "" : b.dataset.dir;
    renderDirTree();
    renderGrid();
    if (window.WLShell && window.WLShell.view !== "library" && window.WLShell.view !== "dir") window.WLShell.setView("library");
  };
}

/* ---------- 标签维度（多选 OR，事件委托） ---------- */
function renderTagBar() {
  const box = $("#tag-bar");
  if (!box) return;
  const tags = state.taxonomy.tags || [];
  const meta = {};
  (state.taxonomy.tag_defs || []).forEach(d => { meta[d.name] = d; });
  box.innerHTML = tags.map(t => {
    const active = state.selectedTags.indexOf(t.name) >= 0;
    const ico = t.emoji || (meta[t.name] && meta[t.name].emoji) || "🏷";
    return `<button type="button" class="tag-chip${active ? " active" : ""}" data-tag="${esc(t.name)}">
      <span class="tag-emoji">${esc(ico)}</span><span>${esc(t.name)}</span><small>${t.count}</small>
    </button>`;
  }).join("");
  box.onclick = e => {
    const b = e.target.closest("[data-tag]");
    if (!b) return;
    const t = b.dataset.tag;
    const i = state.selectedTags.indexOf(t);
    if (i >= 0) state.selectedTags.splice(i, 1); else state.selectedTags.push(t);
    b.classList.toggle("active", state.selectedTags.indexOf(t) >= 0);
    renderGrid();
  };
  renderFilterNote();
}
function renderFilterNote() {
  const note = $("#filter-note");
  if (!note) return;
  const pills = [];
  if (state.dirPath) {
    const node = findDirNode(state.taxonomy.tree || [], state.dirPath);
    pills.push(`<span class="filter-pill">📁 ${esc(node ? node.label : state.dirPath)} <button type="button" data-clear="dir">✕</button></span>`);
  }
  state.selectedTags.forEach(t => {
    pills.push(`<span class="filter-pill">🏷 ${esc(t)} <button type="button" data-clear="tag" data-val="${esc(t)}">✕</button></span>`);
  });
  if (state.favOnly) pills.push(`<span class="filter-pill">⭐ 只看收藏 <button type="button" data-clear="fav">✕</button></span>`);
  note.innerHTML = pills.length ? "当前筛选：" + pills.join(" ") : "提示：点击左侧目录 + 上方任意功能标签，可组合定位软件";
  note.onclick = e => {
    const b = e.target.closest("[data-clear]");
    if (!b) return;
    const k = b.dataset.clear;
    if (k === "dir") state.dirPath = "";
    else if (k === "fav") state.favOnly = false;
    else if (k === "tag") state.selectedTags = state.selectedTags.filter(x => x !== b.dataset.val);
    renderFilters();
    renderGrid();
  };
}
function findDirNode(nodes, path) {
  const low = path.toLowerCase();
  for (const n of nodes) {
    if (n.path.toLowerCase() === low) return n;
    const hit = findDirNode(n.children || [], path);
    if (hit) return hit;
  }
  return null;
}

/* ---------- 统计展示 ---------- */
function renderStats() {
  const apps = state.apps.filter(a => a.enabled !== false);
  const vals = {
    "stat-apps": apps.length, "stat-dirs": (state.taxonomy.dirs || []).length,
    "stat-tags": (state.taxonomy.tags || []).length, "stat-plugins": state.plugins.length,
    "stat-stale": apps.filter(a => a.stale).length,
    "nav-app-count": apps.length, "nav-plugin-count": state.plugins.length,
    "side-count": apps.length + " 个软件", "side-tag-count": (state.taxonomy.tags || []).length + " 个标签",
  };
  for (const id in vals) {
    const node = document.getElementById(id);
    if (node) node.textContent = vals[id];
  }
  const favBtn = $("#btn-fav-filter");
  if (favBtn) favBtn.classList.toggle("active", state.favOnly);
}

/* ---------- 规则分类条 ---------- */
function renderCats() {
  const bar = $("#cat-bar"); if (!bar) return;
  bar.innerHTML = "";
  bar.appendChild(el("span", "cat-bar-label", "规则分类"));
  const cats = state.stdCats && state.stdCats.length ? state.stdCats : state.cats;
  for (const c of cats) {
    const n = c === "全部"
      ? state.apps.filter(a => a.enabled !== false).length
      : state.apps.filter(a => a.category === c).length;
    if (c !== "全部" && n === 0) continue;
    const chip = el("button", "chip" + (state.cat === c ? " active" : ""),
      `${c === "全部" ? "全部" : (state.emoji[c] || "") + " " + esc(c)} <small>${n}</small>`);
    chip.type = "button";
    chip.dataset.cat = c;
    bar.appendChild(chip);
  }
  bar.onclick = e => {
    const chip = e.target.closest("[data-cat]");
    if (!chip) return;
    state.cat = chip.dataset.cat;
    bar.querySelectorAll(".chip").forEach(x => x.classList.toggle("active", x.dataset.cat === state.cat));
    renderGrid();
  };
}

/* ---------- 网格（事件委托 + 分批渲染） ---------- */
function cardHTML(a) {
  const dirText = a.dir_label && a.dir_rel ? `${a.dir_label} / ${a.dir_rel}` : (a.dir_label || a.dir_group || "");
  const tags = (a.tags || []).slice(0, 4);
  return `
    <div class="icon">${state.emoji[a.category] || "✦"}</div>
    <h3 title="${esc(a.name)}">${esc(a.name)}${a.pinned ? ' <span class="pin" title="置顶">📌</span>' : ""}${a.stale ? ' <span class="stale-badge" title="原路径已失效，可重新定位">⚠ 失效</span>' : ""}</h3>
    <p title="${esc(a.exe || a.dir)}">${a.exe ? esc(a.exe.split("\\").pop()) : "📁 文件夹"}${a.stale ? "（原路径已失效）" : ""}</p>
    <div class="card-dir" title="${esc(a.dir || "")}">📁 ${esc(dirText)}</div>
    <div class="card-tags">
      ${tags.map(t => `<span class="card-tag" data-tag="${esc(t)}"># ${esc(t)}</span>`).join("")}
      ${(a.tags || []).length > 4 ? `<span class="card-tag">+${a.tags.length - 4}</span>` : ""}
    </div>
    <div class="actions">
      <button class="btn primary" data-act="launch">▶ 启动</button>
      <button class="btn" data-act="folder">📂 目录</button>
      <button class="btn star${a.favorite ? " on" : ""}" data-act="fav" title="${a.favorite ? "取消收藏" : "收藏这个程序"}">${a.favorite ? "★" : "☆"}</button>
      <button class="btn" data-act="edit" title="编辑（改名称/分类/标签/停用/移除）">✎</button>
      ${a.stale ? '<button class="btn" data-act="relocate" title="重新定位新路径">🔗 定位</button>' : ""}
    </div>`;
}

function renderGrid() {
  const grid = $("#grid"); if (!grid) return;
  const list = filtered();
  const shown = state.apps.filter(a => a.enabled !== false);
  const cnt = $("#count");
  if (cnt) {
    const active = state.dirPath || state.selectedTags.length || state.favOnly || state.cat !== "全部" || normalizeQ(state.q);
    cnt.textContent = active ? `共 ${list.length} 条 / 全部 ${shown.length} 条` : `共 ${shown.length} 条`;
  }
  const title = $("#app-title");
  if (title) title.classList.toggle("searching", !!normalizeQ(state.q));
  $("#empty").classList.toggle("hidden", list.length > 0);
  const slice = list.slice(0, state.gridLimit);
  grid.innerHTML = slice.map(a =>
    `<div class="card${a.stale ? " is-stale" : ""}" data-id="${esc(a.id)}">${cardHTML(a)}</div>`).join("");
  if (list.length > state.gridLimit) {
    const more = el("button", "btn show-more", `显示更多（还有 ${list.length - state.gridLimit} 条）`);
    more.type = "button";
    more.onclick = () => { state.gridLimit += 120; renderGrid(); };
    grid.appendChild(more);
  }
  renderFilterNote();
}

/* 网格事件委托：按钮动作 / 标签点击 / 整卡启动 / 右键编辑 */
function gridAction(act, a) {
  if (act === "launch") launch(a);
  else if (act === "folder") openFolder(a);
  else if (act === "fav") toggleFavorite(a);
  else if (act === "edit") openEdit(a);
  else if (act === "relocate") relocateFlow(a);
}
function initGridDelegation() {
  const grid = $("#grid"); if (!grid) return;
  grid.addEventListener("click", e => {
    const card = e.target.closest(".card");
    if (!card) return;
    const a = findAppById(card.dataset.id);
    if (!a) return;
    const actBtn = e.target.closest("[data-act]");
    if (actBtn) { e.stopPropagation(); gridAction(actBtn.dataset.act, a); return; }
    const tagEl = e.target.closest("[data-tag]");
    if (tagEl) {
      e.stopPropagation();
      const name = tagEl.dataset.tag;
      if (state.selectedTags.indexOf(name) < 0) state.selectedTags.push(name);
      renderFilters();
      renderGrid();
      return;
    }
    launch(a);
  });
  grid.addEventListener("contextmenu", e => {
    const card = e.target.closest(".card");
    if (!card) return;
    e.preventDefault();
    const a = findAppById(card.dataset.id);
    if (a) openEdit(a);
  });
}
let appById = new Map();
function rebuildAppIndex() {
  appById = new Map(state.apps.map(a => [a.id, a]));
}
function findAppById(id) { return appById.get(id) || null; }

/* ---------- 全量渲染（数据加载后调用一次） ---------- */
function render() {
  renderDirTree();
  renderTagBar();
  renderCats();
  renderStats();
  renderGrid();
}

/* 筛选条件整体变化（清除筛选等）时重建筛选区 + 网格 */
function renderFilters() {
  renderDirTree();
  renderTagBar();
  renderCats();
}

/* ---------- 单条编辑浮层 ---------- */
let editingApp = null;

function allTagOptions() {
  const names = new Set();
  (state.taxonomy.tag_defs || []).forEach(d => names.add(d.name));
  (state.taxonomy.tags || []).forEach(t => names.add(t.name));
  (state.apps || []).forEach(a => (a.tags || []).forEach(t => names.add(t)));
  return Array.from(names);
}
function renderTagEditor() {
  const box = $("#wl-edit-tags");
  if (!box) return;
  box.innerHTML = allTagOptions().sort((a, b) => a.localeCompare(b, "zh-CN")).map(t =>
    `<button type="button" class="tag-opt${state.tagEditor.indexOf(t) >= 0 ? " active" : ""}" data-tag="${esc(t)}">${esc(t)}</button>`
  ).join("");
  box.onclick = e => {
    const b = e.target.closest("[data-tag]");
    if (!b) return;
    const t = b.dataset.tag;
    const i = state.tagEditor.indexOf(t);
    if (i >= 0) state.tagEditor.splice(i, 1); else state.tagEditor.push(t);
    b.classList.toggle("active");
  };
}
function openEdit(a) {
  editingApp = a;
  $("#wl-modal-title").textContent = "编辑应用";
  $("#wl-modal-sub").textContent = a.exe || a.dir || "";
  $("#wl-edit-name").value = a.name || "";
  const sel = $("#wl-edit-cat"); sel.innerHTML = "";
  state.cats.filter(c => c !== "全部").forEach(c => {
    const o = el("option", "", `${state.emoji[c] || ""} ${c}`); o.value = c;
    if (c === a.category) o.selected = true;
    sel.appendChild(o);
  });
  state.tagEditor = (a.tags || []).slice();
  renderTagEditor();
  $("#wl-edit-enabled").checked = a.enabled !== false;
  $("#wl-edit-pinned").checked = !!a.pinned;
  if ($("#wl-edit-favorite")) $("#wl-edit-favorite").checked = !!a.favorite;
  $("#wl-modal").classList.remove("hidden");
  $("#wl-edit-name").focus();
}

function closeEdit() { $("#wl-modal").classList.add("hidden"); editingApp = null; }

async function saveEdit() {
  if (!editingApp) return;
  const body = {
    name: $("#wl-edit-name").value.trim(),
    category: $("#wl-edit-cat").value,
    tags: state.tagEditor.slice(),
    enabled: $("#wl-edit-enabled").checked,
    pinned: $("#wl-edit-pinned").checked,
    favorite: $("#wl-edit-favorite") ? $("#wl-edit-favorite").checked : !!editingApp.favorite,
  };
  if (!body.name) return toast("名称不能为空");
  try {
    await api(`/api/apps/${encodeURIComponent(editingApp.id)}`, body, "PATCH");
    toast("✅ 已保存");
    closeEdit();
    await load();
  } catch (e) { toast("❌ " + e.message); }
}

async function deleteEdit() {
  if (!editingApp) return;
  const name = editingApp.name;
  if (!confirm(`从列表移除「${name}」？\n\n只改 config.json，不会删除磁盘上的任何文件。`)) return;
  if (!confirm(`再确认一次：仅从列表移除「${name}」，磁盘文件保持原样。`)) return;
  try {
    const r = await api(`/api/apps/${encodeURIComponent(editingApp.id)}`, null, "DELETE");
    toast(r.message || "已从列表移除");
    closeEdit();
    await load();
  } catch (e) { toast("❌ " + e.message); }
}

async function toggleFavorite(a) {
  const next = !a.favorite;
  try {
    await api(`/api/apps/${encodeURIComponent(a.id)}`, { favorite: next }, "PATCH");
    a.favorite = next;
    toast(next ? `⭐ 已收藏「${a.name}」` : `已取消收藏「${a.name}」`);
    renderGrid();
    updateRtBadge("刚刚");
  } catch (e) { toast("❌ " + e.message); }
}
window.toggleFavorite = toggleFavorite;

async function relocateApp(a, manualPath, quiet) {
  try {
    const body = { app_id: a.id };
    if (manualPath) body.path = manualPath;
    const r = await api("/api/relocate", body);
    toast("🔗 " + (r.message || "已重新定位"));
    await load();
    return true;
  } catch (e) {
    if (!quiet) toast("❌ " + e.message);
    return false;
  }
}
async function relocateFlow(a, confirmAuto) {
  if (confirmAuto && !confirm(`「${a.name}」的原路径已失效，是否自动按特征找回？`)) return;
  if (await relocateApp(a, null, true)) return;
  const p = prompt(`自动定位未找到「${a.name}」，请输入新路径（.exe / .lnk / .url 或文件夹）：`, a.exe || a.dir || "");
  if (p && p.trim()) await relocateApp(a, p.trim(), false);
}
window.relocateApp = relocateApp;
window.relocateFlow = relocateFlow;

async function launch(a) {
  try { const r = await api("/api/launch", { app_id: a.id }); toast(r.message || "已启动"); }
  catch (e) {
    if (String(e.message).indexOf("重新定位") >= 0) await relocateFlow(a, true);
    else toast("❌ " + e.message);
  }
}
async function openFolder(a) {
  try { const r = await api("/api/open-folder", { app_id: a.id }); toast(r.message || "已打开所在文件夹"); }
  catch (e) { toast("❌ " + e.message); }
}
async function openPath(path, reveal) {
  try { const r = await api("/api/open-path", { path, reveal: !!reveal }); toast(r.message || "已打开目录"); }
  catch (e) { toast("❌ " + e.message); }
}
window.launch = launch;
window.openFolder = openFolder;
window.openEdit = openEdit;
window.openPath = openPath;
window.load = load;
window.api = api;
window.toast = toast;

/* ---------- 数据加载 ---------- */
async function load(opts) {
  const quiet = !!(opts && opts.quiet);
  const [data, tax] = await Promise.all([api("/api/apps"), api("/api/taxonomy")]);
  state.apps = data.apps;
  state.scanRoots = data.scan_roots || [];
  state.taxonomy = tax || state.taxonomy;
  state.appsRev++;
  rebuildAppIndex();
  // 清理已不存在的目录/标签筛选
  if (state.dirPath && !findDirNode(state.taxonomy.tree || [], state.dirPath)) state.dirPath = "";
  const availTags = new Set((state.taxonomy.tags || []).map(t => t.name));
  state.selectedTags = state.selectedTags.filter(t => availTags.has(t));
  state.stdCats = (data.categories || []).slice();
  state.cats = (data.categories || []).slice();
  (data.apps || []).forEach(a => {
    if (a.category && state.cats.indexOf(a.category) < 0) state.cats.push(a.category);
  });
  state.emoji = data.category_emoji; state.gradient = data.category_gradient;
  if (window.WLExplorer) window.WLExplorer.invalidate();
  render();
  const nd = data.new_drives || [];
  const banner = $("#drive-banner");
  if (nd.length) {
    banner.classList.remove("hidden");
    banner.innerHTML = `🆕 检测到新盘符：` + nd.map(d =>
      `<button class="btn" data-drive="${d.drive}">＋ 把 ${d.drive} 加入扫描（${d.type}，剩余 ${d.free_gb} GB）</button>`).join(" ");
    banner.querySelectorAll("button").forEach(b =>
      b.onclick = async () => {
        await api("/api/drives/add-root", { drive: b.dataset.drive });
        toast(`已把 ${b.dataset.drive} 加入扫描目录，请点「重新扫描」`);
        banner.classList.add("hidden");
      });
  } else banner.classList.add("hidden");
  if (!quiet) updateRtBadge();
}

/* ---------- 实时刷新（SSE 配置变更 + 磁盘目录轮询） ---------- */
function nowClock() {
  const d = new Date();
  const p = n => String(n).padStart(2, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
function updateRtBadge(text) {
  if (text) state.lastSync = text;
  const b = $("#btn-live");
  if (b) {
    b.classList.toggle("active", !!state.autoRefresh);
    b.title = state.autoRefresh ? "实时刷新已开启（点击暂停）" : "实时刷新已暂停（点击开启）";
  }
  const t = $("#rt-text");
  if (t) t.textContent = state.autoRefresh ? (state.lastSync || "实时") : "已暂停";
  const side = $("#side-sync");
  if (side) side.textContent = state.autoRefresh ? (state.lastSync || nowClock()) : "已暂停";
  if (window.WLExplorer && window.WLExplorer.setSync) {
    window.WLExplorer.setSync(state.autoRefresh ? (state.lastSync || nowClock()) : "已暂停");
  }
}
function setAutoRefresh(on) {
  state.autoRefresh = !!on;
  try { localStorage.setItem("wl_auto_refresh", on ? "1" : "0"); } catch (e) { /* ignore */ }
  if (state.autoRefresh) startRealtime();
  else if (state.rtEvent) { state.rtEvent.close(); state.rtEvent = null; }
  updateRtBadge(state.autoRefresh ? nowClock() : "已暂停");
}
function startRealtime() {
  if (state.rtEvent || !state.autoRefresh || typeof EventSource === "undefined") return;
  try {
    const es = new EventSource("/api/events");
    state.rtEvent = es;
    es.addEventListener("ready", () => updateRtBadge(nowClock()));
    es.addEventListener("config", () => {
      updateRtBadge(nowClock());
      load({ quiet: true }).catch(() => {});
      if ($("#drawer") && !$("#drawer").classList.contains("hidden")) openDrawer().catch(() => {});
    });
    es.onerror = () => { /* 浏览器会自动重连，界面保持可用 */ };
  } catch (e) { /* EventSource 不可用时降级为手动刷新 */ }
}
async function manualRefresh() {
  try {
    await load({ quiet: true });
    if (window.WLExplorer && window.WLExplorer.checkDisk) await window.WLExplorer.checkDisk(true);
    updateRtBadge(nowClock());
    toast("🔄 已刷新");
  } catch (e) { toast("❌ " + e.message); }
}

/* ---------- 管理抽屉 ---------- */
function renderDrawer(data) {
  const roots = $("#roots-list"); roots.innerHTML = "";
  data.per_root.forEach(r => {
    const li = el("li", "", `<span>📁 ${r.root} ${r.exists ? "" : "（不存在）"}</span>`);
    const del = el("button", "btn danger", "移除");
    del.onclick = async () => {
      const roots = data.scan_roots.filter(x => x !== r.root);
      if (!roots.length) return toast("至少保留一个扫描目录");
      await api("/api/scan-roots", { scan_roots: roots });
      toast("已移除，重新扫描后生效"); await load(); await openDrawer();
    };
    li.appendChild(del); roots.appendChild(li);
  });
  $("#new-drives").innerHTML = "";
  (data.new_drives || []).forEach(d => {
    const b = el("button", "btn ghost", `＋ ${d.drive}（${d.type}）`);
    b.onclick = async () => { await api("/api/drives/add-root", { drive: d.drive }); toast("已加入"); await load(); await openDrawer(); };
    $("#new-drives").appendChild(b);
  });
  const pl = $("#plugin-list"); pl.innerHTML = "";
  api("/apps").then(list => list.forEach(p => {
    pl.appendChild(el("li", "", `<span>🧩 <a href="/apps/${p.name}/" target="_blank">${p.title || p.name}</a>
      ${p.error ? `⚠ ${p.error}` : ""} <small>${p.description || ""}</small></span>`));
  }));
  const ed = $("#edit-list"); ed.innerHTML = "";
  state.apps.forEach(a => {
    const li = el("li");
    const name = el("input", "input"); name.value = a.name;
    const cat = el("select", "input");
    state.cats.filter(c => c !== "全部").forEach(c => {
      const o = el("option", "", `${state.emoji[c]} ${c}`); o.value = c;
      if (c === a.category) o.selected = true; cat.appendChild(o);
    });
    name.oninput = () => a.name = name.value;
    cat.onchange = () => a.category = cat.value;
    li.append(name, cat); ed.appendChild(li);
  });
}

async function openDrawer() {
  $("#drawer").classList.remove("hidden");
  const data = await api("/api/apps");
  renderDrawer(data);
}

/* ---------- 插件中心：分类总览 → 分类内插件 ---------- */
const PC = window.WL_PLUGIN_CATS || { order: [], cats: {}, map: {}, keywords: {} };
const PLUGIN_RECENT_KEY = "wl_plugin_recent";

function pluginCatMeta(id) {
  return (PC.cats && PC.cats[id]) || {
    name: id || "其他", icon: "✦", desc: ""
  };
}
function pluginCatOf(p) {
  if (PC.map && PC.map[p.name]) return PC.map[p.name];
  if (p.group === "legacy") return "apps";
  const text = [p.name, p.title, p.description].join(" ").toLowerCase();
  for (const id of (PC.order || [])) {
    if (id === "other") continue;
    const kws = (PC.keywords && PC.keywords[id]) || [];
    if (kws.some(k => text.indexOf(String(k).toLowerCase()) >= 0)) return id;
  }
  return "other";
}
function pluginCats() {
  return (PC.order || []).filter(id => state.plugins.some(p => p._cat === id));
}
function pluginCount(id) {
  return state.plugins.filter(p => p._cat === id).length;
}
function pluginByCat(id) {
  return state.plugins.filter(p => p._cat === id)
    .sort((a, b) => String(a.title || a.name).localeCompare(String(b.title || b.name), "zh-CN"));
}
function pluginMatch(p, q) {
  if (!q) return true;
  const meta = pluginCatMeta(p._cat);
  const hay = [p.name, p.title, p.description, meta.name].join(" ").toLowerCase();
  return hay.indexOf(q) >= 0;
}
function pluginBadge(p) {
  if (p.group === "toolbox") return '<span class="plug-badge">工具箱</span>';
  if (p.group === "legacy") return '<span class="plug-badge legacy">已收编</span>';
  return "";
}
function pluginRecent() {
  try {
    const arr = JSON.parse(localStorage.getItem(PLUGIN_RECENT_KEY) || "[]");
    return Array.isArray(arr) ? arr.filter(x => typeof x === "string") : [];
  } catch (e) { return []; }
}
function rememberPlugin(name) {
  try {
    const arr = pluginRecent().filter(x => x !== name);
    arr.unshift(name);
    localStorage.setItem(PLUGIN_RECENT_KEY, JSON.stringify(arr.slice(0, 10)));
  } catch (e) { /* localStorage 不可用时忽略 */ }
}
function openPlugin(p, newTab) {
  rememberPlugin(p.name);
  const url = `/apps/${encodeURIComponent(p.name)}/`;
  if (newTab) window.open(url, "_blank", "noopener");
  else location.href = url;
}
function pluginHashCat() {
  const m = String(location.hash || "").match(/^#plugins\/([A-Za-z0-9_-]+)$/);
  return m ? m[1] : null;
}
function setPluginRoute(cat) {
  const target = cat ? `#plugins/${cat}` : "#plugins";
  if (String(location.hash || "") === target) {
    renderPluginHub();
    renderPluginSidebar();
  } else {
    location.hash = target;
  }
}
function applyPluginRoute() {
  const h = String(location.hash || "");
  if (!h.startsWith("#plugins")) return;
  const cat = pluginHashCat();
  state.pluginCat = (cat && PC.cats && PC.cats[cat]) ? cat : null;
  state.pluginQ = "";
  const input = $("#plugin-search");
  if (input) input.value = "";
  renderPluginHub();
  renderPluginSidebar();
  const sec = $("#plugin-section");
  if (sec && !sec.classList.contains("hidden")) {
    sec.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}
window.applyPluginRoute = applyPluginRoute;
function pluginHeadMeta() {
  const elCount = $("#plugin-count");
  if (!elCount) return;
  elCount.textContent = `共 ${state.plugins.length} 个插件 · ${pluginCats().length} 个分类`;
}
function renderPluginList(list, showCat) {
  const grid = $("#plugin-grid");
  grid.className = "plugin-list";
  grid.innerHTML = "";
  if (!list.length) {
    grid.innerHTML = '<div class="empty">没有匹配的插件</div>';
    return;
  }
  for (const p of list) {
    const row = el("div", "plugin-row" + (p.error ? " plugin-error" : ""));
    row.dataset.name = p.name;
    const catTag = showCat ? `<span class="p-cat">${esc(pluginCatMeta(p._cat).name)}</span>` : "";
    row.innerHTML = `
      <div class="p-icon">${esc(p.icon || "🧩")}</div>
      <div class="p-body">
        <div class="p-title">${esc(p.title || p.name)}${pluginBadge(p)}${catTag}</div>
        <div class="p-desc">${esc(p.error ? "⚠ " + p.error : (p.description || p.name))}</div>
      </div>
      <div class="p-actions">
        <button class="btn primary" data-act="open">打开</button>
        <a class="btn ghost" data-act="new" href="/apps/${encodeURIComponent(p.name)}/" target="_blank" rel="noopener" title="新标签页打开">↗</a>
      </div>`;
    row.querySelector('[data-act="open"]').onclick = e => { e.stopPropagation(); openPlugin(p); };
    row.querySelector('[data-act="new"]').onclick = e => { e.stopPropagation(); rememberPlugin(p.name); };
    row.onclick = () => openPlugin(p);
    grid.appendChild(row);
  }
}
function renderPluginOverview() {
  $("#plugin-back").classList.add("hidden");
  $("#plugin-crumb").classList.add("hidden");
  const bar = $("#plugin-cat-bar");
  bar.classList.add("hidden");
  bar.innerHTML = "";
  const grid = $("#plugin-grid");
  grid.className = "plugin-cats";
  grid.innerHTML = "";
  const recent = pluginRecent().map(n => state.plugins.find(p => p.name === n))
    .filter(Boolean).slice(0, 6);
  if (recent.length) {
    const box = el("div", "plugin-recent");
    box.innerHTML = '<span class="recent-label">🕘 最近使用</span>' + recent.map(p =>
      `<button class="recent-chip" data-name="${esc(p.name)}">${esc(p.icon || "🧩")} ${esc(p.title || p.name)}</button>`).join("");
    box.querySelectorAll(".recent-chip").forEach(b => {
      b.onclick = () => {
        const p = state.plugins.find(x => x.name === b.dataset.name);
        if (p) openPlugin(p);
      };
    });
    grid.appendChild(box);
  }
  const cats = pluginCats();
  if (!cats.length) {
    renderPluginList(state.plugins, true);
    return;
  }
  for (const id of cats) {
    const meta = pluginCatMeta(id);
    const list = pluginByCat(id);
    const card = el("button", "cat-card");
    card.type = "button";
    card.dataset.cat = id;
    card.innerHTML = `
      <span class="cat-icon">${esc(meta.icon || "✦")}</span>
      <span class="cat-main">
        <span class="cat-title">${esc(meta.name)}<span class="cat-count">${list.length}</span></span>
        <span class="cat-desc">${esc(meta.desc || "")}</span>
        <span class="cat-samples">${list.slice(0, 3).map(p => esc(p.title || p.name)).join(" · ")}</span>
      </span>
      <span class="cat-go">→</span>`;
    card.onclick = () => gotoPluginCat(id);
    grid.appendChild(card);
  }
}
function renderPluginCategory() {
  const id = state.pluginCat;
  if (!PC.cats || !PC.cats[id]) {
    state.pluginCat = null;
    return renderPluginOverview();
  }
  const meta = pluginCatMeta(id);
  const list = pluginByCat(id);
  $("#plugin-back").classList.remove("hidden");
  const crumb = $("#plugin-crumb");
  crumb.classList.remove("hidden");
  crumb.innerHTML = `<a href="#plugins">🧩 插件应用</a><span class="crumb-sep">/</span><strong>${esc(meta.icon)} ${esc(meta.name)}</strong><span class="crumb-count">${list.length} 个</span>`;
  const bar = $("#plugin-cat-bar");
  bar.classList.remove("hidden");
  bar.innerHTML = "";
  for (const cid of pluginCats()) {
    const cm = pluginCatMeta(cid);
    const chip = el("button", "chip" + (cid === id ? " active" : ""),
      `${esc(cm.icon)} ${esc(cm.name)} <small>${pluginCount(cid)}</small>`);
    chip.type = "button";
    chip.onclick = () => gotoPluginCat(cid);
    bar.appendChild(chip);
  }
  renderPluginList(list, false);
}
function renderPluginSearch() {
  const q = state.pluginQ.trim();
  const list = state.plugins.filter(p => pluginMatch(p, q.toLowerCase()))
    .sort((a, b) => String(a.title || a.name).localeCompare(String(b.title || b.name), "zh-CN"));
  $("#plugin-back").classList.add("hidden");
  const crumb = $("#plugin-crumb");
  crumb.classList.remove("hidden");
  crumb.innerHTML = `<strong>🔎 搜索：${esc(q)}</strong><span class="crumb-count">${list.length} 个</span>`;
  const bar = $("#plugin-cat-bar");
  bar.classList.add("hidden");
  bar.innerHTML = "";
  renderPluginList(list, true);
}
function renderPluginHub() {
  pluginHeadMeta();
  const q = state.pluginQ.trim();
  if (q) return renderPluginSearch();
  if (state.pluginCat) return renderPluginCategory();
  renderPluginOverview();
}
function gotoPluginCat(id) {
  state.pluginQ = "";
  const input = $("#plugin-search");
  if (input) input.value = "";
  setPluginRoute(id);
}
function syncNavActive() {
  const pluginView = String(location.hash || "").startsWith("#plugins") ||
    !!state.pluginCat || !!state.pluginQ.trim();
  const appsLink = $("#nav-apps");
  if (appsLink) appsLink.classList.toggle("active", !pluginView);
}
window.syncNavActive = syncNavActive;
function renderPluginSidebar() {
  const side = $("#side-plugins");
  if (!side) return;
  const cats = pluginCats();
  const overviewActive = String(location.hash || "").startsWith("#plugins") &&
    !state.pluginCat && !state.pluginQ.trim();
  side.innerHTML = '<div class="nav-group">插件分类</div>' +
    `<button type="button" class="nav-item${overviewActive ? " active" : ""}" data-pcat="">
       <span class="nav-ico">🧩</span><span class="nav-label">全部插件</span><span class="nav-badge soft">${state.plugins.length}</span></button>` +
    cats.map(id => {
      const m = pluginCatMeta(id);
      const active = state.pluginCat === id && !state.pluginQ.trim();
      return `<button type="button" class="nav-item${active ? " active" : ""}" data-pcat="${esc(id)}">
        <span class="nav-ico">${esc(m.icon)}</span><span class="nav-label">${esc(m.name)}</span><span class="nav-badge soft">${pluginCount(id)}</span></button>`;
    }).join("");
  side.querySelectorAll("[data-pcat]").forEach(b => {
    b.addEventListener("click", () => {
      state.pluginQ = "";
      const input = $("#plugin-search");
      if (input) input.value = "";
      if (window.WLShell) window.WLShell.setView("plugins");
      if (b.dataset.pcat) location.hash = "#plugins/" + b.dataset.pcat;
      else location.hash = "#plugins";
      setTimeout(() => applyPluginRoute(), 0);
    });
  });
  syncNavActive();
}
async function loadPlugins() {
  const sec = $("#plugin-section");
  try {
    const list = (await api("/apps")) || [];
    state.plugins = list.map(p => Object.assign({}, p, { _cat: pluginCatOf(p) }));
    if (!list.length) {
      sec.classList.add("hidden");
      syncNavActive();
      return;
    }
    sec.classList.remove("hidden");
    const hashCat = pluginHashCat();
    state.pluginCat = (hashCat && PC.cats && PC.cats[hashCat]) ? hashCat : null;
    renderPluginHub();
    renderPluginSidebar();
    renderStats();
  } catch (e) {
    sec.classList.add("hidden");
    syncNavActive();
  }
}

/* ---------- 事件绑定 ---------- */
const searchEl = $("#search");
let imeComposing = false;
function applyQuery(v) { state.q = v; state.gridLimit = 120; renderGrid(); }
const debouncedQuery = debounce(applyQuery, 180);
searchEl.addEventListener("compositionstart", () => { imeComposing = true; });
searchEl.addEventListener("compositionend", e => { imeComposing = false; applyQuery(e.target.value); });
searchEl.addEventListener("input", e => {
  if (imeComposing || e.isComposing) return;
  debouncedQuery(e.target.value);
});
searchEl.addEventListener("keydown", e => {
  if (e.key === "Escape") {
    e.preventDefault();
    searchEl.value = "";
    applyQuery("");
    searchEl.blur();
  }
});
document.addEventListener("keydown", e => {
  const ae = document.activeElement || {};
  const tag = (ae.tagName || "").toUpperCase();
  const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || ae.isContentEditable;
  if (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) {
    e.preventDefault();
    searchEl.focus();
    searchEl.select();
  }
  if (e.key === "Escape" && !$("#wl-modal").classList.contains("hidden")) closeEdit();
});

/* ---------- 插件区事件 ---------- */
const pluginSearchEl = $("#plugin-search");
let pluginIme = false;
if (pluginSearchEl) {
  pluginSearchEl.addEventListener("compositionstart", () => { pluginIme = true; });
  pluginSearchEl.addEventListener("compositionend", e => {
    pluginIme = false;
    state.pluginQ = e.target.value;
    renderPluginHub();
    renderPluginSidebar();
  });
  pluginSearchEl.addEventListener("input", e => {
    if (pluginIme || e.isComposing) return;
    state.pluginQ = e.target.value;
    renderPluginHub();
    renderPluginSidebar();
  });
  pluginSearchEl.addEventListener("keydown", e => {
    if (e.key === "Escape") {
      e.preventDefault();
      pluginSearchEl.value = "";
      state.pluginQ = "";
      renderPluginHub();
      renderPluginSidebar();
      pluginSearchEl.blur();
    }
  });
}
const pluginBackEl = $("#plugin-back");
if (pluginBackEl) {
  pluginBackEl.onclick = () => {
    state.pluginQ = "";
    if (pluginSearchEl) pluginSearchEl.value = "";
    setPluginRoute(null);
  };
}
window.addEventListener("hashchange", () => {
  const h = String(location.hash || "");
  if (h.startsWith("#plugins")) applyPluginRoute();
  else if (state.pluginCat || state.pluginQ.trim()) {
    state.pluginCat = null;
    state.pluginQ = "";
    const input = $("#plugin-search");
    if (input) input.value = "";
    renderPluginHub();
    renderPluginSidebar();
  } else syncNavActive();
});

/* ---------- 筛选与管理事件 ---------- */
if ($("#btn-fav-filter")) $("#btn-fav-filter").onclick = () => { state.favOnly = !state.favOnly; renderFilters(); renderGrid(); };
if ($("#btn-clear-filters")) $("#btn-clear-filters").onclick = () => {
  state.dirPath = ""; state.selectedTags = []; state.favOnly = false; state.cat = "全部"; state.q = "";
  searchEl.value = ""; renderFilters(); renderGrid();
};
if ($("#dir-reset")) $("#dir-reset").onclick = () => { state.dirPath = ""; renderFilters(); renderGrid(); };

$("#wl-modal-close").onclick = closeEdit;
$("#wl-edit-save").onclick = saveEdit;
$("#wl-edit-del").onclick = deleteEdit;
$("#wl-modal").addEventListener("click", e => { if (e.target.id === "wl-modal") closeEdit(); });
$("#btn-admin").onclick = openDrawer;
if ($("#nav-admin")) $("#nav-admin").onclick = openDrawer;
$("#btn-close-drawer").onclick = () => $("#drawer").classList.add("hidden");
$("#btn-logout").onclick = async () => { await api("/api/logout", {}); location.href = "/login"; };
$("#btn-rescan").onclick = async () => {
  toast("⏳ 正在扫描（按目录分批，带时间预算）…");
  try {
    const r = await api("/api/rescan", { force: true });
    toast(`✅ 扫描完成：共 ${r.count} 个（新增 ${r.added || 0}，重绑 ${r.relinked || 0}，失效 ${r.stale || 0}，清理 ${r.dropped || 0}）`, 4200);
  }
  catch (e) { toast("❌ " + e.message); }
  await load(); await openDrawer();
};
$("#btn-add-root").onclick = async () => {
  const v = $("#new-root").value.trim(); if (!v) return;
  const data = await api("/api/apps");
  await api("/api/scan-roots", { scan_roots: [...data.scan_roots, v] });
  $("#new-root").value = ""; toast("已添加，请点「重新扫描」"); await load(); await openDrawer();
};
$("#btn-import-one").onclick = async () => {
  const v = $("#import-exe").value.trim();
  if (!v) return toast("先粘贴一个 EXE 的绝对路径");
  try {
    const r = await api("/api/import-one", { exe: v });
    toast(`✅ 已导入「${r.added[0].name}」`);
    $("#import-exe").value = "";
    await load(); await openDrawer();
  } catch (e) { toast("❌ " + e.message); }
};
$("#btn-import-batch").onclick = async () => {
  const v = $("#import-lines").value.trim();
  if (!v) return toast("清单是空的：每行填一个 EXE 路径或目录");
  toast("⏳ 正在读取清单…");
  try {
    const r = await api("/api/import-batch", {
      lines: v, recursive: $("#import-recursive").checked,
    });
    const sk = (r.skipped || []).length;
    toast(`✅ 新增 ${r.added_count} 条，重复 ${r.duplicate_count} 条${sk ? `，跳过 ${sk} 条` : ""}`);
    if (sk) console.warn("跳过的行：", r.skipped);
    await load(); await openDrawer();
  } catch (e) { toast("❌ " + e.message); }
};
$("#btn-reload-plugins").onclick = async () => {
  const r = await api("/apps/reload", {});
  toast(`♻ 已重新加载插件（${r.count} 个）`); await openDrawer();
};
$("#btn-save-apps").onclick = async () => {
  await api("/api/update-apps", { apps: state.apps });
  toast("💾 已保存"); await load();
};
$("#btn-change-pwd").onclick = async () => {
  try {
    await api("/api/change-password", { old_password: $("#old-pwd").value, new_password: $("#new-pwd").value });
    toast("✅ 密码已修改"); $("#old-pwd").value = $("#new-pwd").value = "";
  } catch (e) { toast("❌ " + e.message); }
};

if ($("#btn-live")) $("#btn-live").onclick = () => setAutoRefresh(!state.autoRefresh);
if ($("#btn-manual-refresh")) $("#btn-manual-refresh").onclick = manualRefresh;
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && state.autoRefresh) {
    load({ quiet: true }).catch(() => {});
    if (window.WLExplorer && window.WLExplorer.checkDisk) window.WLExplorer.checkDisk(true);
    updateRtBadge(nowClock());
  }
});
setInterval(() => {
  if (!state.autoRefresh || document.hidden) return;
  if (window.WLExplorer && window.WLExplorer.view === "explorer" && window.WLExplorer.checkDisk) {
    window.WLExplorer.checkDisk();
  }
}, 4000);

initGridDelegation();
updateRtBadge(nowClock());
startRealtime();
load().catch(e => toast("加载失败：" + e.message));
loadPlugins();
})();
