'use strict';

// 开发态为 'dev'，首次访问 /api/health 后采用服务端版本号；
// 打包时 pack.sh 会把这里注入为本次构建的版本号。
let CLIENT_VERSION = 'dev';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const STATUS_CLASS = {
  '等待中': 'pending',
  '下载中': 'downloading',
  '完成': 'success',
  '失败': 'failed',
};

const state = {
  searchId: null,
  // 搜索序号：每次提交 +1，旧轮询的后续响应据此全部作废
  searchSeq: 0,
  // 当前进行中的搜索关键词，用于忽略同词重复提交
  searchKeyword: '',
  searchTimer: null,
  results: [],
  sources: new Map(),
  enabledSources: [],
  queueEls: new Map(),
  historyEls: new Map(),
  connectionOk: true,
  toastTimer: null,
  toastSeq: 0,
  recentRefs: new Map(),
  queueBusy: false,
  historyBusy: false,
  configLoading: false,
  dir: { path: '', parent: '', roots: [], entries: [], busy: false, error: '' },
};

// ---------------------------------------------------------------------------
// 基础请求 / 提示
// ---------------------------------------------------------------------------

async function api(method, path, body) {
  const opts = {
    method,
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }

  let res;
  try {
    res = await fetch(path, opts);
  } catch (err) {
    setConnection(false);
    throw err;
  }
  if (!res.ok) {
    if (res.status >= 500) setConnection(false);
    throw new Error('HTTP ' + res.status);
  }
  setConnection(true);
  return res.json();
}

async function checkVersion() {
  try {
    const h = await api('GET', 'api/health');
    if (h.version && CLIENT_VERSION === 'dev') CLIENT_VERSION = h.version;
    if (h.version && h.version !== CLIENT_VERSION) {
      const banner = $('#version_banner');
      banner.hidden = false;
      banner.textContent = `页面缓存是旧版（v${CLIENT_VERSION}），服务端为 v${h.version}，点击刷新`;
      banner.onclick = () => location.reload();
    }
  } catch (_) {}
}

function setConnection(ok) {
  if (state.connectionOk === ok) return;
  state.connectionOk = ok;
  const banner = $('#conn_banner');
  banner.hidden = ok;
  if (!ok) {
    banner.textContent = '服务连接中断，正在自动重连…';
  } else {
    toast('已恢复连接');
  }
}

function toast(message, type) {
  const el = $('#toast');
  const seq = ++state.toastSeq;
  el.textContent = message;
  el.className = 'toast show' + (type ? ' ' + type : '');
  el.hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    if (seq !== state.toastSeq) return;
    el.classList.remove('show');
    setTimeout(() => {
      if (seq === state.toastSeq) el.hidden = true;
    }, 200);
  }, 2600);
}

function setHint(message) {
  $('#search_hint').textContent = message;
}

// ---------------------------------------------------------------------------
// 设置
// ---------------------------------------------------------------------------

function setSettingsOpen(open) {
  $('#settings_panel').hidden = !open;
  $('#btn_settings').setAttribute('aria-expanded', String(open));
  if (open) loadStats();
}

async function loadStats() {
  try {
    const s = await api('GET', 'api/stats');
    const el = $('#stats_hint');
    el.hidden = false;
    el.textContent = `服务内存 ${s.rss_mb == null ? '?' : s.rss_mb} MB · ` +
      `缓存搜索 ${s.searches || 0} 次 / ${s.songs || 0} 首 · 队列 ${s.queue_items || 0} 项 · ` +
      `版本 v${CLIENT_VERSION}`;
  } catch (_) {}
}

$('#btn_settings').addEventListener('click', () => {
  setSettingsOpen($('#settings_panel').hidden);
});

function checkedSources() {
  return $$('#sources input:checked').map((cb) => cb.value);
}

function renderSources() {
  const box = $('#sources');
  box.textContent = '';
  state.sources.forEach((name, key) => {
    const label = document.createElement('label');
    label.className = 'chip';

    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.value = key;
    cb.checked = state.enabledSources.includes(key);
    label.classList.toggle('checked', cb.checked);
    cb.addEventListener('change', () => {
      label.classList.toggle('checked', cb.checked);
    });

    const text = document.createElement('span');
    text.textContent = name;
    label.append(cb, text);
    box.appendChild(label);
  });
}

function sameSources(a, b) {
  if (a.length !== b.length) return false;
  const set = new Set(a);
  return b.every((item) => set.has(item));
}

async function syncSources() {
  const enabled = checkedSources();
  if (!enabled.length) throw new Error('请至少选择一个音乐源');
  if (!sameSources(enabled, state.enabledSources)) {
    const cfg = await api('POST', 'api/config', { enabled_sources: enabled });
    state.enabledSources = cfg.enabled_sources || enabled;
  }
  return enabled;
}

async function loadConfig() {
  if (state.configLoading) return;
  state.configLoading = true;
  try {
    const [cfg, srcs] = await Promise.all([
      api('GET', 'api/config'),
      api('GET', 'api/sources'),
    ]);
    state.sources = new Map((srcs || []).map((s) => [s.key, s.name]));
    state.enabledSources = Array.isArray(cfg.enabled_sources)
      ? cfg.enabled_sources.slice()
      : [...state.sources.keys()];
    $('#download_dir').value = cfg.download_dir || '';
    $('#max_concurrent').value = cfg.max_concurrent || 3;
    renderSources();
  } catch (_) {
    // 网络恢复后会由队列轮询自动重连；此处不打扰用户
  } finally {
    state.configLoading = false;
  }
}

$('#btn_save_cfg').addEventListener('click', async () => {
  const dir = $('#download_dir').value.trim();
  const concurrent = Math.max(1, Math.min(8,
    parseInt($('#max_concurrent').value, 10) || 3));
  const enabled = checkedSources();
  if (!enabled.length) {
    toast('请至少选择一个音乐源', 'error');
    return;
  }

  const btn = $('#btn_save_cfg');
  btn.disabled = true;
  try {
    const cfg = await api('POST', 'api/config', {
      download_dir: dir,
      enabled_sources: enabled,
      max_concurrent: concurrent,
    });
    state.enabledSources = cfg.enabled_sources || enabled;
    $('#max_concurrent').value = cfg.max_concurrent || concurrent;
    renderSources();
    $('#cfg_hint').textContent = '已保存';
    toast('设置已保存');
  } catch (err) {
    toast('保存失败：' + err.message, 'error');
  } finally {
    btn.disabled = false;
  }
});

// ---------------------------------------------------------------------------
// 下载目录选择器
// ---------------------------------------------------------------------------

function setDirHint(message) {
  $('#dir_hint').textContent = message || '';
}

function openDirPicker() {
  $('#dir_modal').hidden = false;
  document.body.classList.add('modal-open');
  const current = $('#download_dir').value.trim();
  loadDir(current);
}

function closeDirPicker() {
  $('#dir_modal').hidden = true;
  document.body.classList.remove('modal-open');
}

async function loadDir(path) {
  if (state.dir.busy) return;
  state.dir.busy = true;
  setDirHint('正在读取目录…');
  try {
    const r = await api('GET', 'api/browse?path=' + encodeURIComponent(path || ''));
    state.dir.path = r.path || '';
    state.dir.parent = r.parent || '';
    state.dir.roots = r.roots || [];
    state.dir.entries = r.entries || [];
    state.dir.error = r.error || '';
    renderDir();
    setDirHint(state.dir.error);
  } catch (err) {
    setDirHint('读取失败：' + err.message);
  } finally {
    state.dir.busy = false;
  }
}

function renderDir() {
  const path = state.dir.path || '';
  $('#dir_path').textContent = path || '请选择卷或目录';
  $('#dir_up').disabled = !state.dir.parent;
  $('#dir_choose').disabled = !path || Boolean(state.dir.error);

  const roots = $('#dir_roots');
  roots.textContent = '';
  if (state.dir.roots.length && path) {
    state.dir.roots.forEach((root) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'dir-root';
      btn.textContent = root.name;
      btn.addEventListener('click', () => loadDir(root.path));
      roots.appendChild(btn);
    });
  }

  const list = $('#dir_list');
  list.textContent = '';
  const entries = path ? state.dir.entries : state.dir.roots;
  entries.forEach((entry) => {
    const li = document.createElement('li');
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'dir-item';
    btn.dataset.path = entry.path;

    const folder = document.createElement('span');
    folder.className = 'folder';
    folder.textContent = '📁';
    folder.setAttribute('aria-hidden', 'true');

    const name = document.createElement('span');
    name.className = 'name';
    name.textContent = entry.name;

    const chev = document.createElement('span');
    chev.className = 'chev';
    chev.textContent = '›';
    chev.setAttribute('aria-hidden', 'true');

    btn.append(folder, name, chev);
    btn.addEventListener('click', () => loadDir(entry.path));
    li.appendChild(btn);
    list.appendChild(li);
  });

  if (!entries.length) {
    const empty = document.createElement('li');
    empty.className = 'empty';
    empty.textContent = path ? '这个目录下没有子文件夹' : '没有可用的卷';
    list.appendChild(empty);
  }
}

$('#btn_pick_dir').addEventListener('click', openDirPicker);
$('#dir_close').addEventListener('click', closeDirPicker);
$('#dir_up').addEventListener('click', () => {
  if (state.dir.parent) loadDir(state.dir.parent);
});
$('#dir_choose').addEventListener('click', () => {
  if (!state.dir.path) return;
  $('#download_dir').value = state.dir.path;
  closeDirPicker();
  toast('已选择目录，点击「保存设置」生效');
});
$('#dir_modal').addEventListener('click', (e) => {
  if (e.target === $('#dir_modal')) closeDirPicker();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !$('#dir_modal').hidden) closeDirPicker();
});

// ---------------------------------------------------------------------------
// 搜索
// ---------------------------------------------------------------------------

$('#search_form').addEventListener('submit', async (e) => {
  e.preventDefault();

  const keyword = $('#search_input').value.trim();
  if (!keyword) {
    toast('请输入歌曲或歌手', 'warn');
    $('#search_input').focus();
    return;
  }
  // 同一个词已经在搜，重复提交没有意义
  if (state.searchId && keyword === state.searchKeyword) return;

  // 立刻作废上一次搜索（连同它的轮询），不等它把所有音源都返回
  const seq = cancelSearch();
  state.searchKeyword = keyword;

  setHint(`正在搜索「${keyword}」…`);

  try {
    if (!state.sources.size) await loadConfig();
    await syncSources();
  } catch (err) {
    if (seq !== state.searchSeq) return;
    setHint('搜索失败：' + err.message);
    toast(err.message, 'error');
    return;
  }
  // 等待配置/音源同步期间用户又提交了新搜索，这次的结果已经不是用户想要的
  if (seq !== state.searchSeq) return;

  state.results = [];
  state.searchId = 'pending';
  renderResults();

  try {
    // client_seq 让后端按提交序号（而不是到达顺序）判断哪次搜索更新，
    // 避免两个请求乱序到达时旧关键词反过来挤掉新搜索
    const r = await api('POST', 'api/search', { keyword, client_seq: seq });
    if (seq !== state.searchSeq) return;   // 已被新搜索取代，丢弃这次响应
    if (r.error) throw new Error(r.error);
    state.searchId = r.search_id;
    pollSearch(r.search_id, 0, seq);
  } catch (err) {
    if (seq !== state.searchSeq) return;
    state.searchId = null;
    setHint('搜索失败：' + err.message);
    toast('搜索失败：' + err.message, 'error');
  }
});

/**
 * 作废当前搜索：清掉轮询定时器并把序号推进，使所有在途请求的返回全部失效。
 * 这样新搜索可以立刻开始，不必等上一个搜索把所有音源跑完。
 */
function cancelSearch() {
  clearTimeout(state.searchTimer);
  state.searchTimer = null;
  state.searchId = null;
  state.searchSeq += 1;
  return state.searchSeq;
}

function pollSearch(id, attempt, seq) {
  clearTimeout(state.searchTimer);
  state.searchTimer = setTimeout(async () => {
    if (seq !== state.searchSeq) return;

    let r;
    try {
      r = await api('GET', 'api/search/' + encodeURIComponent(id));
    } catch (err) {
      if (seq !== state.searchSeq) return;
      if (attempt >= 120) {
        finishSearch('搜索状态获取失败：' + err.message, seq);
      } else {
        pollSearch(id, attempt + 1, seq);
      }
      return;
    }
    // 请求在途期间用户提交了新关键词：这批结果已过期，直接丢弃
    if (seq !== state.searchSeq) return;

    // 搜索不存在/过期时后端只返回 error；执行中的任务 error 字段可能为空
    if (r.error && !r.status) {
      finishSearch(r.error, seq);
      return;
    }
    const previousCount = state.results.length;
    state.results = r.items || [];
    if (state.results.length !== previousCount) renderResults();

    const sourceErrors = formatSourceErrors(r.source_errors);
    const done = (r.done_sources || []).length;
    const total = Number(r.total_sources) || 0;

    if (r.status !== 'done') {
      let msg = `正在搜索「${state.searchKeyword}」…已找到 ${state.results.length} 首`;
      if (total) msg += `（${done}/${total} 个音源已完成）`;
      if (sourceErrors.length) msg += `；失败：${sourceErrors.join('；')}`;
      setHint(msg);
      pollSearch(id, attempt + 1, seq);
      return;
    }

    renderResults();
    let message;
    if (r.client_error) {
      message = 'musicdl 初始化失败：' + r.client_error;
    } else if (r.error) {
      message = r.error;
    } else if (state.results.length) {
      message = `共 ${state.results.length} 首，点击「下载」加入队列`;
      if (sourceErrors.length) message += `；部分音源失败：${sourceErrors.join('；')}`;
    } else if (sourceErrors.length) {
      message = `未搜到可下载结果；${sourceErrors.join('；')}`;
    } else if (total && done >= total) {
      message = `已搜索 ${total} 个音源，均未返回可下载结果；可能是音源接口暂时不可用，请稍后重试或换个关键词`;
    } else {
      message = '未搜到可下载结果，可能是音源接口暂时不可用，请稍后重试或换个关键词';
    }
    finishSearch(message, seq);
  }, attempt === 0 ? 400 : 600);
}

function finishSearch(message, seq) {
  if (seq !== state.searchSeq) return;   // 已被新搜索取代，不抢当前界面状态
  state.searchId = null;
  state.searchKeyword = '';
  clearTimeout(state.searchTimer);
  state.searchTimer = null;
  setHint(message);
}

function filteredResults() {
  const kw = $('#filter_input').value.trim().toLowerCase();
  if (!kw) return state.results;
  return state.results.filter((it) =>
    (it.title || '').toLowerCase().includes(kw) ||
    (it.artist || '').toLowerCase().includes(kw));
}

function sourceName(key) {
  return state.sources.get(key) || key || '-';
}

function formatSourceErrors(errors, limit = 3) {
  return Object.entries(errors || {})
    .slice(0, limit)
    .map(([key, text]) =>
      `${sourceName(key)}：${String(text).replace(/\s+/g, ' ').slice(0, 90)}`);
}

function makeTag(text) {
  if (!text || text === '-' || text === '未知') return null;
  const tag = document.createElement('span');
  tag.className = 'tag';
  tag.textContent = text;
  return tag;
}

function displayName(item) {
  const artist = item.artist && item.artist !== '-' ? item.artist : '';
  return artist ? artist + ' - ' + item.title : item.title;
}

function renderResults() {
  const list = $('#result_list');
  list.textContent = '';

  const items = filteredResults();
  $('#result_count').textContent = state.results.length
    ? `${items.length}/${state.results.length}`
    : '';

  const empty = $('#result_empty');
  empty.hidden = items.length > 0;
  if (!empty.hidden) {
    empty.textContent = state.results.length ? '没有匹配的结果' : '暂无结果';
  }

  const frag = document.createDocumentFragment();
  items.forEach((it) => frag.appendChild(buildResultItem(it)));
  list.appendChild(frag);
}

function buildResultItem(it) {
  const li = document.createElement('li');
  li.className = 'result-item';
  li.dataset.ref = it.ref;

  const main = document.createElement('div');
  main.className = 'result-main';

  const title = document.createElement('div');
  title.className = 'result-title';
  title.textContent = it.title || '未知';

  const meta = document.createElement('div');
  meta.className = 'result-meta';
  meta.textContent = it.artist && it.artist !== '-' ? it.artist : '未知歌手';

  main.append(title, meta);

  const tags = document.createElement('div');
  tags.className = 'tags';
  [makeTag(it.format), makeTag(it.size), makeTag(sourceName(it.source))]
    .filter(Boolean)
    .forEach((tag) => tags.appendChild(tag));

  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'btn primary download-btn';
  btn.textContent = '下载';
  btn.dataset.ref = it.ref;
  btn.setAttribute('aria-label', '下载 ' + displayName(it));

  li.append(main, tags, btn);
  return li;
}

$('#result_list').addEventListener('click', (e) => {
  const btn = e.target.closest('.download-btn');
  if (!btn) return;
  const item = state.results.find((it) => it.ref === btn.dataset.ref);
  if (item) enqueue(item, btn);
});

$('#result_list').addEventListener('contextmenu', (e) => {
  const li = e.target.closest('.result-item');
  if (!li) return;
  e.preventDefault();
  const item = state.results.find((it) => it.ref === li.dataset.ref);
  if (item) showMenu(e.clientX, e.clientY, item);
});

$('#filter_input').addEventListener('input', renderResults);

// ---------------------------------------------------------------------------
// 右键菜单
// ---------------------------------------------------------------------------

function showMenu(x, y, item) {
  const menu = $('#menu');
  menu.textContent = '';

  const btn = document.createElement('button');
  btn.type = 'button';
  btn.setAttribute('role', 'menuitem');
  btn.textContent = '下载：' + displayName(item);
  btn.addEventListener('click', () => {
    hideMenu();
    enqueue(item);
  });
  menu.appendChild(btn);

  menu.hidden = false;
  const rect = menu.getBoundingClientRect();
  const left = Math.max(8, Math.min(x, window.innerWidth - rect.width - 8));
  const top = Math.max(8, Math.min(y, window.innerHeight - rect.height - 8));
  menu.style.left = left + 'px';
  menu.style.top = top + 'px';
}

function hideMenu() {
  $('#menu').hidden = true;
}

document.addEventListener('click', (e) => {
  if (!e.target.closest('#menu')) hideMenu();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') hideMenu();
});
window.addEventListener('scroll', hideMenu, { passive: true });

// ---------------------------------------------------------------------------
// 加入下载队列
// ---------------------------------------------------------------------------

const pendingRefs = new Set();

async function enqueue(item, btn) {
  if (!item || pendingRefs.has(item.ref)) return;

  const last = state.recentRefs.get(item.ref) || 0;
  if (Date.now() - last < 1500) return;

  pendingRefs.add(item.ref);
  if (btn) {
    btn.disabled = true;
    btn.textContent = '加入中…';
  }

  try {
    const r = await api('POST', 'api/queue', { ref: item.ref });
    if (r.error) throw new Error(r.error);
    if (state.recentRefs.size > 200) state.recentRefs.clear();
    state.recentRefs.set(item.ref, Date.now());
    toast('已加入下载队列');
    pollQueue();
  } catch (err) {
    toast('加入失败：' + err.message, 'error');
  } finally {
    pendingRefs.delete(item.ref);
    if (btn && btn.isConnected) {
      btn.disabled = false;
      btn.textContent = '下载';
    }
  }
}

// ---------------------------------------------------------------------------
// 下载队列（1s 轮询，按 id 增量更新，避免整表闪烁）
// ---------------------------------------------------------------------------

function buildQueueItem() {
  const li = document.createElement('li');
  li.className = 'queue-item';

  const main = document.createElement('div');
  main.className = 'queue-main';

  const title = document.createElement('div');
  title.className = 'queue-title';

  const meta = document.createElement('div');
  meta.className = 'queue-meta';
  main.append(title, meta);

  const side = document.createElement('div');
  side.className = 'queue-side';

  const badge = document.createElement('span');
  badge.className = 'badge';

  const speed = document.createElement('span');
  speed.className = 'queue-speed';
  side.append(badge, speed);

  const progress = document.createElement('div');
  progress.className = 'progress';
  progress.setAttribute('role', 'progressbar');
  progress.setAttribute('aria-valuemin', '0');
  progress.setAttribute('aria-valuemax', '100');

  const bar = document.createElement('span');
  progress.appendChild(bar);

  const message = document.createElement('div');
  message.className = 'queue-msg';

  const path = document.createElement('div');
  path.className = 'queue-path';

  li.append(main, side, progress, message, path);
  li._parts = { title, meta, badge, speed, progress, bar, message, path };
  return li;
}

function updateQueueItem(li, it) {
  const p = li._parts;

  p.title.textContent = it.title || '未知';
  p.meta.textContent = [
    it.artist && it.artist !== '-' ? it.artist : '',
    sourceName(it.source),
    it.format && it.format !== '-' ? it.format : '',
  ].filter(Boolean).join(' · ');

  const status = it.status || '等待中';
  p.badge.className = 'badge state-' + (STATUS_CLASS[status] || 'pending');
  p.badge.textContent = status;

  p.speed.textContent = status === '下载中' ? (it.speed || '') : '';

  const progress = Number(it.progress);
  const showProgress = (status === '下载中' || status === '完成') &&
    Number.isFinite(progress) && progress >= 0;
  if (showProgress) {
    p.progress.hidden = false;
    p.progress.classList.toggle(
      'indeterminate', progress === 0 && status === '下载中');
    p.bar.style.width = Math.min(Math.max(progress, 0), 100) + '%';
    p.progress.setAttribute('aria-valuenow', String(progress));
  } else {
    p.progress.hidden = true;
    p.progress.removeAttribute('aria-valuenow');
  }

  p.message.textContent = it.message || '';

  const target = it.target_path || '';
  const showPath = status === '完成' && target;
  p.path.hidden = !showPath;
  if (showPath) {
    p.path.textContent = '已保存到：' + target;
    p.path.title = target;
  } else {
    p.path.textContent = '';
    p.path.removeAttribute('title');
  }
}

function renderQueue(items) {
  const list = $('#queue_list');
  const seen = new Set();

  items.forEach((it) => {
    const id = String(it.id);
    seen.add(id);
    let li = state.queueEls.get(id);
    if (!li) {
      li = buildQueueItem();
      state.queueEls.set(id, li);
      list.appendChild(li);
    }
    updateQueueItem(li, it);
  });

  state.queueEls.forEach((li, id) => {
    if (!seen.has(id)) {
      li.remove();
      state.queueEls.delete(id);
    }
  });

  $('#queue_empty').hidden = items.length > 0;
}

function renderHistory(items) {
  const list = $('#history_list');
  const seen = new Set();

  items.forEach((it) => {
    const id = String(it.id);
    seen.add(id);
    let li = state.historyEls.get(id);
    if (!li) {
      li = buildQueueItem();
      state.historyEls.set(id, li);
      list.appendChild(li);
    }
    updateQueueItem(li, it);
  });

  state.historyEls.forEach((li, id) => {
    if (!seen.has(id)) {
      li.remove();
      state.historyEls.delete(id);
    }
  });

  $('#history_empty').hidden = items.length > 0;
}

async function pollHistory() {
  if (document.hidden || state.historyBusy) return;
  state.historyBusy = true;
  try {
    const r = await api('GET', 'api/history?limit=100');
    renderHistory(r.items || []);
  } catch (_) {
    // api() 已经负责展示断线提示
  } finally {
    state.historyBusy = false;
  }
}

async function pollQueue() {
  if (document.hidden || state.queueBusy) return;
  state.queueBusy = true;
  try {
    const r = await api('GET', 'api/queue');
    renderQueue(r.items || []);
    if (!state.sources.size) loadConfig();
  } catch (_) {
    // api() 已经负责展示断线提示
  } finally {
    state.queueBusy = false;
  }
}

$('#btn_clear').addEventListener('click', async () => {
  try {
    await api('POST', 'api/queue/clear');
    await pollQueue();
    await pollHistory();
    toast('已移入下载历史');
  } catch (err) {
    toast('清除失败：' + err.message, 'error');
  }
});

$('#btn_clear_history').addEventListener('click', async () => {
  if (!window.confirm('确定清空全部下载历史吗？此操作不可恢复。')) return;
  try {
    await api('POST', 'api/history/clear');
    await pollHistory();
    toast('已清空下载历史');
  } catch (err) {
    toast('清空失败：' + err.message, 'error');
  }
});

// ---------------------------------------------------------------------------
// 启动
// ---------------------------------------------------------------------------

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) {
    pollQueue();
    pollHistory();
  }
});

loadConfig();
checkVersion();
pollQueue();
pollHistory();
setInterval(pollQueue, 1000);
setInterval(pollHistory, 5000);
setInterval(checkVersion, 30000);
