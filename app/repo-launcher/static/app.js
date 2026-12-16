/* RepoLauncher 前端逻辑 */

const $ = (id) => document.getElementById(id);

const els = {
  directory: $('directory'), browseBtn: $('browseBtn'),
  token: $('token'), verifyBtn: $('verifyBtn'), verifyResult: $('verifyResult'),
  owner: $('owner'), repo: $('repo'), privateRepo: $('privateRepo'),
  commitMessage: $('commitMessage'), branch: $('branch'),
  gitName: $('gitName'), gitEmail: $('gitEmail'),
  repoStatus: $('repoStatus'), pushBtn: $('pushBtn'),
  terminal: $('terminal'), statusBadge: $('statusBadge'), logCount: $('logCount'),
  clearLogBtn: $('clearLogBtn'), resultBox: $('resultBox'), resultLink: $('resultLink'),
  errorBox: $('errorBox'),
  modal: $('browserModal'), closeBrowserBtn: $('closeBrowserBtn'),
  drivesRow: $('drivesRow'), dirList: $('dirList'), pathInput: $('pathInput'),
  searchInput: $('searchInput'),
  upBtn: $('upBtn'), goBtn: $('goBtn'), currentDir: $('currentDir'),
  selectDirBtn: $('selectDirBtn'),
};

let verifyInfo = null; // { user, orgs }
let pollTimer = null;
let browserPath = '';

/* ---------------- 工具函数 ---------------- */
async function api(url, options = {}) {
  const resp = await fetch(url, options);
  if (resp.status === 401) {
    window.location.href = '/login?next=' + encodeURIComponent(window.location.pathname);
    throw new Error('登录已过期，正在跳转登录页');
  }
  let data;
  try { data = await resp.json(); } catch (e) { data = {}; }
  if (!resp.ok) throw new Error(data.error || ('请求失败 HTTP ' + resp.status));
  return data;
}

function postJSON(url, payload) {
  return api(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

function setStatus(text, cls = '') {
  const b = els.statusBadge;
  b.textContent = text;
  b.className = 'status-badge ' + cls;
}

function appendLog(line, cls = '') {
  if (els.terminal.querySelector('.muted') && els.logCount.textContent === '0 行日志') {
    els.terminal.innerHTML = '';
  }
  const div = document.createElement('div');
  div.className = 'terminal-line ' + cls;
  div.textContent = line;
  els.terminal.appendChild(div);
  els.terminal.scrollTop = els.terminal.scrollHeight;
  els.logCount.textContent = els.terminal.children.length + ' 行日志';
}

function logClass(line) {
  if (line.indexOf('$ git ') === 0) return 'cmd';
  if (line.indexOf('[错误]') === 0 || line.indexOf('Traceback') === 0) return 'err';
  return '';
}

/* ---------------- Token 验证 ---------------- */
els.verifyBtn.addEventListener('click', async () => {
  const token = els.token.value.trim();
  if (!token) {
    els.verifyResult.className = 'verify-result error';
    els.verifyResult.textContent = '请先填写 Token';
    return;
  }
  els.verifyBtn.disabled = true;
  els.verifyResult.className = 'verify-result';
  els.verifyResult.textContent = '正在验证 ...';
  try {
    const data = await postJSON('/api/verify-token', { token });
    verifyInfo = data;
    els.verifyResult.className = 'verify-result ok';
    els.verifyResult.textContent = '✓ 已验证：' + data.user.name + '（' + data.user.login + '）';
    if (data.user.login && !els.owner.value.trim()) els.owner.value = data.user.login;
    // owner 下拉提示：用 datalist
    let dl = document.getElementById('ownerList');
    if (!dl) {
      dl = document.createElement('datalist');
      dl.id = 'ownerList';
      document.body.appendChild(dl);
      els.owner.setAttribute('list', 'ownerList');
    }
    dl.innerHTML = '';
    [data.user.login].concat(data.orgs || []).forEach(function (o) {
      const opt = document.createElement('option');
      opt.value = o;
      dl.appendChild(opt);
    });
  } catch (e) {
    verifyInfo = null;
    els.verifyResult.className = 'verify-result error';
    els.verifyResult.textContent = '✗ ' + e.message;
  } finally {
    els.verifyBtn.disabled = false;
  }
});

/* ---------------- 目录检查提示 ---------------- */
let checkTimer = null;
els.directory.addEventListener('input', function () {
  clearTimeout(checkTimer);
  els.repoStatus.textContent = '';
  checkTimer = setTimeout(async () => {
    const directory = els.directory.value.trim();
    if (!directory) return;
    try {
      const data = await postJSON('/api/check-repo', { directory });
      if (!data.exists) {
        els.repoStatus.className = 'repo-status warn';
        els.repoStatus.textContent = '⚠ 目录不存在，请检查路径';
      } else {
        els.repoStatus.className = 'repo-status ok';
        els.repoStatus.textContent = data.is_repo
          ? '✓ 目录有效，已存在 Git 仓库（将跳过初始化）'
          : '✓ 目录有效，将被初始化为 Git 仓库';
      }
    } catch (e) { /* 静默 */ }
  }, 350);
});

/* ---------------- 目录浏览器 ---------------- */
function openBrowser() {
  els.modal.hidden = false;
  api('/api/drives').then(function (data) {
    els.drivesRow.innerHTML = '';
    (data.drives || []).forEach(function (d) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn btn-ghost btn-sm';
      b.textContent = d;
      b.onclick = () => browse(d);
      els.drivesRow.appendChild(b);
    });
    const initial = els.directory.value.trim();
    browse(initial || (data.drives || ['C:\\'])[0] || '');
  });
}
els.browseBtn.addEventListener('click', openBrowser);
els.closeBrowserBtn.addEventListener('click', () => { els.modal.hidden = true; });
els.modal.addEventListener('click', (e) => { if (e.target === els.modal) els.modal.hidden = true; });

function formatSize(n) {
  if (!n && n !== 0) return '';
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
  return (n / 1024 / 1024 / 1024).toFixed(1) + ' GB';
}

async function browse(path, query) {
  if (!path) return;
  const isSearch = typeof query === 'string';
  query = isSearch ? query.trim() : '';
  if (!isSearch) els.searchInput.value = '';
  try {
    let url = '/api/browse?path=' + encodeURIComponent(path);
    if (query) url += '&q=' + encodeURIComponent(query);
    const data = await api(url);
    if (data.error) throw new Error(data.error);
    browserPath = data.path;
    els.pathInput.value = data.path;
    els.currentDir.textContent = data.path;
    els.dirList.innerHTML = '';
    if (data.parent && !query) {
      const row = document.createElement('div');
      row.className = 'dir-item';
      const name = document.createElement('span');
      name.className = 'dir-name';
      name.textContent = '↑ 上级目录';
      row.appendChild(name);
      row.onclick = () => browse(data.parent);
      els.dirList.appendChild(row);
    }
    (data.entries || []).forEach(function (entry) {
      const row = document.createElement('div');
      row.className = 'dir-item';
      const name = document.createElement('span');
      name.className = 'dir-name';
      if (entry.type === 'dir') {
        name.textContent = '📁 ' + entry.name;
      } else {
        name.textContent = '📄 ' + entry.name + '  (' + formatSize(entry.size) + ')';
        name.style.color = 'var(--muted)';
        name.style.fontSize = '12px';
      }
      row.appendChild(name);
      if (query) {
        const loc = document.createElement('span');
        loc.className = 'dir-hint';
        loc.textContent = entry.path;
        row.appendChild(loc);
      }
      row.onclick = () => {
        if (entry.type === 'dir') {
          browse(entry.path);
        } else {
          // 点击文件时定位到它所在的目录
          browse(entry.path.replace(/[\\\/][^\\\/]*$/, ''));
        }
      };
      els.dirList.appendChild(row);
    });
    if (!data.entries || data.entries.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'dir-empty';
      empty.textContent = query
        ? '（没有找到匹配项，换个关键词试试）'
        : '（此文件夹下没有内容，可直接选择当前目录）';
      els.dirList.appendChild(empty);
    }
  } catch (e) {
    els.dirList.innerHTML = '<div class="dir-empty">无法浏览：' + e.message + '</div>';
  }
}
function parentOf(p) {
  const trimmed = String(p || '').replace(/[\\\/]+$/, '');
  if (/^[A-Za-z]:$/.test(trimmed)) return null; // 已经是盘符根目录
  const idx = Math.max(trimmed.lastIndexOf('\\'), trimmed.lastIndexOf('/'));
  if (idx <= 0) return null;
  return trimmed.slice(0, idx + 1);
}
els.upBtn.addEventListener('click', () => {
  const parent = parentOf(browserPath);
  if (parent) browse(parent);
});
els.goBtn.addEventListener('click', () => browse(els.pathInput.value.trim()));
els.pathInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') browse(els.pathInput.value.trim());
});
let browseSearchTimer = null;
els.searchInput.addEventListener('input', function () {
  clearTimeout(browseSearchTimer);
  const q = els.searchInput.value.trim();
  browseSearchTimer = setTimeout(() => browse(browserPath, q), 300);
});
els.selectDirBtn.addEventListener('click', () => {
  els.directory.value = browserPath;
  els.modal.hidden = true;
  els.directory.dispatchEvent(new Event('input'));
});

/* ---------------- 推送任务 ---------------- */
els.pushBtn.addEventListener('click', async () => {
  const payload = {
    directory: els.directory.value.trim(),
    token: els.token.value.trim(),
    owner: els.owner.value.trim(),
    repo: els.repo.value.trim(),
    private: els.privateRepo.checked,
    commit_message: els.commitMessage.value.trim() || 'Initial commit',
    branch: els.branch.value.trim() || 'main',
    git_name: els.gitName.value.trim(),
    git_email: els.gitEmail.value.trim(),
  };
  const missing = [];
  if (!payload.directory) missing.push('目标目录');
  if (!payload.token) missing.push('GitHub Token');
  if (!payload.owner) missing.push('仓库所有者');
  if (!payload.repo) missing.push('仓库名');
  if (missing.length) {
    alert('请填写：' + missing.join('、'));
    return;
  }

  els.pushBtn.disabled = true;
  els.resultBox.hidden = true;
  els.errorBox.hidden = true;
  els.terminal.innerHTML = '';
  els.logCount.textContent = '0 行日志';
  setStatus('执行中', 'running');
  appendLog('$ 提交任务 ...', 'cmd');

  try {
    const data = await postJSON('/api/push', payload);
    pollTask(data.task_id);
  } catch (e) {
    setStatus('失败', 'error');
    appendLog('[错误] ' + e.message, 'err');
    els.errorBox.hidden = false;
    els.errorBox.textContent = e.message;
    els.pushBtn.disabled = false;
  }
});

function pollTask(taskId) {
  clearInterval(pollTimer);
  let lastCount = 0;
  pollTimer = setInterval(async () => {
    try {
      const data = await api('/api/task/' + taskId);
      const logs = data.logs || [];
      for (let i = lastCount; i < logs.length; i++) {
        appendLog(logs[i], logClass(logs[i]));
      }
      lastCount = logs.length;
      if (data.status === 'success') {
        clearInterval(pollTimer);
        setStatus('成功', 'success');
        els.resultBox.hidden = false;
        els.resultLink.href = data.result.url;
        els.resultLink.textContent = data.result.url;
        els.errorBox.hidden = true;
        els.pushBtn.disabled = false;
      } else if (data.status === 'error') {
        clearInterval(pollTimer);
        setStatus('失败', 'error');
        els.errorBox.hidden = false;
        els.errorBox.textContent = data.error || '推送失败';
        els.pushBtn.disabled = false;
      }
    } catch (e) {
      clearInterval(pollTimer);
      setStatus('失败', 'error');
      appendLog('[错误] ' + e.message, 'err');
      els.pushBtn.disabled = false;
    }
  }, 500);
}

els.clearLogBtn.addEventListener('click', () => {
  els.terminal.innerHTML = '<div class="terminal-line muted">$ 日志已清空</div>';
  els.logCount.textContent = '0 行日志';
});

/* 未设置访问密码时给出提示 */
api('/api/config').then(function (cfg) {
  const pill = $('lanPill');
  if (!cfg.auth_enabled) {
    pill.textContent = '局域网可访问 · 未设密码';
    pill.title = '建议在 config.json 中设置 password 以保护 Token 与推送操作';
    pill.style.background = 'rgba(255,220,120,0.25)';
  }
}).catch(function () {});
