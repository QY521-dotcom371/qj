/* 青简 UI — vanilla JS, no build step. */
'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const state = {
  workspace: '',
  status: null,
  config: null,
  docs: [],
  jobs: [],
  view: 'search',
  lastSearch: null,
  searchSeq: 0,
  currentDoc: null,
  lastQuery: '',
  askController: null,
  lastAnswer: '',
  sessions: [],
  sessionId: null,
  sessionTitle: '',
  sessionMessages: [],
  sessionCollection: null,
  sessionCreating: null,
  sessionQuery: '',
};

let sessionSearchTimer = null;

const VIEW_TITLES = { search: '找答案', library: '书架', add: '添资料', settings: '布置与接入' };
const SUGGESTIONS = [
  '默认 embedding 模型是什么？',
  '视频片尾的落款单位',
  '亲是克服一切困难的信心',
  '周档案由哪个脚本生成',
];
const KIND_LABEL = {
  md: 'Markdown', markdown: 'Markdown', txt: '文本', pdf: 'PDF', docx: 'Word',
  url: '网页', video: '视频', audio: '音频',
};
const KIND_ICON = {
  md: 'i-file', markdown: 'i-file', txt: 'i-file', pdf: 'i-file', docx: 'i-file',
  url: 'i-globe', video: 'i-video', audio: 'i-audio',
};
const KIND_COLOR = {
  md: '#b3472d', markdown: '#b3472d', txt: '#8a7a5c', pdf: '#b23b33', docx: '#2e5d8a',
  url: '#2f6c5b', video: '#b27a2c', audio: '#6b5b9a',
};

function esc(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function basename(path) {
  return String(path || '').split(/[\\/]/).filter(Boolean).pop() || '';
}

function shortModel(name) {
  return String(name || '').split('/').filter(Boolean).pop() || '—';
}

function docStateTag(state) {
  if (state === 'changed') return '<span class="tag tag-warn">内容有更新</span>';
  if (state === 'missing') return '<span class="tag tag-danger">源文件不见了</span>';
  return '';
}

function jobDoneToast(job) {
  if (job.kind === 'sync') {
    const result = job.result || {};
    const updated = (result.indexed || []).length;
    const removed = (result.removed || []).length;
    const failed = (result.failed || []).length;
    if (!updated && !removed && !failed) return '检查完了，没有变化。';
    return `检查完了：更新 ${updated} 份，移除 ${removed} 份${failed ? `，${failed} 份没成` : ''}`;
  }
  const items = job.result?.items || [];
  const title = items.length === 1 ? (items[0].title || '资料') : `${items.length} 份资料`;
  return `收好了：${title}（${job.result?.total_chunks ?? 0} 段）`;
}

function jobResultLine(job) {
  if (job.kind === 'sync') {
    const result = job.result || {};
    const updated = (result.indexed || []).length;
    const removed = (result.removed || []).length;
    const failed = (result.failed || []).length;
    if (!updated && !removed && !failed) return '检查完了，没有变化。';
    return `更新 ${updated} 份，移除 ${removed} 份${failed ? `，${failed} 份没成` : ''}。`;
  }
  return `已经收进书架：${job.result?.total_chunks ?? 0} 段${job.result?.errors?.length ? `，${job.result.errors.length} 项没成` : ''}`;
}

function relPath(source) {
  if (!source) return '';
  const ws = String(state.workspace || '').replace(/\\/g, '/').replace(/\/+$/, '');
  const src = String(source).replace(/\\/g, '/');
  if (ws && src.toLowerCase().startsWith(ws.toLowerCase() + '/')) return src.slice(ws.length + 1);
  return src;
}

function fmtTime(seconds) {
  if (seconds == null || seconds === '') return '';
  const total = Math.max(0, Math.round(Number(seconds)));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (n) => String(n).padStart(2, '0');
  return hours ? `${hours}:${pad(minutes)}:${pad(secs)}` : `${pad(minutes)}:${pad(secs)}`;
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function plainSnippet(text) {
  return String(text || '')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/```[a-zA-Z0-9_-]*\n?|```/g, '')
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\*\*/g, '')
    .replace(/`/g, '')
    .replace(/^\s{0,3}#{1,6}\s*/gm, '')
    .replace(/^\s*[-*]\s+/gm, '· ')
    .replace(/\|/g, ' · ')
    .replace(/\n{2,}/g, ' · ')
    .replace(/\s+/g, ' ')
    .replace(/(?:·\s*){2,}/g, '· ')
    .trim();
}

function highlightText(text, query) {
  const safe = esc(text || '');
  const tokens = Array.from(new Set(
    String(query || '').split(/\s+/).map((t) => t.trim()).filter((t) => t.length >= 2)
  )).sort((a, b) => b.length - a.length);
  if (!tokens.length) return safe;
  const pattern = tokens.map((token) => escapeRegExp(esc(token))).join('|');
  return safe.replace(new RegExp(pattern, 'gi'), (match) => `<mark>${match}</mark>`);
}

function citationFor(item) {
  const parts = [`[qj:${item.chunk_id}]`];
  const src = item.source_rel || relPath(item.source);
  if (src) parts.push(src);
  if (item.heading) parts.push('§ ' + item.heading);
  if (item.page != null) parts.push('p.' + item.page);
  if (item.t_start != null) {
    const start = fmtTime(item.t_start);
    const end = item.t_end != null && item.t_end !== item.t_start ? '–' + fmtTime(item.t_end) : '';
    parts.push('@' + start + end);
  }
  return parts.join(' ');
}

async function api(path, options = {}) {
  const opts = { ...options };
  if (opts.body && !(opts.body instanceof FormData)) {
    opts.headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
  }
  const response = await fetch(path, opts);
  let data = null;
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try { data = await response.json(); } catch (error) { data = null; }
  } else {
    try { data = await response.text(); } catch (error) { data = null; }
  }
  if (!response.ok) {
    let message = (data && (data.detail || data.error || data.message)) || `出了点岔子（${response.status}）`;
    if (typeof message !== 'string') message = JSON.stringify(message);
    throw new Error(message);
  }
  return data;
}

function showToast(message, type = 'ok') {
  const toast = $('#toast');
  if (!toast) return;
  toast.textContent = message;
  toast.dataset.type = type;
  toast.classList.add('is-visible');
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.remove('is-visible'), 3200);
}

async function copyText(text, label = '出处') {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    showToast(`${label}已经抄好：` + (text.length > 64 ? text.slice(0, 64) + '…' : text));
  } catch (error) {
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    try { document.execCommand('copy'); } catch (err) { /* ignore */ }
    area.remove();
    showToast('已经抄好了');
  }
}

function applyTheme(theme) {
  const value = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.dataset.theme = value;
  const button = $('#theme-toggle');
  if (button) button.textContent = value === 'dark' ? '浅色模式' : '深色模式';
}

/* ------------------------------------------------------------------ rendering */

function renderSuggestions() {
  const wrap = $('#suggestions');
  if (!wrap) return;
  wrap.innerHTML = SUGGESTIONS.map((text) =>
    `<button class="suggestion" type="button" data-q="${esc(text)}">${esc(text)}</button>`
  ).join('');
}

function stopAsk() {
  if (state.askController) {
    try { state.askController.abort(); } catch (error) { /* ignore */ }
    state.askController = null;
  }
}

function renderSessionControls() {
  const sessionSelect = $('#session-select');
  const collectionSelect = $('#session-collection');
  if (sessionSelect) {
    const sessions = state.sessions || [];
    const options = ['<option value="">＋ 新对话</option>'];
    sessions.forEach((session) => {
      const title = session.title || '未命名对话';
      const matchTitle = session.match_snippet ? ` title="${esc(session.match_snippet)}"` : '';
      options.push(`<option value="${session.id}"${matchTitle}>${esc(title)}</option>`);
    });
    if (state.sessionId && !sessions.some((session) => Number(session.id) === Number(state.sessionId))) {
      options.push(`<option value="${state.sessionId}">当前对话</option>`);
    }
    sessionSelect.innerHTML = options.join('');
    sessionSelect.value = state.sessionId ? String(state.sessionId) : '';
  }
  if (collectionSelect) {
    const collections = Array.from(new Set((state.status && state.status.collections) || []));
    const current = state.sessionCollection || '';
    const options = ['<option value="">全部资料</option>'];
    collections.forEach((collection) => {
      options.push(`<option value="${esc(collection)}">${esc(collection)}</option>`);
    });
    if (current && !collections.includes(current)) {
      options.push(`<option value="${esc(current)}">${esc(current)}</option>`);
    }
    collectionSelect.innerHTML = options.join('');
    collectionSelect.value = current;
  }
  const remove = $('#session-delete');
  if (remove) remove.disabled = !state.sessionId;
  const rename = $('#session-rename');
  if (rename) rename.disabled = !state.sessionId;
}

function renderConversation() {
  const area = $('#conversation-area');
  if (!area) return;
  const messages = state.sessionMessages || [];
  if (!messages.length) {
    area.classList.add('hidden');
    area.innerHTML = '';
    return;
  }
  area.classList.remove('hidden');
  area.innerHTML = messages.map((message) => {
    if (message.role === 'user') {
      return `<div class="conv-turn is-user">
          <div class="conv-label">你</div>
          <div class="conv-text">${esc(message.content || '')}</div>
        </div>`;
    }
    const meta = message.meta || {};
    const status = meta.status || '';
    const statusText = status === 'answered'
      ? '已核对引用'
      : status === 'abstained'
        ? '资料不足，没有作答'
        : (meta.message || '');
    const content = message.content || meta.answer || meta.message || '';
    const bits = [];
    if (statusText) bits.push(`<span>${esc(statusText)}</span>`);
    if (meta.citations && meta.citations.length) bits.push(`<span>${meta.citations.length} 处引用</span>`);
    if (meta.model) bits.push(`<span class="mono">${esc(meta.model)}</span>`);
    const body = content
      ? (status === 'answered' || status === 'abstained' || status === 'unverified'
          ? renderAnswerText(content)
          : esc(content))
      : '<span class="muted">（没有作答）</span>';
    return `<div class="conv-turn">
        <div class="conv-label">青简</div>
        <div class="conv-answer">${body}</div>
        ${bits.length ? `<div class="conv-meta">${bits.join('')}</div>` : ''}
      </div>`;
  }).join('');
}

async function loadSessions() {
  try {
    const query = (state.sessionQuery || '').trim();
    const suffix = query ? '?q=' + encodeURIComponent(query) : '';
    const data = await api('/api/sessions' + suffix);
    state.sessions = data.sessions || [];
    const current = state.sessions.find((session) => Number(session.id) === Number(state.sessionId));
    if (current) state.sessionTitle = current.title || state.sessionTitle;
    renderSessionControls();
  } catch (error) {
    // Sessions are additive; a transient failure should not block search.
  }
}

async function refreshSessionMessages() {
  if (!state.sessionId) return;
  const id = state.sessionId;
  const data = await api('/api/sessions/' + id);
  if (state.sessionId !== id) return;
  state.sessionMessages = data.messages || [];
  if (data.session) {
    state.sessionCollection = data.session.collection || null;
    state.sessionTitle = data.session.title || state.sessionTitle;
  }
  renderConversation();
  renderSessionControls();
}

async function loadSession(sessionId) {
  stopAsk();
  state.searchSeq += 1;
  try {
    const data = await api('/api/sessions/' + sessionId);
    state.sessionId = Number(sessionId);
    state.sessionMessages = data.messages || [];
    state.sessionTitle = data.session && data.session.title ? data.session.title : '';
    state.sessionCollection = data.session && data.session.collection ? data.session.collection : null;
    const area = $('#results-area');
    if (area) area.innerHTML = '';
    renderSessionControls();
    renderConversation();
  } catch (error) {
    showToast('会话打不开：' + error.message, 'error');
    await loadSessions();
  }
}

async function ensureSession() {
  if (state.sessionId) return state.sessionId;
  if (state.sessionCreating) return state.sessionCreating;
  state.sessionCreating = (async () => {
    const data = await api('/api/sessions', {
      method: 'POST',
      body: JSON.stringify({ collection: state.sessionCollection || null }),
    });
    const session = data.session;
    if (!session) throw new Error('后台没有返回会话');
    state.sessionId = Number(session.id);
    state.sessionTitle = session.title || '';
    state.sessionMessages = [];
    await loadSessions();
    renderSessionControls();
    renderConversation();
    return state.sessionId;
  })();
  try {
    return await state.sessionCreating;
  } finally {
    state.sessionCreating = null;
  }
}

function startNewSession() {
  stopAsk();
  state.searchSeq += 1;
  state.sessionId = null;
  state.sessionTitle = '';
  state.sessionMessages = [];
  state.sessionQuery = '';
  const search = $('#session-search');
  if (search) search.value = '';
  const area = $('#results-area');
  if (area) area.innerHTML = '';
  renderConversation();
  renderSessionControls();
  const input = $('#search-input');
  if (input) input.focus();
}

async function changeSessionCollection() {
  const select = $('#session-collection');
  const collection = select && select.value ? select.value : null;
  const previous = state.sessionCollection;
  state.sessionCollection = collection;
  if (!state.sessionId) {
    renderSessionControls();
    return;
  }
  try {
    const data = await api('/api/sessions/' + state.sessionId, {
      method: 'PATCH',
      body: JSON.stringify({ collection }),
    });
    state.sessionCollection = data.session ? (data.session.collection || null) : collection;
    await loadSessions();
    renderSessionControls();
    showToast(collection ? `这个会话只看「${collection}」。` : '这个会话看全部资料。');
  } catch (error) {
    state.sessionCollection = previous;
    renderSessionControls();
    showToast('资料范围没改成：' + error.message, 'error');
  }
}

async function renameCurrentSession() {
  if (!state.sessionId) return;
  const current = (state.sessions || []).find((session) => Number(session.id) === Number(state.sessionId));
  const currentTitle = (current && current.title) || state.sessionTitle || '';
  const value = window.prompt('会话名称', currentTitle || '未命名对话');
  if (value === null) return;
  const title = value.trim();
  if (!title) {
    showToast('会话名称不能为空。', 'error');
    return;
  }
  try {
    await api('/api/sessions/' + state.sessionId, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    });
    state.sessionTitle = title;
    await loadSessions();
    renderSessionControls();
    showToast('会话已重命名。');
  } catch (error) {
    showToast('没改成：' + error.message, 'error');
  }
}

async function deleteCurrentSession() {
  if (!state.sessionId) return;
  if (!window.confirm('删除当前会话和全部对话记录？')) return;
  try {
    await api('/api/sessions/' + state.sessionId, { method: 'DELETE' });
    state.sessionId = null;
    state.sessionTitle = '';
    state.sessionMessages = [];
    const area = $('#results-area');
    if (area) area.innerHTML = '';
    renderConversation();
    await loadSessions();
    renderSessionControls();
    showToast('会话删掉了。');
  } catch (error) {
    showToast('没删成：' + error.message, 'error');
  }
}

function renderChrome() {
  const status = state.status;
  if (!status) return;
  const chip = $('#workspace-chip');
  if (chip) { chip.textContent = status.workspace || ''; chip.title = status.workspace || ''; }
  const stalePill = $('#pill-stale');
  if (stalePill) {
    const parts = [];
    if (status.stale) parts.push(`${status.stale} 份待更新`);
    if (status.missing) parts.push(`${status.missing} 份源文件不见了`);
    stalePill.textContent = parts.join(' · ');
    stalePill.classList.toggle('hidden', !parts.length);
  }
  const docsPill = $('#pill-docs');
  if (docsPill) docsPill.textContent = `${status.docs} 份资料 · ${status.chunks} 段`;
  const modelPill = $('#pill-model');
  if (modelPill) modelPill.textContent = shortModel(status.embed_model);
  const rerankPill = $('#pill-rerank');
  if (rerankPill) {
    rerankPill.textContent = status.rerank ? '重排 · 开' : '重排 · 关';
    rerankPill.classList.toggle('is-on', !!status.rerank);
  }
  const navCount = $('#nav-doc-count');
  if (navCount) navCount.textContent = status.docs ? String(status.docs) : '';
}

function renderLibrary() {
  const grid = $('#doc-grid');
  const empty = $('#library-empty');
  if (!grid) return;
  const docs = state.docs || [];
  const filterInput = $('#doc-filter');
  const needle = filterInput ? String(filterInput.value || '').trim().toLowerCase() : '';
  if (!docs.length) {
    grid.innerHTML = '';
    if (empty) {
      empty.innerHTML = `<h3>书架还空着</h3><p>放一份文档或视频进来，我替你收好、编目、建索引。</p><button class="btn btn-primary" type="button" data-goto="add">去添资料</button>`;
      empty.classList.remove('hidden');
    }
    return;
  }
  const docsToShow = !needle ? docs : docs.filter((doc) => {
    const haystack = `${doc.title || ''} ${doc.source_rel || ''} ${doc.source || ''} ${doc.kind || ''} ${KIND_LABEL[doc.kind] || ''}`.toLowerCase();
    return haystack.includes(needle);
  });
  if (!docsToShow.length) {
    grid.innerHTML = '';
    if (empty) {
      empty.innerHTML = `<h3>这格书架上没找着</h3><p>换个词试试，或者把筛选清掉。</p><button class="btn btn-ghost" type="button" id="clear-doc-filter">清空筛选</button>`;
      empty.classList.remove('hidden');
    }
    return;
  }
  if (empty) empty.classList.add('hidden');
  grid.innerHTML = docsToShow.map((doc) => {
    const rel = doc.source_rel || relPath(doc.source);
    const color = KIND_COLOR[doc.kind] || '#7c7363';
    const icon = KIND_ICON[doc.kind] || 'i-file';
    const kind = KIND_LABEL[doc.kind] || doc.kind || '';
    const updated = (doc.updated_at || '').slice(0, 10);
    const stateTag = docStateTag(doc.state);
    return `<article class="doc-card" style="--kind:${color}">
      <div class="doc-top">
        <span class="doc-kind"><svg class="icon"><use href="#${icon}"></use></svg>${esc(kind)}</span>
        <span class="doc-chunks">${doc.chunks} 段</span>
      </div>
      <h3 class="doc-title">${esc(doc.title || '未命名资料')}</h3>
      <div class="doc-path mono" title="${esc(doc.source)}">${esc(rel)}</div>
      ${stateTag ? `<div class="doc-state">${stateTag}</div>` : ''}
      <div class="doc-foot"><span>${esc(doc.collection || 'default')}</span><span>${esc(updated)}</span></div>
      <div class="doc-actions">
        <button class="btn btn-ghost btn-sm" type="button" data-doc-open="${doc.id}">打开</button>
        <button class="btn btn-ghost btn-sm" type="button" data-doc-search="${doc.id}">搜一搜</button>
      </div>
    </article>`;
  }).join('');
}

async function loadMcpSnippet() {
  const target = $('#mcp-snippet');
  if (!target) return;
  try {
    const data = await api('/api/mcp-snippet');
    target.textContent = data.snippet || '';
  } catch (error) {
    target.textContent = '没拿到 MCP 配置：' + error.message;
  }
}

function renderSettings() {
  const status = state.status;
  const config = state.config;
  if (!status || !config) return;

  const toggle = $('#rerank-toggle');
  if (toggle) toggle.checked = !!config.rerank;
  const topN = $('#rerank-top-n');
  if (topN && document.activeElement !== topN) topN.value = config.rerank_top_n ?? 10;
  const answerRerank = $('#answer-rerank-toggle');
  if (answerRerank) answerRerank.checked = !!config.answer_rerank;
  const queryRewrite = $('#query-rewrite-toggle');
  if (queryRewrite) queryRewrite.checked = config.answer_query_rewrite !== false;
  const semanticLoose = $('#semantic-loose-toggle');
  if (semanticLoose) semanticLoose.checked = config.answer_semantic_loose !== false;

  const llmBase = $('#llm-base-url');
  if (llmBase && document.activeElement !== llmBase) llmBase.value = config.llm_base_url || '';
  const llmModel = $('#llm-model');
  if (llmModel && document.activeElement !== llmModel) llmModel.value = config.llm_model || '';
  const llmEnv = $('#llm-api-key-env');
  if (llmEnv && document.activeElement !== llmEnv) llmEnv.value = config.llm_api_key_env || 'QJ_LLM_API_KEY';
  const llmAuth = $('#llm-auth-mode');
  if (llmAuth) llmAuth.value = config.llm_auth_mode === 'dsh-account' ? 'dsh-account' : 'bearer';
  const llmChip = $('#llm-state-chip');
  if (llmChip) {
    llmChip.textContent = config.llm_configured ? '已配置' : '未配置';
    llmChip.classList.toggle('is-on', !!config.llm_configured);
  }
  const llmKeyState = $('#llm-key-state');
  if (llmKeyState) {
    llmKeyState.textContent = config.llm_key_configured
      ? '凭据：环境变量已设置'
      : '凭据：环境变量未设置（本地模型可留空）';
  }
  const envName = $('#llm-env-name');
  if (envName) envName.textContent = config.llm_api_key_env || 'QJ_LLM_API_KEY';
  const submit = $('#search-submit');
  if (submit) submit.textContent = config.llm_configured ? '问一问' : '找找看';

  const info = [
    ['嵌入模型', config.embed_model],
    ['听写模型', `${config.whisper_model || '—'} · ${config.whisper_language || 'zh'}`],
    ['重排', `${config.rerank ? '开着' : '关着'} · ${shortModel(config.rerank_model || '')}`],
    ['抽帧间隔', `${config.video_frame_interval ?? '—'} 秒`],
    ['模型缓存', config.embed_cache || '—'],
  ];
  const infoBox = $('#model-info');
  if (infoBox) {
    infoBox.innerHTML = info.map(([key, value]) =>
      `<dt>${esc(key)}</dt><dd>${esc(value)}</dd>`
    ).join('');
  }

  const agentsOn = !!(status.injection && status.injection.agents_block);
  const skillOn = !!(status.injection && status.injection.skill);
  const dotAgents = $('#dot-agents');
  if (dotAgents) dotAgents.classList.toggle('is-on', agentsOn);
  const agentsState = $('#agents-state');
  if (agentsState) agentsState.textContent = agentsOn ? '已写好' : '还没写';
  const dotSkill = $('#dot-skill');
  if (dotSkill) dotSkill.classList.toggle('is-on', skillOn);
  const skillState = $('#skill-state');
  if (skillState) skillState.textContent = skillOn ? '已装好' : '还没装';

  loadMcpSnippet();
}

function renderResults(data, query) {
  const area = $('#results-area');
  if (!area) return;
  const results = data.results || [];
  if (!results.length) {
    const noteText = data.note === 'low_confidence'
      ? '我拿不太准：资料里可能没直接说这件事。换个说法，或者添一份新资料试试。'
      : data.note === 'no_vectors'
        ? '这会儿没有可用的语义索引，词也没对上。'
        : '换个说法，或者少几个限定词，我再翻翻。';
    area.innerHTML = `<div class="empty-state">
      <div class="eyebrow">这回没翻到</div>
      <h3>没找着这一段</h3>
      <p>${noteText}</p>
      <div class="note-chip">note · ${esc(data.note || 'no_results')}</div>
      <button class="btn btn-ghost btn-sm" type="button" data-goto="add">去添资料</button>
    </div>`;
    return;
  }
  const note = data.note ? `<span class="note-chip">${esc(data.note)}</span>` : '';
  const cards = results.map((item, index) => resultCard(item, index, query)).join('');
  area.innerHTML = `<div class="results-meta"><span>翻到了 <strong>${results.length}</strong> 段相关的内容</span>${note}</div>${cards}`;
}

function resultCard(item, index, query) {
  const src = item.source_rel || relPath(item.source);
  const heading = item.heading ? `<span class="tag">§ ${esc(item.heading)}</span>` : '';
  const page = item.page != null ? `<span class="tag">p.${item.page}</span>` : '';
  let time = '';
  if (item.t_start != null) {
    const end = item.t_end != null && item.t_end !== item.t_start ? '–' + fmtTime(item.t_end) : '';
    time = `<span class="tag tag-time">${esc(fmtTime(item.t_start) + end)}</span>`;
  }
  const matched = item.matched || [];
  const tags = [];
  if (matched.includes('fts')) tags.push('<span class="tag tag-align">全文</span>');
  if (matched.includes('vec')) tags.push('<span class="tag tag-align">语义</span>');
  if (item.rerank_score != null) tags.push('<span class="tag tag-align">重排</span>');
  const kind = KIND_LABEL[item.kind] || item.kind || '';
  const score = item.rerank_score != null
    ? `重排 ${Number(item.rerank_score).toFixed(2)}`
    : item.vector_score != null
      ? `语义 ${Number(item.vector_score).toFixed(2)}`
      : `融合 ${Number(item.score || 0).toFixed(3)}`;
  return `<article class="result-card" data-chunk="${item.chunk_id}">
    <div class="result-index">${String(index + 1).padStart(2, '0')}</div>
    <div class="result-main">
      <div class="result-meta">
        <span class="tag tag-id">[qj:${item.chunk_id}]</span>
        <span class="tag tag-source" title="${esc(src)}">${esc(basename(src))}</span>
        ${heading}${page}${time}
        <span class="tag tag-kind">${esc(kind)}</span>
        ${tags.join('')}
      </div>
      <p class="result-text">${highlightText(plainSnippet(item.snippet || item.text || ''), query)}</p>
      <div class="result-actions">
        <button class="btn btn-ghost btn-sm" type="button" data-action="open" data-chunk="${item.chunk_id}">
          <svg class="icon"><use href="#i-arrow"></use></svg>看原文
        </button>
        <button class="btn btn-ghost btn-sm" type="button" data-action="copy" data-chunk="${item.chunk_id}">
          <svg class="icon"><use href="#i-copy"></use></svg>复制出处
        </button>
        <span class="result-score mono">${esc(score)}</span>
      </div>
    </div>
  </article>`;
}

function skeletonCards() {
  return Array.from({ length: 3 }, () => `
    <div class="result-card skeleton-card" aria-hidden="true">
      <div class="result-index"><span class="sk-dot"></span></div>
      <div class="result-main">
        <div class="sk-line sk-meta"></div>
        <div class="sk-line sk-title"></div>
        <div class="sk-line"></div>
        <div class="sk-line short"></div>
      </div>
    </div>`).join('');
}

/* -------------------------------------------------------------------- actions */

function showView(name) {
  if (!VIEW_TITLES[name]) return;
  state.view = name;
  $$('.nav-item').forEach((button) => button.classList.toggle('is-active', button.dataset.view === name));
  $$('.view').forEach((section) => section.classList.toggle('is-active', section.id === 'view-' + name));
  const title = $('#view-title');
  if (title) title.textContent = VIEW_TITLES[name];
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function llmConfigured() {
  return !!(state.config && (
    state.config.llm_configured
    || (state.config.llm_base_url && state.config.llm_model)
  ));
}

function renderAnswerText(text) {
  const pieces = String(text || '').split(/(\[qj:\d+\])/g);
  return pieces.map((piece) => {
    const match = piece.match(/^\[qj:(\d+)\]$/);
    if (match) {
      return `<button class="answer-cite" type="button" data-action="open" data-chunk="${match[1]}" title="打开这句的出处">[qj:${match[1]}]</button>`;
    }
    return esc(piece)
      .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`\n]+)`/g, '<code>$1</code>');
  }).join('');
}

function evidenceCards(results, query) {
  return (results || []).map((item, index) => resultCard(item, index, query)).join('');
}

function renderAskLoading() {
  const area = $('#results-area');
  if (!area) return;
  area.innerHTML = `<div class="answer-panel">
      <div class="answer-head">
        <span class="answer-label">青简答</span>
        <span class="answer-status">检索资料中…</span>
      </div>
      <div class="answer-body"><span class="answer-loading"><span class="spinner"></span>正在翻资料，然后组织答案…</span></div>
    </div>` + skeletonCards();
}

function renderAskStreaming(data, query) {
  const area = $('#results-area');
  if (!area) return;
  const results = data.results || [];
  const note = data.note ? `<span class="note-chip">${esc(data.note)}</span>` : '';
  area.innerHTML = `<div class="answer-panel">
      <div class="answer-head">
        <span class="answer-label">青简答</span>
        <span class="answer-status" id="answer-status">正在作答…</span>
      </div>
      <div class="answer-body is-draft" id="answer-body" aria-live="polite"><span class="answer-loading"><span class="spinner"></span>正在组织答案…</span></div>
      <div class="answer-foot">
        <button class="btn btn-ghost btn-sm" type="button" data-answer-stop>停止作答</button>
        <span class="hint">答案带着 [qj:id] 出处，引用校验收尾中。</span>
      </div>
    </div>
    <div class="results-meta"><span>依据 · 翻到 <strong>${results.length}</strong> 段相关的资料</span>${note}</div>
    ${evidenceCards(results, query)}`;
}

function updateAnswerDraft(text) {
  const body = $('#answer-body');
  if (!body) return;
  body.classList.add('is-draft');
  body.textContent = text;
  const status = $('#answer-status');
  if (status) status.textContent = '作答中…';
}

function renderAskFallback(data, query) {
  const area = $('#results-area');
  if (!area) return;
  const results = data.results || [];
  const message = data.message || '暂时只显示检索结果。';
  const note = data.note ? `<span class="note-chip">${esc(data.note)}</span>` : '';
  state.lastSearch = { query, results, note: data.note || null };
  if (!results.length) {
    area.innerHTML = `<div class="answer-note"><strong>先看证据</strong> · ${esc(message)}</div>
      <div class="empty-state">
        <div class="eyebrow">这回没翻到</div>
        <h3>没找着这一段</h3>
        <p>换个说法，或者添一份新资料试试。</p>
      </div>`;
    return;
  }
  area.innerHTML = `<div class="answer-note"><strong>先看证据</strong> · ${esc(message)}</div>
    <div class="results-meta"><span>翻到了 <strong>${results.length}</strong> 段相关的内容</span>${note}</div>
    ${evidenceCards(results, query)}`;
}

function renderAskFinal(data, query) {
  const area = $('#results-area');
  if (!area) return;
  if (!['answered', 'abstained'].includes(data.status)) {
    renderAskFallback(data, query);
    return;
  }
  const results = data.results || [];
  const citations = data.citations || [];
  const abstained = data.status === 'abstained';
  const note = data.note ? `<span class="note-chip">${esc(data.note)}</span>` : '';
  const meta = [];
  if (!abstained) meta.push(`<span>${citations.length} 处引用</span>`);
  if (!abstained) meta.push('<button class="btn btn-ghost btn-sm" type="button" data-copy-answer>复制回答</button>');
  meta.push('<button class="btn btn-ghost btn-sm" type="button" data-retry-ask>重新作答</button>');
  if (data.model) meta.push(`<span class="mono muted">${esc(data.model)}</span>`);
  if (data.latency_ms != null) meta.push(`<span class="mono muted">${Number(data.latency_ms).toFixed(0)} ms</span>`);
  const evidence = results.length
    ? `<div class="results-meta"><span>${abstained ? '相关资料' : '依据'} · 翻到 <strong>${results.length}</strong> 段</span>${note}</div>${evidenceCards(results, query)}`
    : '';
  state.lastSearch = { query, results, note: data.note || null };
  state.lastAnswer = abstained ? '' : (data.answer || '');
  area.innerHTML = `<div class="answer-panel">
      <div class="answer-head">
        <span class="answer-label">青简答</span>
        <span class="answer-status">${abstained ? '资料不足，没有作答' : '已核对引用'}</span>
      </div>
      <div class="answer-body">${renderAnswerText(data.answer || '')}</div>
      <div class="answer-foot">${meta.join('')}</div>
    </div>${evidence}`;
}

async function searchOnly(text, seq) {
  const area = $('#results-area');
  if (area) {
    area.innerHTML = `<div class="results-meta"><span class="spinner"></span><span>正在翻资料，找「${esc(text)}」…</span></div>` + skeletonCards();
  }
  try {
    const data = await api('/api/search', {
      method: 'POST',
      body: JSON.stringify({ query: text, top: 6, collection: state.sessionCollection || null }),
    });
    if (seq !== state.searchSeq) return;
    state.lastSearch = data;
    renderResults(data, text);
  } catch (error) {
    if (seq !== state.searchSeq) return;
    if (area) {
      area.innerHTML = `<div class="empty-state"><div class="eyebrow">翻不动了</div><h3>出了点岔子</h3><p>${esc(error.message)}</p></div>`;
    }
  }
}

async function doAsk(text, seq, sessionId = state.sessionId) {
  renderAskLoading();
  if (sessionId) {
    state.sessionMessages = [...(state.sessionMessages || []), { role: 'user', content: text }];
    renderConversation();
  }
  const controller = new AbortController();
  state.askController = controller;
  let evidence = [];
  let draft = '';
  let sawDone = false;
  try {
    const response = await fetch('/api/ask/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify({ query: text, top: 10, session_id: sessionId || null }),
      signal: controller.signal,
    });
    if (!response.ok) {
      let message = `问答接口出了岔子（${response.status}）`;
      try {
        const payload = await response.json();
        if (payload && payload.detail) message = payload.detail;
      } catch (error) { /* ignore */ }
      throw new Error(message);
    }
    if (!response.body) throw new Error('浏览器不支持流式响应');
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    const handleEvent = (event, data) => {
      if (seq !== state.searchSeq) return;
      if (event === 'evidence') {
        evidence = data.results || [];
        state.lastSearch = { query: text, results: evidence, note: data.note || null };
        if (evidence.length) renderAskStreaming(data, text);
      } else if (event === 'token') {
        draft += data.text || '';
        updateAnswerDraft(draft);
      } else if (event === 'done') {
        sawDone = true;
        if (state.askController === controller) state.askController = null;
        renderAskFinal(data, text);
        if (sessionId) {
          refreshSessionMessages().catch(() => {});
          loadSessions().catch(() => {});
        }
      }
    };
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let split;
      while ((split = buffer.indexOf('\n\n')) !== -1) {
        const block = buffer.slice(0, split);
        buffer = buffer.slice(split + 2);
        let event = 'message';
        const dataLines = [];
        block.split('\n').forEach((line) => {
          if (line.startsWith('event:')) event = line.slice(6).trim();
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
        });
        if (!dataLines.length) continue;
        let payload = null;
        try { payload = JSON.parse(dataLines.join('\n')); } catch (error) { continue; }
        handleEvent(event, payload);
      }
    }
    if (seq !== state.searchSeq) return;
    if (!sawDone) throw new Error('问答流中断了');
  } catch (error) {
    if (seq !== state.searchSeq) return;
    if (error && error.name === 'AbortError') {
      if (evidence.length) {
        renderAskFallback({ status: 'error', results: evidence, message: '已停止作答，先看检索结果。' }, text);
      }
      if (sessionId) {
        refreshSessionMessages().catch(() => {});
        loadSessions().catch(() => {});
      }
      return;
    }
    if (evidence.length) {
      renderAskFallback({ status: 'error', results: evidence, message: '问答没有完成，先看检索结果。' }, text);
    } else {
      showToast('问答没成：' + error.message, 'error');
      await searchOnly(text, seq);
    }
    if (sessionId) {
      refreshSessionMessages().catch(() => {});
      loadSessions().catch(() => {});
    }
  } finally {
    if (state.askController === controller) state.askController = null;
  }
}

async function doSearch(query) {
  const text = String(query || '').trim();
  const input = $('#search-input');
  if (!text) { if (input) input.focus(); return; }
  showView('search');
  if (input) input.value = text;
  state.lastQuery = text;
  const seq = ++state.searchSeq;
  if (state.askController) {
    try { state.askController.abort(); } catch (error) { /* ignore */ }
    state.askController = null;
  }
  if (llmConfigured()) {
    try {
      const sessionId = await ensureSession();
      if (seq !== state.searchSeq) return;
      await doAsk(text, seq, sessionId);
    } catch (error) {
      if (seq !== state.searchSeq) return;
      showToast('开新对话没成：' + error.message, 'error');
      await searchOnly(text, seq);
    }
  } else {
    await searchOnly(text, seq);
  }
}

async function openChunk(chunkId) {
  try {
    const chunk = await api('/api/chunk/' + chunkId);
    showDetail(chunk);
  } catch (error) {
    showToast('翻不开这一段：' + error.message, 'error');
  }
}

function showDetail(chunk) {
  const dialog = $('#detail-dialog');
  const title = $('#detail-title');
  const body = $('#detail-body');
  if (!dialog || !title || !body) return;
  title.textContent = chunk.title || '原文片段';
  const isVideo = chunk.kind === 'video';
  const isAudio = chunk.kind === 'audio';
  const isMedia = isVideo || isAudio;
  const source = chunk.source_rel || relPath(chunk.source);
  const mediaUrl = '/api/media?path=' + encodeURIComponent(chunk.source);
  const timeLabel = chunk.t_start != null
    ? '@' + fmtTime(chunk.t_start) + (chunk.t_end != null && chunk.t_end !== chunk.t_start ? '–' + fmtTime(chunk.t_end) : '')
    : '';
  const mediaHtml = isMedia
    ? `<div class="media-wrap">${isVideo
        ? `<video id="detail-media" controls preload="metadata" playsinline src="${mediaUrl}"></video>`
        : `<audio id="detail-media" controls preload="metadata" src="${mediaUrl}"></audio>`}</div>`
    : '';
  const metaHtml = `<div class="detail-meta">
      <span class="tag tag-id">[qj:${chunk.chunk_id}]</span>
      ${chunk.heading ? `<span class="tag">§ ${esc(chunk.heading)}</span>` : ''}
      ${chunk.page != null ? `<span class="tag">p.${chunk.page}</span>` : ''}
      ${timeLabel ? `<span class="tag tag-time">${esc(timeLabel)}</span>` : ''}
      <span class="tag">${esc(KIND_LABEL[chunk.kind] || chunk.kind || '')}</span>
    </div>
    <div class="detail-source mono">${esc(source)}</div>`;
  body.innerHTML = `
    ${mediaHtml}
    ${metaHtml}
    <div class="chunk-text">${esc(chunk.text || '')}</div>
    <div class="result-actions">
      <button class="btn btn-ghost btn-sm" type="button" id="detail-copy">
        <svg class="icon"><use href="#i-copy"></use></svg>复制出处
      </button>
      ${isMedia ? `<a class="btn btn-ghost btn-sm" href="${mediaUrl}" target="_blank" rel="noreferrer">打开原文件</a>` : ''}
    </div>`;
  if (!dialog.open) dialog.showModal();
  const media = $('#detail-media');
  if (media) {
    const target = chunk.t_start;
    const seek = () => {
      if (target != null) {
        try { media.currentTime = Math.max(0, Number(target)); } catch (error) { /* ignore */ }
      }
    };
    media.addEventListener('loadedmetadata', seek, { once: true });
    if (media.readyState >= 1) seek();
  }
  const copy = $('#detail-copy');
  if (copy) copy.addEventListener('click', () => copyText(citationFor(chunk)));
}

function renderJobs() {
  const list = $('#jobs-list');
  if (!list) return;
  if (!state.jobs.length) {
    list.innerHTML = '<div class="muted">手上没活儿，案头清清爽爽。</div>';
    return;
  }
  const statusText = { queued: '排队中', running: '正在忙', uploading: '上传中', done: '收好了', error: '没成' };
  list.innerHTML = state.jobs.slice(0, 8).map((job) => {
    const active = ['queued', 'running', 'uploading'].includes(job.status);
    const cls = job.status === 'error' ? 'is-error' : job.status === 'done' ? 'is-done' : '';
    const detail = job.status === 'done'
      ? jobResultLine(job)
      : job.status === 'error'
        ? (job.error || job.message || '没成')
        : (job.message || '正在忙…');
    const elapsed = job.elapsed_s != null ? `${job.elapsed_s}s` : '';
    return `<div class="job-card ${cls}">
      <div class="job-head">
        <span class="job-label">${esc(job.label || job.id)}</span>
        <span class="job-status">${esc(statusText[job.status] || job.status)}${elapsed ? ' · ' + esc(elapsed) : ''}</span>
      </div>
      <div class="job-detail">${esc(detail)}</div>
      ${active ? '<div class="job-bar"><span></span></div>' : ''}
    </div>`;
  }).join('');
}

function addJob(id, label, onDone) {
  if (!id) return;
  state.jobs = state.jobs.filter((job) => job.id !== id);
  state.jobs.unshift({ id, label: label || id, status: 'queued', message: '排队中', elapsed_s: 0 });
  renderJobs();
  pollJob(id, onDone);
}

async function pollJob(id, onDone) {
  const job = state.jobs.find((item) => item.id === id);
  if (!job) return;
  try {
    const data = await api('/api/jobs/' + encodeURIComponent(id));
    Object.assign(job, data);
    renderJobs();
    if (data.status === 'done') {
      showToast(jobDoneToast(data));
      await refreshAll();
      if (typeof onDone === 'function') {
        try { await onDone(job); } catch (error) { showToast(error.message, 'error'); }
      }
      return;
    }
    if (data.status === 'error') {
      showToast('没成：' + (data.error || '入库失败'), 'error');
      if (typeof onDone === 'function') {
        try { await onDone(job); } catch (error) { showToast(error.message, 'error'); }
      }
      return;
    }
  } catch (error) {
    job.status = 'error';
    job.message = error.message;
    job.error = error.message;
    renderJobs();
    showToast('没成：' + error.message, 'error');
    if (typeof onDone === 'function') {
      try { await onDone(job); } catch (err) { showToast(err.message, 'error'); }
    }
    return;
  }
  setTimeout(() => pollJob(id, onDone), 800);
}

function uploadFile(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/upload');
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch (error) { data = null; }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(data || {});
      } else {
        reject(new Error((data && (data.detail || data.message)) || `上传没成（${xhr.status}）`));
      }
    };
    xhr.onerror = () => reject(new Error('上传没成：网络没接上'));
    const form = new FormData();
    form.append('file', file);
    xhr.send(form);
  });
}

async function uploadFiles(files) {
  for (const file of files) {
    const localId = 'upload-' + Math.random().toString(36).slice(2, 8);
    const job = {
      id: localId, label: `上传 ${file.name}`, status: 'uploading', message: '上传中…', elapsed_s: null,
    };
    state.jobs.unshift(job);
    renderJobs();
    try {
      const result = await uploadFile(file, (percent) => {
        job.message = `上传 ${percent}%`;
        renderJobs();
      });
      state.jobs = state.jobs.filter((item) => item.id !== localId);
      addJob(result.job_id, `收进书架：${result.filename || file.name}`);
    } catch (error) {
      job.status = 'error';
      job.message = error.message;
      job.error = error.message;
      renderJobs();
      showToast(error.message, 'error');
    }
  }
}

async function openDocument(docId, focusSearch = false) {
  try {
    const doc = await api('/api/docs/' + docId);
    state.currentDoc = doc;
    renderDocDialog(doc, '', doc.chunks || [], focusSearch);
  } catch (error) {
    showToast('打不开这一卷：' + error.message, 'error');
  }
}

async function docSearch(doc, query) {
  renderDocDialog(doc, query, [], true, true);
  try {
    const data = await api('/api/search', {
      method: 'POST',
      body: JSON.stringify({ query, top: 20, doc_id: doc.id }),
    });
    renderDocDialog(doc, query, data.results || [], true);
  } catch (error) {
    showToast('这卷里没翻成：' + error.message, 'error');
    renderDocDialog(doc, query, doc.chunks || [], true);
  }
}

async function reindexDocument(doc) {
  const button = $('#doc-reindex-btn');
  if (button) {
    button.disabled = true;
    button.textContent = '重建中…';
  }
  try {
    const result = await api(`/api/docs/${doc.id}/reindex`, { method: 'POST' });
    showToast('开始重建索引，好了我再翻开这一卷。');
    addJob(result.job_id, '重建 ' + (doc.title || '资料'), async () => {
      if (document.querySelector('#doc-dialog')?.open) {
        await openDocument(doc.id, false);
      }
    });
  } catch (error) {
    showToast('没建成：' + error.message, 'error');
    if (button) {
      button.disabled = false;
      button.textContent = doc.kind === 'url' ? '重新抓取' : '重建索引';
    }
  }
}

function renderDocDialog(doc, query, items, focusSearch = false, loading = false) {
  const dialog = $('#doc-dialog');
  const title = $('#doc-dialog-title');
  const body = $('#doc-dialog-body');
  if (!dialog || !title || !body) return;
  title.textContent = doc.title || '资料';
  const source = doc.source_rel || relPath(doc.source);
  const kind = KIND_LABEL[doc.kind] || doc.kind || '';
  const stateTag = docStateTag(doc.state);
  const list = (items || []).map((item) => {
    const heading = item.heading ? `<span class="tag">§ ${esc(item.heading)}</span>` : '';
    const page = item.page != null ? `<span class="tag">p.${item.page}</span>` : '';
    let time = '';
    if (item.t_start != null) {
      const end = item.t_end != null && item.t_end !== item.t_start ? '–' + fmtTime(item.t_end) : '';
      time = `<span class="tag tag-time">${esc(fmtTime(item.t_start) + end)}</span>`;
    }
    const snippet = plainSnippet(item.snippet || item.text || '').slice(0, 360);
    return `<button class="doc-chunk-item" type="button" data-doc-chunk="${item.chunk_id}">
      <div class="chunk-meta">
        <span class="tag tag-id">[qj:${item.chunk_id}]</span>
        ${heading}${page}${time}
      </div>
      <p class="doc-chunk-snippet">${highlightText(snippet, query)}</p>
    </button>`;
  }).join('');
  const openHint = doc.state === 'missing'
    ? '原文件不在原来的位置了；书架上点「检查更新」会把它移出书架。'
    : doc.kind === 'url'
      ? '会在新标签页打开这个网页。'
      : '会在新标签页打开原文件；打不开就说明它已经不在原位置了。';
  const listHtml = loading
    ? `<div class="doc-chunk-empty"><span class="spinner"></span>正在这一卷里翻「${esc(query)}」…</div>`
    : (list || '<div class="doc-chunk-empty">这卷里没翻到。换个词，或者点「看全部」。</div>');
  const reindexLabel = doc.kind === 'url' ? '重新抓取' : '重建索引';
  const reindexButton = doc.state === 'missing'
    ? ''
    : `<button class="btn btn-ghost btn-sm" type="button" id="doc-reindex-btn">${esc(reindexLabel)}</button>`;
  body.innerHTML = `
    <div class="detail-meta">
      <span class="tag">${esc(kind)}</span>
      <span class="tag">${doc.chunk_count} 段</span>
      <span class="tag">${esc((doc.updated_at || '').slice(0, 10))}</span>
      <span class="tag">${esc(doc.collection || 'default')}</span>
      ${stateTag}
    </div>
    <div class="detail-source mono">${esc(source)}</div>
    <div class="doc-open-row">
      <a class="btn btn-primary btn-sm" href="/api/docs/${doc.id}/file" target="_blank" rel="noreferrer">打开原文件</a>
      ${reindexButton}
      <span class="hint">${esc(openHint)}</span>
    </div>
    <form class="doc-search" id="doc-search-form">
      <input id="doc-search-input" type="search" placeholder="在这一卷里找…" value="${esc(query)}" autocomplete="off" spellcheck="false">
      <button class="btn btn-primary btn-sm" type="submit">找找看</button>
      <button class="btn btn-ghost btn-sm" type="button" id="doc-search-clear">看全部</button>
    </form>
    ${query && !loading ? `<div class="results-meta"><span>在这卷里翻到 <strong>${items.length}</strong> 段</span></div>` : ''}
    <div class="doc-chunk-list">${listHtml}</div>`;
  if (!dialog.open) dialog.showModal();
  const form = $('#doc-search-form');
  if (form) {
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const input = $('#doc-search-input');
      const value = input ? input.value.trim() : '';
      if (!value) {
        renderDocDialog(doc, '', doc.chunks || [], true);
        return;
      }
      docSearch(doc, value);
    });
  }
  const clear = $('#doc-search-clear');
  if (clear) clear.addEventListener('click', () => renderDocDialog(doc, '', doc.chunks || [], true));
  const reindex = $('#doc-reindex-btn');
  if (reindex) reindex.addEventListener('click', () => reindexDocument(doc));
  if (focusSearch) {
    const input = $('#doc-search-input');
    if (input) { input.focus(); input.select(); }
  }
}

async function refreshAll() {
  const [status, docs, config, sessions] = await Promise.all([
    api('/api/status'), api('/api/docs'), api('/api/config'), api('/api/sessions'),
  ]);
  state.status = status;
  state.workspace = status.workspace || '';
  state.docs = docs.docs || [];
  state.config = config || {};
  state.sessions = sessions.sessions || [];
  renderChrome();
  renderLibrary();
  renderSettings();
  renderSessionControls();
}

/* -------------------------------------------------------------------- binding */

function bindNavigation() {
  $$('.nav-item').forEach((button) => {
    button.addEventListener('click', () => showView(button.dataset.view));
  });
}

function bindSearch() {
  const form = $('#search-form');
  const input = $('#search-input');
  if (form && input) {
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      doSearch(input.value);
    });
  }
  const suggestions = $('#suggestions');
  if (suggestions) {
    suggestions.addEventListener('click', (event) => {
      const button = event.target.closest('.suggestion');
      if (button) doSearch(button.dataset.q || '');
    });
  }
  const results = $('#results-area');
  if (results) {
    results.addEventListener('click', (event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target) return;
      const stop = target.closest('[data-answer-stop]');
      if (stop) {
        if (state.askController) state.askController.abort();
        return;
      }
      const retry = target.closest('[data-retry-ask]');
      if (retry) {
        const input = $('#search-input');
        doSearch((input && input.value) || state.lastQuery || '');
        return;
      }
      const copyAnswer = target.closest('[data-copy-answer]');
      if (copyAnswer) {
        if (state.lastAnswer) copyText(state.lastAnswer, '回答');
        return;
      }
      const button = target.closest('[data-action]');
      if (!button) return;
      const chunkId = Number(button.dataset.chunk || 0);
      if (button.dataset.action === 'open' && chunkId) openChunk(chunkId);
      if (button.dataset.action === 'copy' && chunkId) {
        const item = (state.lastSearch?.results || []).find((row) => Number(row.chunk_id) === chunkId);
        if (item) copyText(citationFor(item));
      }
    });
  }
}

function bindSessions() {
  const select = $('#session-select');
  if (select) {
    select.addEventListener('change', () => {
      if (!select.value) startNewSession();
      else loadSession(Number(select.value));
    });
  }
  const create = $('#session-new');
  if (create) create.addEventListener('click', startNewSession);
  const rename = $('#session-rename');
  if (rename) rename.addEventListener('click', renameCurrentSession);
  const search = $('#session-search');
  if (search) {
    search.addEventListener('input', () => {
      state.sessionQuery = search.value.trim();
      clearTimeout(sessionSearchTimer);
      sessionSearchTimer = setTimeout(loadSessions, 180);
    });
  }
  const remove = $('#session-delete');
  if (remove) remove.addEventListener('click', deleteCurrentSession);
  const collection = $('#session-collection');
  if (collection) collection.addEventListener('change', changeSessionCollection);
  const conversation = $('#conversation-area');
  if (conversation) {
    conversation.addEventListener('click', (event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target) return;
      const button = target.closest('[data-action="open"][data-chunk]');
      if (button) openChunk(Number(button.dataset.chunk || 0));
    });
  }
}

function bindAdd() {
  const dropzone = $('#dropzone');
  const fileInput = $('#file-input');
  if (dropzone && fileInput) {
    dropzone.addEventListener('click', () => fileInput.click());
    dropzone.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        fileInput.click();
      }
    });
    fileInput.addEventListener('change', () => {
      if (fileInput.files && fileInput.files.length) uploadFiles(Array.from(fileInput.files));
      fileInput.value = '';
    });
    ['dragenter', 'dragover'].forEach((name) => {
      dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        dropzone.classList.add('is-drag');
      });
    });
    ['dragleave', 'dragend'].forEach((name) => {
      dropzone.addEventListener(name, () => dropzone.classList.remove('is-drag'));
    });
    dropzone.addEventListener('drop', (event) => {
      event.preventDefault();
      dropzone.classList.remove('is-drag');
      const files = Array.from(event.dataTransfer?.files || []);
      if (files.length) uploadFiles(files);
    });
  }
  const form = $('#path-form');
  if (form) {
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const input = $('#path-input');
      const path = input ? input.value.trim() : '';
      if (!path) { if (input) input.focus(); return; }
      try {
        const result = await api('/api/ingest', { method: 'POST', body: JSON.stringify({ path }) });
        addJob(result.job_id, basename(path) || path);
        if (input) input.value = '';
        showToast(`开始收 ${result.count} 份资料了，稍等。`);
      } catch (error) {
        showToast('没收成：' + error.message, 'error');
      }
    });
  }
}

function bindSettings() {
  const toggle = $('#rerank-toggle');
  if (toggle) {
    toggle.addEventListener('change', async (event) => {
      const checked = event.target.checked;
      try {
        state.config = await api('/api/config', { method: 'POST', body: JSON.stringify({ rerank: checked }) });
        await refreshAll();
        showToast(checked ? '重排打开了，下次找答案更靠谱一点。' : '重排关了，速度会快一些。');
      } catch (error) {
        showToast(error.message, 'error');
        await refreshAll().catch(() => {});
      }
    });
  }
  const topN = $('#rerank-top-n');
  if (topN) {
    topN.addEventListener('change', async (event) => {
      const value = Math.max(1, Math.min(50, Math.round(Number(event.target.value) || 10)));
      try {
        state.config = await api('/api/config', { method: 'POST', body: JSON.stringify({ rerank_top_n: value }) });
        await refreshAll();
        showToast(`重排时看 ${value} 段候选。`);
      } catch (error) {
        showToast(error.message, 'error');
      }
    });
  }
  const answerRerank = $('#answer-rerank-toggle');
  if (answerRerank) {
    answerRerank.addEventListener('change', async (event) => {
      const checked = event.target.checked;
      try {
        state.config = await api('/api/config', { method: 'POST', body: JSON.stringify({ answer_rerank: checked }) });
        await refreshAll();
        showToast(checked ? '问答也会先重排，质量优先，但会慢一些。' : '问答已切到快速检索。');
      } catch (error) {
        showToast(error.message, 'error');
        await refreshAll().catch(() => {});
      }
    });
  }
  const queryRewrite = $('#query-rewrite-toggle');
  if (queryRewrite) {
    queryRewrite.addEventListener('change', async (event) => {
      const checked = event.target.checked;
      try {
        state.config = await api('/api/config', { method: 'POST', body: JSON.stringify({ answer_query_rewrite: checked }) });
        await refreshAll();
        showToast(checked ? '检索失败时会近义改写查询再试。' : '已关闭失败查询改写。');
      } catch (error) {
        showToast(error.message, 'error');
        await refreshAll().catch(() => {});
      }
    });
  }
  const semanticLoose = $('#semantic-loose-toggle');
  if (semanticLoose) {
    semanticLoose.addEventListener('change', async (event) => {
      const checked = event.target.checked;
      try {
        state.config = await api('/api/config', { method: 'POST', body: JSON.stringify({ answer_semantic_loose: checked }) });
        await refreshAll();
        showToast(checked ? '失败时会用本地重排复核相似度略低的候选。' : '已关闭语义宽松兜底。');
      } catch (error) {
        showToast(error.message, 'error');
        await refreshAll().catch(() => {});
      }
    });
  }
  const refresh = $('#settings-refresh');
  if (refresh) {
    refresh.addEventListener('click', async () => {
      await refreshAll();
      showToast('状态看过了，是最新的。');
    });
  }
  const saveLlmFields = async () => {
    const baseUrl = $('#llm-base-url');
    const model = $('#llm-model');
    const env = $('#llm-api-key-env');
    const auth = $('#llm-auth-mode');
    const payload = {
      llm_base_url: baseUrl ? baseUrl.value.trim() : '',
      llm_model: model ? model.value.trim() : '',
      llm_api_key_env: env ? env.value.trim() : '',
      llm_auth_mode: auth ? auth.value : 'bearer',
    };
    state.config = await api('/api/config', { method: 'POST', body: JSON.stringify(payload) });
    await refreshAll();
    return state.config;
  };
  const llmSave = $('#llm-save');
  if (llmSave) {
    llmSave.addEventListener('click', async () => {
      try {
        const config = await saveLlmFields();
        const out = $('#llm-test-result');
        if (out) { out.textContent = ''; out.className = 'hint'; }
        showToast(
          config.llm_configured ? '问答模型配置已保存。' : '已保存；还缺接口地址或模型。',
          config.llm_configured ? 'ok' : 'error'
        );
      } catch (error) {
        showToast('没保存成：' + error.message, 'error');
      }
    });
  }
  const llmTest = $('#llm-test');
  if (llmTest) {
    llmTest.addEventListener('click', async () => {
      const original = llmTest.textContent;
      llmTest.disabled = true;
      llmTest.textContent = '测试中…';
      try {
        await saveLlmFields();
        const result = await api('/api/llm/test', { method: 'POST' });
        const out = $('#llm-test-result');
        if (out) {
          out.className = 'hint ' + (result.ok ? 'is-ok' : 'is-error');
          out.textContent = result.ok
            ? `连接成功 · ${result.model || '模型'}${result.latency_ms != null ? ` · ${Math.round(result.latency_ms)} ms` : ''}`
            : `连接失败：${result.message || '未知错误'}`;
        }
        showToast(result.ok ? '模型连接成功。' : '模型没连上。', result.ok ? 'ok' : 'error');
      } catch (error) {
        const out = $('#llm-test-result');
        if (out) { out.className = 'hint is-error'; out.textContent = '保存或测试失败：' + error.message; }
        showToast('保存或测试失败：' + error.message, 'error');
      } finally {
        llmTest.disabled = false;
        llmTest.textContent = original;
      }
    });
  }
  const inject = $('#inject-btn');
  if (inject) {
    inject.addEventListener('click', async () => {
      try {
        const result = await api('/api/inject', { method: 'POST' });
        const names = (result.touched || []).map((item) => basename(item)).join('、');
        const out = $('#inject-result');
        if (out) out.textContent = names ? `已经写好：${names}` : '已经刷新';
        state.status = result.status || state.status;
        renderChrome();
        renderSettings();
        showToast('AGENTS.md 和 skill 已经写好了。');
      } catch (error) {
        showToast('没写成：' + error.message, 'error');
      }
    });
  }
  const copyMcp = $('#copy-mcp');
  if (copyMcp) {
    copyMcp.addEventListener('click', () => copyText($('#mcp-snippet')?.textContent || ''));
  }
}

function bindDialog() {
  const dialog = $('#detail-dialog');
  if (dialog) {
    const close = $('#dialog-close');
    if (close) close.addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) dialog.close();
    });
    dialog.addEventListener('close', () => {
      const media = $('#detail-body video, #detail-body audio');
      if (media) media.pause();
    });
  }
  const docDialog = $('#doc-dialog');
  if (docDialog) {
    const close = $('#doc-dialog-close');
    if (close) close.addEventListener('click', () => docDialog.close());
    docDialog.addEventListener('click', (event) => {
      if (event.target === docDialog) docDialog.close();
    });
  }
}

function bindGlobal() {
  document.addEventListener('keydown', (event) => {
    const target = event.target;
    const tag = (target && target.tagName ? target.tagName : '').toLowerCase();
    const typing = tag === 'input' || tag === 'textarea' || tag === 'select' || (target && target.isContentEditable);
    if (event.key === '/' && !typing && !event.metaKey && !event.ctrlKey && !event.altKey) {
      event.preventDefault();
      showView('search');
      const input = $('#search-input');
      if (input) { input.focus(); input.select(); }
    }
  });
  const theme = $('#theme-toggle');
  if (theme) {
    theme.addEventListener('click', () => {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      applyTheme(next);
      try { localStorage.setItem('qj-theme', next); } catch (error) { /* ignore */ }
    });
  }
  document.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const chunkButton = target.closest('[data-doc-chunk]');
    if (chunkButton) {
      openChunk(Number(chunkButton.dataset.docChunk));
      return;
    }
    const docOpen = target.closest('[data-doc-open]');
    if (docOpen) {
      openDocument(Number(docOpen.dataset.docOpen), false);
      return;
    }
    const docSearchTrigger = target.closest('[data-doc-search]');
    if (docSearchTrigger) {
      openDocument(Number(docSearchTrigger.dataset.docSearch), true);
      return;
    }
    const clearFilter = target.closest('#clear-doc-filter');
    if (clearFilter) {
      const input = $('#doc-filter');
      if (input) input.value = '';
      renderLibrary();
      if (input) input.focus();
      return;
    }
    const goto = target.closest('[data-goto]');
    if (goto) showView(goto.dataset.goto);
  });
  const libraryRefresh = $('#library-refresh');
  if (libraryRefresh) {
    libraryRefresh.addEventListener('click', async () => {
      const original = libraryRefresh.textContent;
      libraryRefresh.disabled = true;
      libraryRefresh.textContent = '正在检查…';
      try {
        const result = await api('/api/sync', {
          method: 'POST',
          body: JSON.stringify({}),
        });
        addJob(result.job_id, '检查更新', async () => {
          libraryRefresh.disabled = false;
          libraryRefresh.textContent = original;
        });
      } catch (error) {
        libraryRefresh.disabled = false;
        libraryRefresh.textContent = original;
        showToast('没检查成：' + error.message, 'error');
      }
    });
  }
  const docFilter = $('#doc-filter');
  if (docFilter) {
    docFilter.addEventListener('input', renderLibrary);
  }
}

/* ------------------------------------------------------------------------ boot */

async function boot() {
  let stored = null;
  try { stored = localStorage.getItem('qj-theme'); } catch (error) { stored = null; }
  const params = new URLSearchParams(location.search);
  const forcedTheme = params.get('theme');
  const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  applyTheme(
    forcedTheme === 'light' || forcedTheme === 'dark'
      ? forcedTheme
      : (stored || (prefersDark ? 'dark' : 'light'))
  );
  renderSuggestions();
  bindNavigation();
  bindSearch();
  bindSessions();
  bindAdd();
  bindSettings();
  bindDialog();
  bindGlobal();
  renderJobs();
  try {
    await refreshAll();
  } catch (error) {
    showToast('连不上后台：' + error.message, 'error');
  }
  const initialView = params.get('view');
  if (initialView && VIEW_TITLES[initialView]) showView(initialView);
  const initialSession = Number(params.get('session') || 0);
  if (initialSession) await loadSession(initialSession);
  const initialQuery = params.get('q');
  if (initialQuery) doSearch(initialQuery);
  const initialDoc = Number(params.get('doc') || 0);
  if (initialDoc) openDocument(initialDoc, false);
}

document.addEventListener('DOMContentLoaded', boot);
