/* WebLauncher · 前端逻辑 */
const $ = s => document.querySelector(s);
const el = (t, cls, html) => { const n = document.createElement(t); if (cls) n.className = cls; if (html != null) n.innerHTML = html; return n; };

const state = { apps: [], cats: [], emoji: {}, gradient: {}, cat: "全部", q: "" };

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

/* ---------- 搜索匹配（与后端 weblauncher/match.py 完全同规则） ----------
   规则：只按名称匹配；忽略首尾空格；忽略大小写；空查询=全部命中。*/
function normalizeQ(q) { return String(q == null ? "" : q).trim().toLowerCase(); }
function matchApp(a, q) {
  const nq = normalizeQ(q);
  if (!nq) return true;
  return String((a && a.name) || "").toLowerCase().indexOf(nq) >= 0;
}

/* ---------- 渲染 ---------- */
function filtered() {
  const q = normalizeQ(state.q);
  return state.apps.filter(a => a.enabled !== false)
    .filter(a => state.cat === "全部" || a.category === state.cat)
    .filter(a => matchApp(a, q));
}

function renderCats() {
  const bar = $("#cat-bar"); bar.innerHTML = "";
  for (const c of state.cats) {
    const n = c === "全部" ? state.apps.length : state.apps.filter(a => a.category === c).length;
    if (c !== "全部" && n === 0) continue;
    const chip = el("div", "chip" + (c === state.cat ? " active" : ""),
      `${state.emoji[c] || ""} ${c}${n ? ` <small>${n}</small>` : ""}`);
    chip.onclick = () => { state.cat = c; render(); };
    bar.appendChild(chip);
  }
}

function render() {
  renderCats();
  const grid = $("#grid"); grid.innerHTML = "";
  const list = filtered();
  const shown = state.apps.filter(a => a.enabled !== false);
  const cnt = $("#count");
  if (cnt) {
    cnt.textContent = normalizeQ(state.q)
      ? `共 ${list.length} 条 / 全部 ${shown.length} 条`
      : `共 ${shown.length} 条`;
  }
  $("#app-title").classList.toggle("searching", !!normalizeQ(state.q));
  $("#empty").classList.toggle("hidden", list.length > 0);
  for (const a of list) {
    const card = el("div", "card");
    const grad = state.gradient[a.category] || state.gradient["其他"];
    card.innerHTML = `
      <div class="strip" style="background:${grad}"></div>
      <div class="icon">${state.emoji[a.category] || "✨"}</div>
      <h3 title="${a.name}">${a.name}${a.pinned ? ' <span class="pin" title="置顶">📌</span>' : ""}</h3>
      <p title="${a.dir}">${a.exe ? a.exe.split("\\").pop() : "📁 文件夹"}</p>
      <div class="actions">
        <button class="btn primary" data-act="launch">🚀 启动</button>
        <button class="btn" data-act="folder">📂 目录</button>
        <button class="btn" data-act="edit" title="编辑（改名称/分类/停用/移除）">✎</button>
      </div>`;
    card.querySelector('[data-act="launch"]').onclick = e => { e.stopPropagation(); launch(a); };
    card.querySelector('[data-act="folder"]').onclick = e => { e.stopPropagation(); openFolder(a); };
    card.querySelector('[data-act="edit"]').onclick = e => { e.stopPropagation(); openEdit(a); };
    card.onclick = () => launch(a);
    card.oncontextmenu = e => { e.preventDefault(); openEdit(a); };
    grid.appendChild(card);
  }
}

/* ---------- C：单条编辑浮层（PATCH / DELETE /api/apps/{id}） ---------- */
let editingApp = null;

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
  $("#wl-edit-enabled").checked = a.enabled !== false;
  $("#wl-edit-pinned").checked = !!a.pinned;
  $("#wl-modal").classList.remove("hidden");
  $("#wl-edit-name").focus();
}

function closeEdit() { $("#wl-modal").classList.add("hidden"); editingApp = null; }

async function saveEdit() {
  if (!editingApp) return;
  const body = {
    name: $("#wl-edit-name").value.trim(),
    category: $("#wl-edit-cat").value,
    enabled: $("#wl-edit-enabled").checked,
    pinned: $("#wl-edit-pinned").checked,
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

async function launch(a) {
  try { const r = await api("/api/launch", { app_id: a.id }); toast(r.message || "已启动"); }
  catch (e) { toast("❌ " + e.message); }
}
async function openFolder(a) {
  try { const r = await api("/api/open-folder", { app_id: a.id }); }
  catch (e) { toast("❌ " + e.message); }
}

/* ---------- 数据加载 ---------- */
async function load() {
  const data = await api("/api/apps");
  state.apps = data.apps;
  // 分类芯片 = 规则 JSON 里的分类表 ∪ 条目里实际用到的分类（按安装目录分类后可能出现新标签）
  state.cats = (data.categories || []).slice();
  (data.apps || []).forEach(a => {
    if (a.category && state.cats.indexOf(a.category) < 0) state.cats.push(a.category);
  });
  state.emoji = data.category_emoji; state.gradient = data.category_gradient;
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
      ${p.error ? `⚠️ ${p.error}` : ""} <small>${p.description || ""}</small></span>`));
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

/* ---------- 主界面插件卡片 ---------- */
async function loadPlugins() {
  const sec = $("#plugin-section"), grid = $("#plugin-grid");
  try {
    const list = (await api("/apps")) || [];
    if (!list.length) { sec.classList.add("hidden"); return; }
    sec.classList.remove("hidden");
    grid.innerHTML = "";
    for (const p of list) {
      const card = el("div", "card plugin-card");
      const badge = p.group === "toolbox"
        ? `<span class="plug-badge">🧰 工具箱</span>`
        : (p.group === "legacy" ? `<span class="plug-badge legacy">♻️ 已收编</span>` : "");
      card.innerHTML = `
        <div class="strip" style="background:linear-gradient(135deg,#6366f1,#22d3ee)"></div>
        <div class="icon">${p.icon || "🧩"}</div>
        <h3 title="${p.title || p.name}">${p.title || p.name} ${badge}</h3>
        <p title="${p.description || ''}">${p.description || p.name}</p>
        <div class="actions">
          <button class="btn primary" data-act="open">打开</button>
          <a class="btn" href="/apps/${p.name}/" target="_blank">新标签页</a>
        </div>`;
      card.querySelector('[data-act="open"]').onclick = e => {
        e.stopPropagation(); location.href = `/apps/${p.name}/`;
      };
      card.onclick = () => { location.href = `/apps/${p.name}/`; };
      if (p.error) {
        card.classList.add("plugin-error");
        card.querySelector("p").textContent = "⚠️ " + p.error;
      }
      grid.appendChild(card);
    }
    // 侧边栏同步列出已加载插件（模板原生 nav-sidebar 结构）
    const side = $("#side-plugins");
    if (side) {
      side.innerHTML = '<li class="nav-header">已加载插件</li>' + list.map(p =>
        `<li class="nav-item"><a href="/apps/${p.name}/" class="nav-link">
           <i class="nav-icon ${p.group === "toolbox" ? "fas fa-wrench" : "far fa-circle"}"></i>
           <p>${p.title || p.name}</p></a></li>`).join("");
    }
  } catch (e) {
    sec.classList.add("hidden");
  }
}

/* ---------- 事件绑定 ---------- */
const searchEl = $("#search");
let imeComposing = false;

function applyQuery(v) { state.q = v; render(); }

// 中文输入法：组合过程中不触发过滤，compositionend 后才生效
searchEl.addEventListener("compositionstart", () => { imeComposing = true; });
searchEl.addEventListener("compositionend", e => { imeComposing = false; applyQuery(e.target.value); });
searchEl.addEventListener("input", e => {
  if (imeComposing || e.isComposing) return;
  applyQuery(e.target.value);
});
searchEl.addEventListener("keydown", e => {
  if (e.key === "Escape") {
    e.preventDefault();
    searchEl.value = "";
    applyQuery("");
    searchEl.blur();
  }
});
// 全局「/」聚焦搜索框（不在输入框里时才生效）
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
  try { const r = await api("/api/rescan", { force: true }); toast(`✅ 扫描完成，共 ${r.count} 个应用`); }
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
  toast(`♻️ 已重新加载插件（${r.count} 个）`); await openDrawer();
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

load().catch(e => toast("加载失败：" + e.message));
loadPlugins();
