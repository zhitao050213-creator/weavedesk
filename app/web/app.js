/* WeaveDesk V0.1 Frontend — Wired to live local memory/decisions/explainable recall APIs */

const EFFORT_LABELS = { low: '低', medium: '中', high: '高' };
const CUSTOM_MODEL_SENTINEL = '__ADD_CUSTOM_MODEL__';
const COLLAPSE_STORAGE_KEY = 'weavedesk_collapse_v1';

const DEFAULT_COLLAPSE = {
  homeLeft: false,
  homeRight: false,
  homeKpi: false,
  homeTpl: false,
  homeRecent: false,
  homeCal: false,
  homeDec: false,
  homeMem: false,
  projLeft: false,
  projRight: false,
  projProgress: false,
  projSubs: false,
  projRes: false,
  projTok: false,
  projRecall: false,
  projDeliv: false,
};

function loadCollapseState() {
  try {
    const raw = localStorage.getItem(COLLAPSE_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_COLLAPSE };
    return { ...DEFAULT_COLLAPSE, ...JSON.parse(raw) };
  } catch {
    return { ...DEFAULT_COLLAPSE };
  }
}

const state = {
  view: 'home', // 'home' | 'project'
  homeData: null,
  homeQuery: '',
  homeDateFilter: '',
  homeStatusFilter: 'all',
  showHistoryDecisions: false,
  collapsed: loadCollapseState(),
  wideReader: { homeRight: false, projLeft: false, projRight: false },
  fullscreenReader: { homeRight: false, projLeft: false, projRight: false },
  ideaCreatedProjectId: '',
  ideaMessages: [],
  projectData: null,
  agentCatalog: [],
  activeProjectId: '',
  activeSessionId: '',
  focusTurnUid: '',
  debugMessages: [],
};

const $ = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function fmtNum(n) {
  const num = Number(n || 0);
  if (num >= 10000) return `${(num / 1000).toFixed(1)}k`;
  return num.toLocaleString('zh-CN');
}

function fmtTime(iso) {
  if (!iso) return '';
  return iso.replace('T', ' ').slice(5, 16);
}

async function apiGet(url) {
  const res = await fetch(url, { cache: 'no-store' });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

async function apiSend(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

/* ==================== THEME & COLLAPSE LAYOUT ==================== */
function applyTheme(theme) {
  const t = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem('weavedesk_theme', t);
  $('btn-theme-light').classList.toggle('active', t === 'light');
  $('btn-theme-dark').classList.toggle('active', t === 'dark');
}

function setCollapsed(key, value) {
  if (!(key in state.collapsed)) return;
  state.collapsed[key] = Boolean(value);
  try {
    localStorage.setItem(COLLAPSE_STORAGE_KEY, JSON.stringify(state.collapsed));
  } catch {
    // ignore storage quota errors
  }
  applyCollapseLayout();
}

function togglePair(bodyId, pillId, isCollapsed) {
  const body = $(bodyId);
  const pill = $(pillId);
  if (body) body.classList.toggle('hidden', isCollapsed);
  if (pill) pill.classList.toggle('hidden', !isCollapsed);
}

function setSectionFold(sectionId, bodyId, caretId, isFolded) {
  const sec = $(sectionId);
  const body = $(bodyId);
  const caret = $(caretId);
  if (sec) sec.classList.toggle('is-folded', isFolded);
  if (body) body.classList.toggle('hidden', isFolded);
  if (caret) caret.classList.toggle('is-closed', isFolded);
}

function applyCollapseLayout() {
  const c = state.collapsed;

  // Home Left & Right sidebars (DSH style: clean hide -> 100% full-width center + top-bar restore pill)
  $('view-home').classList.toggle('left-collapsed', Boolean(c.homeLeft));
  $('view-home').classList.toggle('right-collapsed', Boolean(c.homeRight));
  $('home-col-left').classList.toggle('is-collapsed', Boolean(c.homeLeft));
  $('home-col-right').classList.toggle('is-collapsed', Boolean(c.homeRight));
  $('btn-expand-home-left').classList.toggle('hidden', !c.homeLeft);
  $('btn-expand-home-right').classList.toggle('hidden', !c.homeRight);

  // Home independent module folds (📂 我的项目 stays permanently open!)
  togglePair('home-kpi-strip', 'home-kpi-pill', Boolean(c.homeKpi));
  const kpiBtn = $('btn-toggle-home-kpi');
  if (kpiBtn) kpiBtn.textContent = c.homeKpi ? '总览 ▸' : '总览 ⌄';
  togglePair('home-tpl-section', 'home-tpl-pill', Boolean(c.homeTpl));
  const tplCaret = $('caret-homeTpl');
  if (tplCaret) tplCaret.classList.toggle('is-closed', Boolean(c.homeTpl));

  setSectionFold('home-recent-section', 'home-recent-body', 'caret-homeRecent', Boolean(c.homeRecent));
  const recentHint = $('hint-homeRecent');
  if (recentHint) recentHint.classList.toggle('hidden', !c.homeRecent);
  setSectionFold('home-cal-section', 'home-cal-body', 'caret-homeCal', Boolean(c.homeCal));
  setSectionFold('home-dec-block', 'home-decisions-list', 'caret-homeDec', Boolean(c.homeDec));
  setSectionFold('home-mem-block', 'home-memories-list', 'caret-homeMem', Boolean(c.homeMem));
  $('home-dec-block').classList.toggle('expand-full', !c.homeDec && Boolean(c.homeMem));
  $('home-mem-block').classList.toggle('expand-full', !c.homeMem && Boolean(c.homeDec));

  // Project Left & Right sidebars (DSH style: clean hide -> 100% full-width chat + top-bar restore pill)
  $('view-project').classList.toggle('left-collapsed', Boolean(c.projLeft));
  $('view-project').classList.toggle('right-collapsed', Boolean(c.projRight));
  $('proj-col-left').classList.toggle('is-collapsed', Boolean(c.projLeft));
  $('proj-col-right').classList.toggle('is-collapsed', Boolean(c.projRight));
  $('btn-expand-proj-left').classList.toggle('hidden', !c.projLeft);
  $('btn-expand-proj-right').classList.toggle('hidden', !c.projRight);

  // Project independent module folds (Center chat + input stays permanently open!)
  togglePair('proj-progress-banner', 'proj-progress-pill', Boolean(c.projProgress));
  const progBtn = $('btn-toggle-proj-progress');
  if (progBtn) progBtn.textContent = c.projProgress ? '卡点/待办 ▸' : '卡点/待办 ⌄';

  setSectionFold('proj-subs-section', 'proj-subs-body', 'caret-projSubs', Boolean(c.projSubs));
  setSectionFold('proj-res-section', 'proj-res-body', 'caret-projRes', Boolean(c.projRes));
  setSectionFold('proj-tok-section', 'proj-tok-body', 'caret-projTok', Boolean(c.projTok));
  const tokMini = $('proj-tok-mini');
  if (tokMini) tokMini.classList.toggle('hidden', !c.projTok);

  setSectionFold('proj-recall-block', 'proj-recall-body', 'caret-projRecall', Boolean(c.projRecall));
  setSectionFold('proj-deliv-block', 'proj-deliv-body', 'caret-projDeliv', Boolean(c.projDeliv));
  $('proj-recall-block').classList.toggle('expand-full', !c.projRecall && Boolean(c.projDeliv));
  $('proj-deliv-block').classList.toggle('expand-full', !c.projDeliv && Boolean(c.projRecall));
}

function updateHomeCollapseHints(data) {
  const ov = data.overview || {};
  const recents = data.recent_conversations || [];
  const decs = (data.decisions || []).filter((d) => ['active', 'pending', 'conflict', 'unverified'].includes(d.status));
  const mems = data.memories || [];
  const hotCnt = mems.filter((m) => m.memory_tier === 'hot').length;
  const calTok = data.calendar?.total_tokens || 0;
  const readyAgents = (data.system?.agents || []).filter((a) => a.ready).length;
  const totalAgents = (data.system?.agents || []).length;
  const hasConflict = decs.some((d) => d.status === 'conflict') || (ov.attention_projects || 0) > 0;

  $('pill-home-left-txt').textContent = `对话(${recents.length}) · ${fmtNum(calTok)} tok`;
  $('pill-home-right-txt').textContent = `决策(${decs.length}) · 热记忆(${hotCnt})`;
  $('btn-expand-home-right').classList.toggle('pill-alert', hasConflict);

  $('hint-homeRecent').textContent = `${recents.length} 项`;
  $('home-kpi-pill').textContent = `📊 总览 · ${ov.active_projects ?? 0} 主 ${ov.total_subprojects ?? 0} 子 · ${fmtNum(ov.total_turns ?? 0)} 轮 · ${fmtNum(calTok)} tok · ${readyAgents}/${totalAgents} 在线 · 展开 ▾`;
}

function updateProjectCollapseHints(data) {
  const p = data.project || {};
  const resCnt = (p.resources || []).length;
  const subCnt = (data.hierarchy?.subprojects || []).length;
  const tok = data.token_counter?.turn_tokens ?? 0;
  const hotCnt = (data.recall?.hot || []).length;
  const warmCnt = (data.recall?.warm || []).length;
  const delivs = data.deliverables || [];
  const staleDelivs = delivs.filter((d) => d.status === 'stale' || d.status === 'conflict').length;
  const hasAlerts = (p.stale_alerts || []).length > 0;

  $('pill-proj-left-txt').textContent = `子项(${subCnt}) · 资料(${resCnt}) · ${fmtNum(tok)} tok`;
  $('pill-proj-right-txt').textContent = `${hotCnt}热 ${warmCnt}温 · ${delivs.length}文件`;
  $('btn-expand-proj-right').classList.toggle('pill-alert', staleDelivs > 0);

  $('proj-res-count').textContent = String(resCnt);
  $('proj-subs-count').textContent = String(subCnt + 1);
  $('proj-tok-mini').textContent = `${fmtNum(tok)} tok`;

  const blockerPreview = p.blocker ? `🚧 ${p.blocker.slice(0, 26)}${p.blocker.length > 26 ? '…' : ''}` : '🚧 暂无卡点';
  const todoPreview = p.next_todo ? `🎯 ${p.next_todo.slice(0, 26)}${p.next_todo.length > 26 ? '…' : ''}` : '🎯 待填写待办';
  $('proj-progress-pill').textContent = `${hasAlerts ? '⚠️ 决策预警 · ' : ''}${blockerPreview}  |  ${todoPreview}  · 展开 ▾`;
  $('proj-progress-pill').classList.toggle('pill-alert', hasAlerts);
}

/* ==================== HOME VIEW ==================== */
async function loadHome() {
  const params = new URLSearchParams();
  if (state.homeQuery) params.set('q', state.homeQuery);
  if (state.homeDateFilter) params.set('date', state.homeDateFilter);
  const data = await apiGet(`/api/home?${params.toString()}`);
  state.homeData = data;
  renderHome(data);
}

function renderHome(data) {
  state.agentCatalog = data.system?.agent_catalog || data.system?.agents || [];
  // System sync pill & top chips
  const sync = data.system?.sync || {};
  const syncText =
    sync.status === 'up-to-date' || sync.status === 'synced'
      ? `● 多端已同步`
      : sync.configured
        ? `● 同步: ${sync.status}`
        : '● 仅本机模式';
  $('home-sync-pill').textContent = syncText;

  const readyAgents = (data.system?.agents || []).filter((a) => a.ready).length;
  $('home-system-chips').innerHTML = `
    <span class="sys-chip">已接入 Agent ${readyAgents}/${(data.system?.agents || []).length}</span>
    <span class="sys-chip">${data.system?.ollama_online ? 'Ollama 在线' : '纯标准库运行'}</span>
  `;

  // Date filter button
  const clearDateBtn = $('btn-clear-date');
  if (state.homeDateFilter) {
    clearDateBtn.classList.remove('hidden');
    clearDateBtn.textContent = `${state.homeDateFilter} ×`;
  } else {
    clearDateBtn.classList.add('hidden');
  }

  // Left: Latest Conversation Per Project
  const recentEl = $('home-recent-list');
  const recents = data.recent_conversations || [];
  if (!recents.length) {
    recentEl.innerHTML = `<div class="empty-state">${state.homeDateFilter ? '该日期暂无项目对话' : '尚无项目对话'}</div>`;
  } else {
    recentEl.innerHTML = recents
      .map(
        (item, idx) => `
        <div class="recent-item ${item.has_conversation === false ? 'recent-empty' : ''}" data-proj="${escapeHtml(item.project_id)}" data-sid="${escapeHtml(item.session_id || '')}" data-uid="${escapeHtml(item.turn_uid || '')}">
          <div class="recent-proj-head">
            <span class="recent-proj-name">Q${idx + 1} · ${escapeHtml(item.project_name)}</span>
            <span class="mini-tag">${escapeHtml(item.source)}</span>
          </div>
          <div class="recent-q">${escapeHtml(item.prompt_preview || '(空提问)')}</div>
          <div class="recent-meta">
            <span>${item.has_conversation === false ? '待开启首轮' : '最新对话'}</span>
            <span>${escapeHtml(fmtTime(item.created_at))}</span>
          </div>
        </div>`
      )
      .join('');
    recentEl.querySelectorAll('.recent-item').forEach((el) => {
      el.addEventListener('click', () => {
        openProject(el.dataset.proj, el.dataset.sid, el.dataset.uid);
      });
    });
  }

  // Left: Token Heatmap Calendar
  renderCalendar(data.calendar);

  // Center: Live KPI Strip
  const ov = data.overview || {};
  const readyAgentsCnt = (data.system?.agents || []).filter((a) => a.ready).length;
  const totalAgentsCnt = (data.system?.agents || []).length;
  const calTotal = data.calendar?.total_tokens || 0;
  $('home-kpi-strip').innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">项目总览</div>
      <div class="kpi-value">${ov.active_projects ?? 0} <span style="font-size:12px;font-weight:600;color:var(--text-muted);">主 · ${ov.total_subprojects ?? 0} 子</span></div>
      <div class="kpi-sub">${ov.attention_projects ? `⚠️ ${ov.attention_projects} 个项目待裁定` : '主/子项目分工清晰'}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">长期记忆资产</div>
      <div class="kpi-value">${fmtNum(ov.total_turns ?? 0)} <span style="font-size:12px;font-weight:600;color:var(--text-muted);">轮</span></div>
      <div class="kpi-sub">⭐ ${ov.total_decisions ?? 0} 条决策 · 📦 ${ov.total_deliverables ?? 0} 交付文件</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">近 8 周 Token（估算）</div>
      <div class="kpi-value">${fmtNum(calTotal)}</div>
      <div class="kpi-sub">${data.calendar?.peak_day ? `峰值 ${data.calendar.peak_day.date.slice(5)} (${fmtNum(data.calendar.peak_day.tokens)})` : '按日热力图实时聚合'}</div>
    </div>
    <div class="kpi-card" style="cursor:pointer;" id="kpi-sync-card">
      <div class="kpi-label">多 Agent 与跨端</div>
      <div class="kpi-value">${readyAgentsCnt} <span style="font-size:12px;font-weight:600;color:var(--text-muted);">/ ${totalAgentsCnt} 在线</span></div>
      <div class="kpi-sub">${escapeHtml(syncText)} · 点此看详情</div>
    </div>
  `;
  const kpiSyncCard = $('kpi-sync-card');
  if (kpiSyncCard) kpiSyncCard.addEventListener('click', () => $('modal-settings').classList.remove('hidden'));

  // Center: Project Cards (with status filter + inline add card when few projects)
  const gridEl = $('home-project-grid');
  const allProjects = data.projects || [];
  const projects =
    state.homeStatusFilter === 'all'
      ? allProjects
      : allProjects.filter((p) =>
          state.homeStatusFilter === 'attention'
            ? p.effective_status === 'attention'
            : p.status === state.homeStatusFilter
        );

  const cardsHtml = projects
    .map((p) => {
      const stCls =
        p.effective_status === 'attention'
          ? 'status-attention'
          : p.effective_status === 'paused'
            ? 'status-paused'
            : 'status-active';
      const recentLine = p.recent_activity?.summary || '暂无动态';
      const recentFile = p.recent_activity?.recent_file ? ` · 文件: ${p.recent_activity.recent_file}` : '';
      const subs = p.subprojects || [];
      const subsHtml = `
        <div class="subprojects-box">
          <div class="subprojects-head">
            <span>子项目 / 分工窗口 (${subs.length})</span>
            <button class="dec-inline-edit btn-add-subproj" data-parent-id="${escapeHtml(p.id)}" title="在该主项目下新建分工子项目">＋ 子项目</button>
          </div>
          <div class="subprojects-list">
            ${
              subs.length
                ? subs
                    .map(
                      (s) => `
                  <button class="subproj-chip" data-sub-id="${escapeHtml(s.id)}" title="${escapeHtml(s.blocker || s.recent_activity?.summary || s.name)}">
                    <span class="subproj-dot ${s.status === 'paused' ? 'paused' : ''}"></span>
                    <span>${escapeHtml(s.name)}</span>
                    <span class="subproj-chip-turns">${s.stats?.turn_count ?? 0}轮</span>
                  </button>`
                    )
                    .join('')
                : `<span style="font-size:11px;color:var(--text-muted);">暂无子项目，点击右上「＋ 子项目」拆分模块</span>`
            }
          </div>
        </div>`;
      return `
        <article class="project-card" data-proj-id="${escapeHtml(p.id)}">
          <div class="card-head">
            <div>
              <h3 class="card-title"><span class="level-badge">主项目</span>${escapeHtml(p.name)}</h3>
              <div class="card-template">${escapeHtml(p.template)} · ${escapeHtml(fmtTime(p.recent_activity?.updated_at) || '刚创建')}</div>
            </div>
            <span class="status-pill ${stCls}">${escapeHtml(p.status_label)}</span>
          </div>
          <div class="card-engine-pill" title="当前项目绑定的 Agent 与模型">🤖 ${escapeHtml(p.active_agent || 'Antigravity')} · ${escapeHtml(p.active_model || '默认模型')}</div>
          <div class="card-activity">
            <div class="card-activity-label">最近动过什么</div>
            <div class="card-activity-text">${escapeHtml(recentLine + recentFile)}</div>
          </div>
          ${subsHtml}
          ${p.blocker ? `<div class="card-blocker" title="${escapeHtml(p.blocker)}">🚧 ${escapeHtml(p.blocker)}</div>` : ''}
          ${p.next_todo ? `<div class="card-todo" title="${escapeHtml(p.next_todo)}">🎯 ${escapeHtml(p.next_todo)}</div>` : ''}
          <div class="card-stats">
            <span>💬 ${p.stats.turn_count} 轮</span>
            <span>⭐ ${p.stats.decision_count} 决策</span>
            <span>📦 ${p.stats.deliverable_count} 文件</span>
            <span>⚡ ${fmtNum(p.stats.estimated_tokens)} tok</span>
          </div>
        </article>`;
    })
    .join('');

  const addTileHtml = `
    <button type="button" class="project-card-add" id="btn-inline-add-project">
      <span class="project-card-add-icon">＋</span>
      <span class="project-card-add-title">新建或挂载主项目</span>
      <span class="project-card-add-sub">支持在主项目下按 01~07 拆分多个分工子项目</span>
    </button>`;

  gridEl.innerHTML = (cardsHtml || `<div class="empty-state">当前筛选下暂无项目</div>`) + addTileHtml;

  gridEl.querySelectorAll('.project-card').forEach((card) => {
    card.addEventListener('click', (ev) => {
      if (ev.target.closest('.subproj-chip') || ev.target.closest('.btn-add-subproj')) return;
      openProject(card.dataset.projId);
    });
  });
  gridEl.querySelectorAll('.subproj-chip').forEach((chip) => {
    chip.addEventListener('click', (ev) => {
      ev.stopPropagation();
      openProject(chip.dataset.subId);
    });
  });
  gridEl.querySelectorAll('.btn-add-subproj').forEach((btn) => {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      openNewProjectModal({ parent_id: btn.dataset.parentId });
    });
  });
  const inlineAddBtn = $('btn-inline-add-project');
  if (inlineAddBtn) inlineAddBtn.addEventListener('click', () => openNewProjectModal());

  // Right A: Separated Decisions (active/pending/conflict first, history collapsible + inline edit)
  const decs = data.decisions || [];
  const liveDecs = decs.filter((d) => ['active', 'pending', 'conflict', 'unverified'].includes(d.status));
  const histDecs = decs.filter((d) => !['active', 'pending', 'conflict', 'unverified'].includes(d.status));
  $('home-decisions-count').textContent = String(liveDecs.length);
  const decEl = $('home-decisions-list');
  const shownDecs = state.showHistoryDecisions ? [...liveDecs, ...histDecs] : liveDecs;
  if (!shownDecs.length && !histDecs.length) {
    decEl.innerHTML = `<div class="empty-state">${state.homeQuery ? '无匹配的重要决策' : '尚未登记重要决策，点击右上「＋ 添加」新建'}</div>`;
  } else {
    const cardsMarkup = shownDecs
      .map((d) => {
        const cls =
          d.status === 'active'
            ? 'dec-active'
            : d.status === 'pending'
              ? 'dec-pending'
              : d.status === 'conflict'
                ? 'dec-conflict'
                : 'dec-other';
        const canEdit = d.status === 'active' || d.status === 'pending' || d.status === 'unverified';
        const editLabel = d.status === 'pending' ? '确认/修改' : '修改';
        return `
          <div class="decision-card" data-dec-id="${escapeHtml(d.event_id)}">
            <div class="dec-top">
              <span class="dec-topic">${escapeHtml(d.topic)}</span>
              <span class="dec-card-actions">
                ${canEdit ? `<button class="dec-inline-edit" data-edit-id="${escapeHtml(d.event_id)}" title="修改此决策">${editLabel}</button>` : ''}
                <span class="dec-badge ${cls}">${escapeHtml(d.status_label)}</span>
              </span>
            </div>
            <div class="dec-summary">${escapeHtml(d.summary)}</div>
            <div class="mem-meta">
              <span>${escapeHtml(d.event_id)} · ${escapeHtml(d.project_name)}</span>
              <span>${escapeHtml(fmtTime(d.occurred_at))}</span>
            </div>
          </div>`;
      })
      .join('');
    const histToggle = histDecs.length
      ? `<button id="btn-toggle-dec-history" class="dec-history-toggle">${
          state.showHistoryDecisions ? `收起历史已替代/已撤回 (${histDecs.length})` : `查看历史已替代/已撤回 (${histDecs.length})`
        }</button>`
      : '';
    decEl.innerHTML = (cardsMarkup || `<div class="empty-state">当前无现行决策</div>`) + histToggle;

    decEl.querySelectorAll('.decision-card').forEach((el) => {
      const dec = shownDecs.find((x) => x.event_id === el.dataset.decId);
      el.addEventListener('click', (ev) => {
        if (ev.target.closest('.dec-inline-edit')) return;
        openDecisionDrawer(dec);
      });
    });
    decEl.querySelectorAll('.dec-inline-edit').forEach((btn) => {
      const dec = shownDecs.find((x) => x.event_id === btn.dataset.editId);
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        openDecisionModal('edit', dec);
      });
    });
    const histBtn = $('btn-toggle-dec-history');
    if (histBtn) {
      histBtn.addEventListener('click', () => {
        state.showHistoryDecisions = !state.showHistoryDecisions;
        renderHome(state.homeData);
      });
    }
  }

  // Right B: Separated Memories (prioritizing most recent Hot Memories)
  const mems = data.memories || [];
  const hotCount = mems.filter((m) => m.memory_tier === 'hot').length;
  $('home-memories-count').textContent = state.homeQuery ? `${mems.length} 命中` : `${hotCount} 热 / ${mems.length}`;
  const memEl = $('home-memories-list');
  if (!mems.length) {
    memEl.innerHTML = `<div class="empty-state">${state.homeQuery ? '未搜到相关记忆' : '暂无记忆条目'}</div>`;
  } else {
    memEl.innerHTML = mems
      .map((m, idx) => {
        const isHot = m.memory_tier === 'hot';
        const tierLabel = m.memory_tier_label || (isHot ? '🔴 最近热记忆' : '🟡 温记忆');
        return `
        <div class="memory-card ${isHot ? 'mem-hot' : ''}" data-proj="${escapeHtml(m.project_id)}" data-uid="${escapeHtml(m.turn_uid)}">
          <div class="mem-top-row">
            <span class="mem-tier-pill ${isHot ? 'tier-hot' : 'tier-warm'}">${escapeHtml(tierLabel)}</span>
            <span class="mem-hot-reason" title="${escapeHtml(m.hot_reason || '')}">${escapeHtml(m.hot_reason || '')}</span>
          </div>
          <div class="mem-title">S${idx + 1} · ${escapeHtml(m.prompt_preview || m.clue || '(无标题)')}</div>
          <div class="mem-summary">${escapeHtml(m.clue ? `线索：${m.clue}` : m.summary || '')}</div>
          <div class="mem-meta">
            <span>${escapeHtml(m.source)} · ${escapeHtml(m.window_tag)}</span>
            <span>${escapeHtml(fmtTime(m.created_at))}</span>
          </div>
        </div>`;
      })
      .join('');
    memEl.querySelectorAll('.memory-card').forEach((el) => {
      el.addEventListener('click', () => openTurnDrawer(el.dataset.proj, el.dataset.uid));
    });
  }

  // Populate Settings modal data
  renderSettingsInfo(data.system);
  updateHomeCollapseHints(data);
  applyCollapseLayout();
}

function renderCalendar(cal) {
  if (!cal) return;
  $('calendar-total').textContent = `近 8 周 ${fmtNum(cal.total_tokens)} tok`;
  const grid = $('calendar-grid');
  const tooltip = $('calendar-tooltip');

  grid.innerHTML = (cal.weeks || [])
    .map(
      (week) => `
      <div class="cal-week">
        ${week
          .map((c) => {
            const sel = state.homeDateFilter === c.date ? 'selected' : '';
            const srcs = Object.entries(c.sources || {})
              .map(([k, v]) => `${k} ${v}轮`)
              .join(' / ');
            const tip = `${c.date}\n消耗：${fmtNum(c.tokens)} tok（估算）\n对话：${c.turns} 轮${srcs ? '\n来源：' + srcs : ''}`;
            return `<div class="heat-cell lvl-${c.level} ${sel}" data-date="${c.date}" data-tip="${escapeHtml(tip)}"></div>`;
          })
          .join('')}
      </div>`
    )
    .join('');

  grid.querySelectorAll('.heat-cell').forEach((cell) => {
    cell.addEventListener('mouseenter', (ev) => {
      tooltip.textContent = cell.dataset.tip;
      tooltip.classList.remove('hidden');
      tooltip.style.left = `${Math.min(window.innerWidth - 220, ev.clientX + 12)}px`;
      tooltip.style.top = `${Math.max(10, ev.clientY - 56)}px`;
    });
    cell.addEventListener('mousemove', (ev) => {
      tooltip.style.left = `${Math.min(window.innerWidth - 220, ev.clientX + 12)}px`;
      tooltip.style.top = `${Math.max(10, ev.clientY - 56)}px`;
    });
    cell.addEventListener('mouseleave', () => {
      tooltip.classList.add('hidden');
    });
    cell.addEventListener('click', () => {
      const clicked = cell.dataset.date;
      state.homeDateFilter = state.homeDateFilter === clicked ? '' : clicked;
      loadHome();
    });
  });
}

function renderSettingsInfo(sys) {
  if (!sys) return;
  const agentsEl = $('settings-agents-list');
  const syncRow = `
    <div class="status-row">
      <span>Tailscale 多端同步</span>
      <span>${escapeHtml(sys.sync?.status || '未配置')} ${sys.sync?.timestamp ? '· ' + escapeHtml(fmtTime(sys.sync.timestamp)) : ''}</span>
    </div>`;
  const catalog = sys.agent_catalog || sys.agents || [];
  const agentRows = catalog
    .map(
      (a) => `
      <div class="agent-setting-card">
        <div class="agent-setting-top">
          <strong>${escapeHtml(a.name)}</strong>
          <span>${a.ready ? '✅ ' : '⚪ '}${escapeHtml(a.detail)}</span>
        </div>
        <div class="agent-models-row">
          <span style="font-size:10.5px;color:var(--text-muted);">可选模型：</span>
          ${(a.models || []).map((m) => `<span class="model-tag">${escapeHtml(m)}</span>`).join('')}
          <button class="chip-btn btn-add-agent-model" data-agent="${escapeHtml(a.id)}">＋ 自定义</button>
        </div>
      </div>`
    )
    .join('');
  agentsEl.innerHTML = agentRows + syncRow;
  agentsEl.querySelectorAll('.btn-add-agent-model').forEach((btn) => {
    btn.addEventListener('click', () => promptAddCustomModel(btn.dataset.agent));
  });

  const r = sys.memory_rules || {};
  $('settings-rules-box').innerHTML = `
    <div class="rule-kv">热记忆门槛：得分 ≥ ${r.hot_min} 或命中 ≥ ${r.hot_hits} 实义词</div>
    <div class="rule-kv">温记忆门槛：得分 ≥ ${r.warm_min}</div>
    <div class="rule-kv">热时期上限：前 ${r.hot_periods} 个活跃时期</div>
    <div class="rule-kv">上下文总预算：≤ ${r.context_limit} 字</div>
    <div class="rule-kv">热记忆截断：首条 ≤ ${r.primary_answer_cap} 字 / 次条 ≤ ${r.hot_answer_cap} 字</div>
    <div class="rule-kv">温记忆压缩：≤ ${r.warm_summary_cap} 字摘要</div>
  `;
}

async function promptAddCustomModel(agentId) {
  const name = window.prompt(`为 ${agentId} 添加自定义模型名称（例如 claude-opus-4 / deepseek-v3 / qwen2.5:7b）：`);
  if (!name || !name.trim()) return null;
  const clean = name.trim();
  const res = await apiSend('POST', '/api/models', { agent: agentId, model: clean });
  state.agentCatalog = res.agent_catalog || state.agentCatalog;
  if (state.homeData?.system) {
    state.homeData.system.agent_catalog = state.agentCatalog;
    renderSettingsInfo(state.homeData.system);
  }
  return clean;
}

/* ==================== PROJECT WORKSPACE VIEW ==================== */
function openIdeaDialog() {
  closeSidebarReader('homeRight');
  closeSidebarReader('projLeft');
  closeSidebarReader('projRight');
  state.view = 'idea';
  state.ideaCreatedProjectId = '';
  state.ideaMessages = [
    {
      role: 'ai',
      text: '你好！把你脑海里的新想法直接发给我（哪怕只有一两句话）。\n\n说完之后，我会自动提炼一个简短的项目名称、匹配合适的工作流、帮你建好新项目并存进本地记忆库！',
    },
  ];
  $('view-home').classList.add('hidden');
  $('view-project').classList.add('hidden');
  $('view-idea').classList.remove('hidden');
  $('idea-created-banner').classList.add('hidden');
  $('btn-idea-send').textContent = '发送并立项';
  renderIdeaStream();
  setTimeout(() => $('idea-input-box').focus(), 40);
}

function renderIdeaStream() {
  const el = $('idea-chat-stream');
  el.innerHTML = state.ideaMessages
    .map(
      (m) => `
      <div class="msg-row ${m.role === 'user' ? 'user' : 'ai'}">
        <div class="msg-bubble">${escapeHtml(m.text)}</div>
      </div>`
    )
    .join('');
  el.scrollTop = el.scrollHeight;
}

async function openProject(projectId, sessionId = '', turnUid = '') {
  closeSidebarReader('homeRight');
  closeSidebarReader('projLeft');
  closeSidebarReader('projRight');
  state.activeProjectId = projectId;
  state.activeSessionId = sessionId;
  state.focusTurnUid = turnUid;
  state.debugMessages = [];
  state.view = 'project';
  $('view-home').classList.add('hidden');
  $('view-idea').classList.add('hidden');
  $('view-project').classList.remove('hidden');
  await loadProjectDetail();
}

function backToHome() {
  closeSidebarReader('projLeft');
  closeSidebarReader('projRight');
  state.view = 'home';
  $('view-project').classList.add('hidden');
  $('view-idea').classList.add('hidden');
  $('view-home').classList.remove('hidden');
  loadHome();
}

async function loadProjectDetail(query = '') {
  const params = new URLSearchParams();
  if (state.activeSessionId) params.set('session_id', state.activeSessionId);
  if (state.focusTurnUid) params.set('turn_uid', state.focusTurnUid);
  if (query) params.set('query', query);
  const data = await apiGet(`/api/projects/${encodeURIComponent(state.activeProjectId)}?${params.toString()}`);
  state.projectData = data;
  state.activeSessionId = data.active_session_id || '';
  state.focusTurnUid = data.focus_turn_uid || '';
  renderProjectDetail(data);
}

function renderProjectDetail(data) {
  const p = data.project;
  state.agentCatalog = data.agent_catalog || state.agentCatalog;
  $('proj-title').textContent = p.name;
  $('proj-root-path').textContent = p.root;
  const lvlBadge = $('proj-level-badge');
  const isSub = Boolean(p.parent_id);
  lvlBadge.textContent = isSub ? '子项目' : '主项目';
  lvlBadge.classList.toggle('is-sub', isSub);

  // Render DSH-style primary vertical Main + Sub-projects tree inside Left Sidebar (above Resources!)
  const hier = data.hierarchy;
  const treeEl = $('proj-sidebar-tree');
  const addSubBtn = $('btn-sidebar-add-sub');
  if (hier && hier.main_project) {
    const mainP = hier.main_project;
    const subs = hier.subprojects || [];
    $('ws-crumb-title').textContent = isSub ? `${mainP.name} / ${p.name}` : mainP.name;
    if (addSubBtn) {
      addSubBtn.onclick = () => openNewProjectModal({ parent_id: mainP.id });
    }
    const homeMainCard = (state.homeData?.projects || []).find((mp) => mp.id === mainP.id);
    const subTurnsMap = {};
    (homeMainCard?.subprojects || []).forEach((s) => {
      subTurnsMap[s.id] = s.stats?.turn_count ?? 0;
    });
    const mainTurns = homeMainCard?.stats?.turn_count;

    treeEl.innerHTML = `
      <button class="tree-row tree-main ${p.id === mainP.id ? 'active' : ''}" data-switch-id="${escapeHtml(mainP.id)}">
        <span class="tree-row-left">
          <span>📁</span>
          <span class="tree-row-name">${escapeHtml(mainP.code || '00')} ${escapeHtml(mainP.name)}（主）</span>
        </span>
        ${mainTurns !== undefined ? `<span class="tree-row-meta">${mainTurns}轮</span>` : ''}
      </button>
      ${subs
        .map(
          (s) => `
        <button class="tree-row tree-sub ${p.id === s.id ? 'active' : ''}" data-switch-id="${escapeHtml(s.id)}">
          <span class="tree-row-left">
            <span class="subproj-dot ${s.status === 'paused' ? 'paused' : ''}"></span>
            <span class="tree-row-name">${escapeHtml(s.name)}</span>
          </span>
          <span class="tree-row-meta">${subTurnsMap[s.id] !== undefined ? `${subTurnsMap[s.id]}轮` : ''}</span>
        </button>`
        )
        .join('')}
    `;
    treeEl.querySelectorAll('[data-switch-id]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (btn.dataset.switchId !== state.activeProjectId) {
          openProject(btn.dataset.switchId);
        }
      });
    });
  }

  syncAgentModelSelectors(p.active_agent, p.active_model, p.reasoning_effort);

  const statusBtn = $('btn-toggle-proj-status');
  statusBtn.textContent = p.status_label;
  statusBtn.className = `status-pill ${
    p.effective_status === 'attention'
      ? 'status-attention'
      : p.effective_status === 'paused'
        ? 'status-paused'
        : 'status-active'
  }`;

  // Explicit Blocker & Next Todo Banner
  $('proj-blocker-text').textContent = p.blocker || '暂无明显卡点（点击右侧「编辑进度」可随时记录）';
  $('proj-todo-text').textContent = p.next_todo || '暂未填写下一步待办';
  const alertEl = $('proj-stale-alerts');
  if (p.stale_alerts && p.stale_alerts.length) {
    alertEl.classList.remove('hidden');
    alertEl.textContent = `⚠️ 决策联动预警：${p.stale_alerts.join('；')}`;
  } else {
    alertEl.classList.add('hidden');
  }

  // Resources (checkbox toggles context inclusion; clicking filename opens file INLINE in Left Sidebar!)
  const resEl = $('proj-resources-list');
  const resources = p.resources || [];
  if (!resources.length) {
    resEl.innerHTML = `<div class="empty-state">暂无资料，点击右上「＋ 添加」挂载项目文件</div>`;
  } else {
    resEl.innerHTML = resources
      .map(
        (r, idx) => `
        <div class="resource-item">
          <input type="checkbox" data-res-idx="${idx}" ${r.checked ? 'checked' : ''} title="勾选是否纳入本轮参考上下文" />
          <button type="button" class="resource-open-btn" data-res-path="${escapeHtml(r.path)}" data-res-label="${escapeHtml(r.label)}" title="在左侧栏内直接打开预览">
            <div class="resource-label">S${idx + 1} · ${escapeHtml(r.label)}</div>
            <div class="resource-path">${escapeHtml(r.path)}${r.exists ? '' : '（未找到）'}</div>
          </button>
        </div>`
      )
      .join('');
    resEl.querySelectorAll('input[type="checkbox"]').forEach((chk) => {
      chk.addEventListener('change', async () => {
        const updated = resources.map((r, i) => ({
          path: r.path,
          label: r.label,
          checked: i === Number(chk.dataset.resIdx) ? chk.checked : r.checked,
        }));
        await apiSend('PATCH', `/api/projects/${encodeURIComponent(p.id)}`, { resources: updated });
      });
    });
    resEl.querySelectorAll('.resource-open-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        openProjectFileInSidebar('projLeft', p.id, btn.dataset.resPath, {
          title: `📄 ${btn.dataset.resLabel}`,
          sourceLabel: '项目参考资料（Resources）',
        });
      });
    });
  }

  // Session dropdown
  const sel = $('proj-session-select');
  const sessions = data.sessions || [];
  if (!sessions.length) {
    sel.innerHTML = `<option value="">尚无历史会话</option>`;
  } else {
    sel.innerHTML = sessions
      .map(
        (s) =>
          `<option value="${escapeHtml(s.session_id)}" ${s.session_id === data.active_session_id ? 'selected' : ''}>${escapeHtml(s.source)} · ${escapeHtml(s.window_tag)} · ${escapeHtml(s.title)} (${s.turn_count}轮)</option>`
      )
      .join('');
  }

  // Chat stream + Debug turns
  renderChatStream(data.messages || []);

  // Token counter
  updateTokenCounter(data.token_counter);

  // Right Upper: Explainable Hot/Warm/Cold Recall
  renderRecallPanel(data.recall);

  // Right Lower: Deliverables
  renderDeliverables(data.deliverables || []);
  updateProjectCollapseHints(data);
  applyCollapseLayout();
}

function syncAgentModelSelectors(agentId, modelName, effort) {
  const catalog = state.agentCatalog || [];
  const agentSel = $('proj-agent-select');
  const modelSel = $('proj-model-select');
  const effortSel = $('proj-effort-select');
  const effortWrap = $('proj-effort-wrap');
  const dot = $('proj-agent-dot');

  const activeAgentObj = catalog.find((a) => a.id === agentId) || catalog[0];
  if (!activeAgentObj) return;

  agentSel.innerHTML = catalog
    .map((a) => `<option value="${escapeHtml(a.id)}" ${a.id === activeAgentObj.id ? 'selected' : ''}>${escapeHtml(a.name)}</option>`)
    .join('');

  const models = [...(activeAgentObj.models || [])];
  const chosenModel = modelName && models.includes(modelName) ? modelName : modelName || models[0] || '';
  if (chosenModel && !models.includes(chosenModel)) {
    models.unshift(chosenModel);
  }
  modelSel.innerHTML =
    models.map((m) => `<option value="${escapeHtml(m)}" ${m === chosenModel ? 'selected' : ''}>${escapeHtml(m)}</option>`).join('') +
    `<option value="${CUSTOM_MODEL_SENTINEL}">＋ 自定义模型…</option>`;

  dot.classList.toggle('offline', !activeAgentObj.ready);

  const chosenEffort = effort || activeAgentObj.detected_effort || 'medium';
  if (activeAgentObj.supports_effort) {
    effortWrap.classList.remove('hidden');
    effortSel.value = EFFORT_LABELS[chosenEffort] ? chosenEffort : 'medium';
  } else {
    effortWrap.classList.add('hidden');
  }

  const effortSuffix = activeAgentObj.supports_effort ? `（推理：${EFFORT_LABELS[effortSel.value] || '中'}）` : '';
  const readyTag = activeAgentObj.ready ? '在线' : '待连接';
  $('proj-engine-text').textContent = `${activeAgentObj.name} ▸ ${chosenModel}${effortSuffix} · ${readyTag}`;
}

async function persistProjectEngineSelection() {
  if (!state.activeProjectId) return;
  const agent = $('proj-agent-select').value;
  const model = $('proj-model-select').value;
  const effort = $('proj-effort-select').value;
  if (!model || model === CUSTOM_MODEL_SENTINEL) return;
  const res = await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, {
    active_agent: agent,
    active_model: model,
    reasoning_effort: effort,
  });
  if (state.projectData?.project && res.project) {
    state.projectData.project.active_agent = res.project.active_agent;
    state.projectData.project.active_model = res.project.active_model;
    state.projectData.project.reasoning_effort = res.project.reasoning_effort;
  }
  syncAgentModelSelectors(agent, model, effort);
}

function updateTokenCounter(tc) {
  if (!tc) return;
  $('proj-turn-tokens').textContent = fmtNum(tc.turn_tokens);
  $('proj-token-breakdown').textContent = `注入记忆 ${fmtNum(tc.injected_memory_tokens)} tok · 本会话累计 ${fmtNum(tc.session_tokens)} tok`;
  // Update rail/pill hints on live token or recall changes
  if (state.projectData) {
    state.projectData.token_counter = { ...(state.projectData.token_counter || {}), ...(tc || {}) };
    updateProjectCollapseHints(state.projectData);
  }
}

function renderChatStream(messages) {
  const stream = $('proj-chat-stream');
  const allMsgs = [...messages, ...state.debugMessages];
  if (!allMsgs.length) {
    stream.innerHTML = `<div class="empty-state">该项目尚无对话记录。你可以在下方输入框发送一条问题，实时调试记忆分层效果。</div>`;
    return;
  }

  stream.innerHTML = allMsgs
    .map((m) => {
      const focused = m.turn_uid === state.focusTurnUid ? 'focused' : '';
      return `
        <div class="turn-pair ${focused}" data-turn-uid="${escapeHtml(m.turn_uid)}">
          <div class="msg-row user">
            <div class="msg-bubble" title="点击核查本轮触发的热/温/冷记忆依据">${escapeHtml(m.prompt)}</div>
            <div class="msg-meta">${escapeHtml(m.source)} · ${escapeHtml(m.window_tag || '调试')} · ${escapeHtml(fmtTime(m.created_at))} · 本轮 ${fmtNum(m.est_tokens)} tok</div>
          </div>
          <div class="msg-row ai">
            <div class="msg-bubble">${escapeHtml(m.answer)}</div>
          </div>
        </div>`;
    })
    .join('');

  stream.querySelectorAll('.turn-pair').forEach((pair) => {
    const uid = pair.dataset.turnUid;
    pair.querySelector('.msg-row.user .msg-bubble').addEventListener('click', async () => {
      const msg = allMsgs.find((x) => x.turn_uid === uid);
      if (!msg) return;
      state.focusTurnUid = uid;
      stream.querySelectorAll('.turn-pair').forEach((el) => el.classList.toggle('focused', el.dataset.turnUid === uid));
      const recall = await apiSend('POST', '/api/recall', {
        project_id: state.activeProjectId,
        query: msg.prompt,
        session_id: state.activeSessionId,
        use_memory: $('proj-use-memory').checked,
      });
      renderRecallPanel(recall);
      updateTokenCounter({
        turn_tokens: msg.est_tokens,
        session_tokens: state.projectData?.token_counter?.session_tokens || msg.est_tokens,
        injected_memory_tokens: recall.budget?.used_tokens || 0,
      });
    });
  });

  // Scroll focused turn into view
  const focusedEl = stream.querySelector('.turn-pair.focused');
  if (focusedEl) {
    focusedEl.scrollIntoView({ block: 'nearest' });
  } else {
    stream.scrollTop = stream.scrollHeight;
  }
}

function renderRecallPanel(recall) {
  if (!recall) return;
  if (state.projectData) {
    state.projectData.recall = recall;
    updateProjectCollapseHints(state.projectData);
  }
  const b = recall.budget || { used_chars: 0, max_chars: 4500, used_tokens: 0 };
  const terms = (recall.extracted_terms?.specific_keys || []).slice(0, 6).join('、') || '无核心实义词';
  $('recall-meta-line').textContent = `预算 ${b.used_chars}/${b.max_chars} 字（约 ${fmtNum(b.used_tokens)} tok）· 提取词：${terms}`;

  // Pinned Decisions Strip
  const pinnedEl = $('recall-pinned-decisions');
  const pinned = recall.pinned_decisions || [];
  if (pinned.length) {
    pinnedEl.classList.remove('hidden');
    pinnedEl.innerHTML = `⭐ <strong>置顶决定 (${pinned.length}) · 永不截断：</strong>${escapeHtml(pinned.map((d) => `${d.topic}（${d.status_label}）`).join('；'))}`;
    pinnedEl.onclick = () => openDecisionDrawer(pinned[0]);
  } else {
    pinnedEl.classList.add('hidden');
  }

  // Hot Memories (热记忆一 / 热记忆二)
  const hotEl = $('recall-hot-group');
  const hot = recall.hot || [];
  hotEl.innerHTML = `
    <div class="tier-heading">
      <span>🔴 热记忆（时期上下文，保留详文）</span>
      <span>${hot.length} / 2</span>
    </div>
    ${
      hot.length
        ? hot
            .map(
              (h) => `
          <div class="recall-card tier-hot" data-uid="${escapeHtml(h.turn_uid)}">
            <div class="recall-card-top">
              <span class="slot-badge">${escapeHtml(h.slot_label)} · ${escapeHtml(h.char_budget)}</span>
              <span class="score-pill">得分 ${h.score}</span>
            </div>
            <div class="recall-snippet">${escapeHtml(h.prompt_preview)}</div>
            <div class="reason-box">
              <div><span class="reason-label">为何评热：</span>${escapeHtml(h.reason)}</div>
              <div><span class="reason-label">何时降级：</span>${escapeHtml(h.demote_rule)}</div>
            </div>
            <div class="mem-meta">
              <span>${escapeHtml(h.source)} · ${escapeHtml(h.window_tag)}</span>
              <span>点击看原文 →</span>
            </div>
          </div>`
            )
            .join('')
        : `<div class="empty-state">本轮未触发热记忆（无得分达标或续接命中）</div>`
    }
  `;

  // Warm Memories (温记忆一 / 温记忆二 / 温记忆三)
  const warmEl = $('recall-warm-group');
  const warm = recall.warm || [];
  warmEl.innerHTML = `
    <div class="tier-heading">
      <span>🟡 温记忆（降级精简摘要，省 Token）</span>
      <span>${warm.length} / 3</span>
    </div>
    ${
      warm.length
        ? warm
            .map(
              (w) => `
          <div class="recall-card tier-warm" data-uid="${escapeHtml(w.turn_uid)}">
            <div class="recall-card-top">
              <span class="slot-badge">${escapeHtml(w.slot_label)} · ${escapeHtml(w.demote_type)}</span>
              <span class="score-pill">得分 ${w.score}</span>
            </div>
            <div class="recall-snippet">${escapeHtml(w.summary_preview || w.prompt_preview)}</div>
            <div class="reason-box">
              <div><span class="reason-label">降级理由：</span>${escapeHtml(w.reason)}</div>
              <div><span class="reason-label">归档条件：</span>${escapeHtml(w.archive_rule)}</div>
            </div>
            <div class="mem-meta">
              <span>${escapeHtml(w.source)} · ${escapeHtml(w.window_tag)}</span>
              <span>点击看原文 →</span>
            </div>
          </div>`
            )
            .join('')
        : `<div class="empty-state">本轮无降级为温记忆的候选项</div>`
    }
  `;

  // Cold Archive (Explicit archival timing, criteria & samples)
  const cold = recall.cold_archive || { total_cold_count: 0, rules: [], samples: [] };
  const coldEl = $('recall-cold-group');
  coldEl.innerHTML = `
    <div class="tier-heading">
      <span>❄️ 冷记忆归档（不自动注入，按需回读）</span>
      <span>本轮归档 ${cold.total_cold_count} 轮</span>
    </div>
    <div class="recall-card tier-cold" style="cursor: default;">
      <div class="reason-label" style="font-size:11.5px;">什么时候归档为冷记忆？（系统硬规则）</div>
      <ul class="cold-rules-list">
        ${(cold.rules || []).map((r) => `<li>${escapeHtml(r)}</li>`).join('')}
      </ul>
    </div>
    ${(cold.samples || [])
      .map(
        (c) => `
      <div class="recall-card tier-cold" data-uid="${escapeHtml(c.turn_uid)}">
        <div class="recall-card-top">
          <span class="slot-badge">❄️ 已归冷层 · ${escapeHtml(c.source)}</span>
          <span class="score-pill">得分 ${c.score}</span>
        </div>
        <div class="recall-snippet">${escapeHtml(c.prompt_preview)}</div>
        <div class="reason-box"><span class="reason-label">归档理由：</span>${escapeHtml(c.reason)}</div>
      </div>`
      )
      .join('')}
  `;

  // Wire click to open full sanitized turn drawer
  $('recall-scroll')
    .querySelectorAll('.recall-card[data-uid]')
    .forEach((card) => {
      card.addEventListener('click', () => openTurnDrawer(state.activeProjectId, card.dataset.uid));
    });
}

function renderDeliverables(files) {
  $('proj-deliverables-count').textContent = String(files.length);
  const el = $('proj-deliverables-list');
  if (!files.length) {
    el.innerHTML = `<div class="empty-state">尚无已交付文件记录</div>`;
    return;
  }
  el.innerHTML = files
    .map((f, idx) => {
      const badgeCls =
        f.status === 'conflict' ? 'dec-conflict' : f.status === 'stale' ? 'dec-pending' : 'dec-active';
      return `
        <div class="deliverable-item" data-idx="${idx}">
          <div class="deliverable-top">
            <span class="deliverable-path" title="${escapeHtml(f.path)}">📄 ${escapeHtml(f.path)}</span>
            <span class="dec-badge ${badgeCls}">${escapeHtml(f.status_label)}</span>
          </div>
          <div class="deliverable-meta">
            <span>${escapeHtml(f.source_label)}${f.linked_decision ? ' · ' + escapeHtml(f.linked_decision) : ''}</span>
            <span>${escapeHtml(fmtTime(f.updated_at))}</span>
          </div>
        </div>`;
    })
    .join('');

  el.querySelectorAll('.deliverable-item').forEach((item) => {
    item.addEventListener('click', () => {
      const f = files[Number(item.dataset.idx)];
      openProjectFileInSidebar('projRight', state.activeProjectId, f.path, {
        title: `📦 ${f.path}`,
        sourceLabel: f.source_label,
        statusLabel: f.status_label,
        status: f.status,
        linkedDecision: f.linked_decision,
        linkedTurnUid: f.linked_turn_uid,
        updatedAt: f.updated_at,
      });
    });
  });
}

/* ==================== DOCKED INLINE SIDEBAR READERS (NEVER FLOAT OVER WORKSPACE) ==================== */
const READER_SLOTS = {
  homeRight: {
    mainId: 'home-right-main',
    readerId: 'home-right-reader',
    titleId: 'home-right-reader-title',
    bodyId: 'home-right-reader-body',
    viewId: 'view-home',
    wideCls: 'right-wide',
    collapseKey: 'homeRight',
  },
  projLeft: {
    mainId: 'proj-left-main',
    readerId: 'proj-left-reader',
    titleId: 'proj-left-reader-title',
    bodyId: 'proj-left-reader-body',
    viewId: 'view-project',
    wideCls: 'left-wide',
    collapseKey: 'projLeft',
  },
  projRight: {
    mainId: 'proj-right-main',
    readerId: 'proj-right-reader',
    titleId: 'proj-right-reader-title',
    bodyId: 'proj-right-reader-body',
    viewId: 'view-project',
    wideCls: 'right-wide',
    collapseKey: 'projRight',
  },
};

function activeRightSlot() {
  return state.view === 'project' ? 'projRight' : 'homeRight';
}

function openSidebarReader(slotKey, title, html) {
  const cfg = READER_SLOTS[slotKey];
  if (!cfg) return;
  if (state.collapsed[cfg.collapseKey]) {
    setCollapsed(cfg.collapseKey, false);
  }
  $(cfg.mainId).classList.add('hidden');
  $(cfg.readerId).classList.remove('hidden');
  $(cfg.titleId).textContent = title;
  $(cfg.bodyId).innerHTML = html;
  return $(cfg.bodyId);
}

function closeSidebarReader(slotKey) {
  const cfg = READER_SLOTS[slotKey];
  if (!cfg) return;
  $(cfg.readerId).classList.add('hidden');
  $(cfg.readerId).classList.remove('is-fullscreen');
  $(cfg.mainId).classList.remove('hidden');
  state.wideReader[slotKey] = false;
  state.fullscreenReader[slotKey] = false;
  $(cfg.viewId).classList.remove(cfg.wideCls);
  const wBtn = document.querySelector(`[data-widen-reader="${slotKey}"]`);
  if (wBtn) wBtn.textContent = '⤢ 宽屏';
  const fBtn = document.querySelector(`[data-fullscreen-reader="${slotKey}"]`);
  if (fBtn) fBtn.textContent = '⛶ 全屏';
}

function toggleReaderWide(slotKey) {
  const cfg = READER_SLOTS[slotKey];
  if (!cfg) return;
  if (state.fullscreenReader[slotKey]) {
    toggleReaderFullscreen(slotKey, false);
  }
  state.wideReader[slotKey] = !state.wideReader[slotKey];
  $(cfg.viewId).classList.toggle(cfg.wideCls, state.wideReader[slotKey]);
}

function toggleReaderFullscreen(slotKey, forceVal = null) {
  const cfg = READER_SLOTS[slotKey];
  if (!cfg) return;
  const next = forceVal === null ? !state.fullscreenReader[slotKey] : Boolean(forceVal);
  state.fullscreenReader[slotKey] = next;
  $(cfg.readerId).classList.toggle('is-fullscreen', next);
  const fBtn = document.querySelector(`[data-fullscreen-reader="${slotKey}"]`);
  if (fBtn) fBtn.textContent = next ? '⤡ 退出全屏' : '⛶ 全屏';
}

async function openProjectFileInSidebar(slotKey, projectId, relPath, meta = {}) {
  const title = meta.title || `📄 ${relPath}`;
  openSidebarReader(slotKey, title, '<div class="empty-state">正在读取本地文件内容…</div>');
  try {
    const f = await apiGet(`/api/file?project_id=${encodeURIComponent(projectId)}&path=${encodeURIComponent(relPath)}`);
    const metaTags = [
      `<span>路径：${escapeHtml(f.path)}</span>`,
      meta.sourceLabel ? `<span>来源：${escapeHtml(meta.sourceLabel)}</span>` : '',
      meta.statusLabel ? `<span>状态：${escapeHtml(meta.statusLabel)}</span>` : '',
      `<span>${f.lines} 行 · ${fmtNum(f.size)} B</span>`,
      f.updated_at ? `<span>更新：${escapeHtml(fmtTime(f.updated_at))}</span>` : '',
      meta.linkedDecision ? `<span>关联决定：${escapeHtml(meta.linkedDecision)}</span>` : '',
    ]
      .filter(Boolean)
      .join('');

    const actions = meta.linkedTurnUid
      ? `<div class="drawer-actions"><button type="button" class="chip-btn chip-accent" id="btn-jump-file-turn">🔍 查看产出此文件的原对话</button></div>`
      : '';
    const truncNote = f.truncated
      ? `<div class="stale-alert-row">文件较大，当前已截取前 120 KB 预览。</div>`
      : '';

    const bodyEl = openSidebarReader(
      slotKey,
      title,
      `<div class="reader-meta-bar">${metaTags}</div>${actions}${truncNote}<pre class="reader-code">${escapeHtml(f.content)}</pre>`
    );
    const jumpBtn = bodyEl.querySelector('#btn-jump-file-turn');
    if (jumpBtn && meta.linkedTurnUid) {
      jumpBtn.addEventListener('click', () => openTurnDrawer(projectId, meta.linkedTurnUid));
    }
  } catch (err) {
    openSidebarReader(
      slotKey,
      title,
      `<div class="detail-block">无法读取文件「${escapeHtml(relPath)}」：${escapeHtml(err.message)}</div>`
    );
  }
}

function openGenericDrawer(title, html) {
  openSidebarReader(activeRightSlot(), title, html);
}

function openDecisionModal(mode = 'create', dec = null, defaultProjectId = '') {
  const form = $('form-decision');
  form.reset();
  form.elements.mode.value = mode;
  form.elements.event_id.value = dec ? dec.event_id : '';

  const projects = state.homeData?.projects || (state.projectData?.project ? [state.projectData.project] : []);
  const projSel = $('dec-project-select');
  const chosenProj = (dec && dec.project_id) || defaultProjectId || state.activeProjectId || projects[0]?.id || 'weavedesk';
  projSel.innerHTML = projects
    .map((p) => `<option value="${escapeHtml(p.id)}" ${p.id === chosenProj ? 'selected' : ''}>${escapeHtml(p.name)}</option>`)
    .join('');

  const topicInput = $('dec-topic-input');
  const summaryInput = $('dec-summary-input');
  const topicNote = $('dec-topic-note');
  const auditHint = $('dec-audit-hint');

  if (mode === 'edit' && dec) {
    const isActive = dec.status === 'active' && dec.kind === 'confirmed';
    $('modal-decision-title').textContent = isActive ? `✏️ 修改决策 · ${dec.event_id}` : `✅ 确认并修订建议 · ${dec.event_id}`;
    $('btn-decision-submit').textContent = isActive ? '保存新版本（自动替代旧版）' : '确认并生效';
    projSel.disabled = true;
    topicInput.value = dec.topic || '';
    topicInput.readOnly = isActive;
    topicNote.textContent = isActive ? '（修订现行决策保留原主题以维持审计链）' : '（拍板时可调整主题）';
    summaryInput.value = dec.summary || '';
    auditHint.textContent = isActive
      ? `将生成新的用户确认记录替代 ${dec.event_id}，旧版自动归入历史可追溯；若旧版绑定了稿件，将自动标为 stale 提醒复核。`
      : `将把你的修订内容正式登记为「现行」用户决策，并写入本地原话证据通过 V0.5 硬核验。`;
  } else {
    $('modal-decision-title').textContent = '⭐ 添加重要决策';
    $('btn-decision-submit').textContent = '保存并生效';
    projSel.disabled = false;
    topicInput.readOnly = false;
    topicNote.textContent = '';
    auditHint.textContent =
      '提交后将自动写入本地原话证据并通过 V0.5 硬核验，所有 Agent（Antigravity / Codex / DSH）下次对话自动置顶遵守。';
  }

  $('modal-decision').classList.remove('hidden');
  setTimeout(() => (mode === 'edit' ? summaryInput.focus() : topicInput.focus()), 40);
}

function openDecisionDrawer(dec) {
  if (!dec) return;
  const deps = (dec.dependencies || [])
    .map((d) => `• ${d.target_ref}（${d.status}）`)
    .join('\n');
  const superseded = (dec.superseded_by || []).length
    ? `\n<strong>已被替代：</strong>${escapeHtml(dec.superseded_by.join(', '))}`
    : '';
  const canEdit = dec.status === 'active' || dec.status === 'pending' || dec.status === 'unverified';
  const isActiveConfirmed = dec.status === 'active' && dec.kind === 'confirmed';

  const actionsHtml = canEdit
    ? `<div class="drawer-actions">
        <button id="drawer-dec-edit" class="btn-primary">${dec.status === 'pending' ? '✅ 修改并拍板生效' : '✏️ 修改此决策'}</button>
        ${isActiveConfirmed ? '<button id="drawer-dec-bind" class="btn-secondary">📎 绑定受影响稿件</button>' : ''}
        ${isActiveConfirmed ? '<button id="drawer-dec-retract" class="btn-danger">🚫 撤回此决策</button>' : ''}
      </div>`
    : '';

  const html = `
    <div class="detail-block"><strong>主题：</strong>${escapeHtml(dec.topic)}\n<strong>编号：</strong>${escapeHtml(dec.event_id)}\n<strong>状态：</strong>${escapeHtml(dec.status_label)}（${escapeHtml(dec.kind)}）\n<strong>登记方：</strong>${escapeHtml(dec.recorded_by)}\n<strong>时间：</strong>${escapeHtml(dec.occurred_at)}${superseded}</div>
    <div class="detail-block"><strong>核心摘要：</strong>\n${escapeHtml(dec.summary)}</div>
    <div class="detail-block"><strong>本地硬核验原话：</strong>\n「${escapeHtml(dec.quote)}」\n\n证据位置：${escapeHtml(dec.source_file)} #${escapeHtml(dec.message_id)}</div>
    ${deps ? `<div class="detail-block"><strong>绑定稿件依赖：</strong>\n${escapeHtml(deps)}</div>` : ''}
    ${actionsHtml}
  `;
  openGenericDrawer(`⭐ 重要决策 · ${dec.event_id}`, html);

  const editBtn = $('drawer-dec-edit');
  if (editBtn) {
    editBtn.addEventListener('click', () => {
      closeSidebarReader(activeRightSlot());
      openDecisionModal('edit', dec);
    });
  }
  const bindBtn = $('drawer-dec-bind');
  if (bindBtn) {
    bindBtn.addEventListener('click', async () => {
      const ref = window.prompt('请输入要绑定到此决策的项目相对路径（例如 docs/method.md）：');
      if (!ref || !ref.trim()) return;
      try {
        const res = await apiSend('PATCH', `/api/decisions/${encodeURIComponent(dec.event_id)}`, {
          project_id: dec.project_id,
          action: 'bind_dep',
          dep_refs: ref.trim(),
        });
        await refreshCurrentView();
        openDecisionDrawer(res.decision);
      } catch (err) {
        alert(`绑定失败：${err.message}`);
      }
    });
  }
  const retractBtn = $('drawer-dec-retract');
  if (retractBtn) {
    retractBtn.addEventListener('click', async () => {
      const reason = window.prompt(`确认撤回「${dec.topic}」？请输入撤回理由（至少 4 个字）：`, `撤回决定 ${dec.event_id}，暂不设替代`);
      if (!reason || !reason.trim()) return;
      try {
        await apiSend('PATCH', `/api/decisions/${encodeURIComponent(dec.event_id)}`, {
          project_id: dec.project_id,
          action: 'retract',
          summary: reason.trim(),
        });
        closeSidebarReader(activeRightSlot());
        await refreshCurrentView();
      } catch (err) {
        alert(`撤回失败：${err.message}`);
      }
    });
  }
}

async function refreshCurrentView() {
  if (state.view === 'project' && state.activeProjectId) {
    await loadProjectDetail();
  } else {
    await loadHome();
  }
}

async function openTurnDrawer(projectId, turnUid) {
  openGenericDrawer('加载脱敏原文中…', '<div class="empty-state">正在从本地 SQLite 回读完整原文与前后时间线…</div>');
  try {
    const data = await apiGet(`/api/turn?project_id=${encodeURIComponent(projectId)}&turn_uid=${encodeURIComponent(turnUid)}`);
    const e = data.entry || {};
    if (e.error) {
      openGenericDrawer('回读失败', `<div class="empty-state">${escapeHtml(e.error)}</div>`);
      return;
    }
    const filesHtml = (e.files || []).length
      ? `<div class="detail-block"><strong>本轮核实改动文件：</strong>\n${escapeHtml(e.files.join('\n'))}</div>`
      : '';
    const tlHtml = (data.timeline || []).length
      ? `<div class="detail-block"><strong>前后时间线（±2 轮）：</strong>\n${(data.timeline || [])
          .map((t) => `${t.is_anchor ? '👉 ' : '   '}[${t.created_at}] ${t.prompt_preview}`)
          .join('\n')}</div>`
      : '';
    const html = `
      <div class="detail-block"><strong>来源：</strong>${escapeHtml(e.source)} · ${escapeHtml(e.window_tag)}\n<strong>时间：</strong>${escapeHtml(e.created_at)}\n<strong>原件定位：</strong>raw/${escapeHtml(e.filename)} #${escapeHtml(e.answer_key)}</div>
      <div class="detail-block"><strong>用户提问（已脱敏）：</strong>\n${escapeHtml(e.prompt)}</div>
      <div class="detail-block"><strong>AI 回复（完整脱敏原文）：</strong>\n${escapeHtml(e.answer)}</div>
      ${filesHtml}
      ${tlHtml}
    `;
    openGenericDrawer(`完整原文回读 · ${e.source}`, html);
  } catch (err) {
    openGenericDrawer('读取失败', `<div class="empty-state">${escapeHtml(err.message)}</div>`);
  }
}

function openNewProjectModal(preset = {}) {
  const form = $('form-new-project');
  form.reset();

  const mainProjects = state.homeData?.projects || (state.projectData?.hierarchy?.main_project ? [state.projectData.hierarchy.main_project] : []);
  const parentSel = $('new-proj-parent-select');
  parentSel.innerHTML =
    `<option value="">主项目（独立大项目）</option>` +
    mainProjects.map((mp) => `<option value="${escapeHtml(mp.id)}">子项目 · 归属「${escapeHtml(mp.name)}」</option>`).join('');

  if (preset.parent_id) {
    parentSel.value = preset.parent_id;
  }
  const syncParentFields = () => {
    const isSub = Boolean(parentSel.value);
    $('modal-new-project-title').textContent = isSub ? '＋ 新建分工子项目' : '＋ 构建一个新主项目';
    $('new-proj-code-field').classList.toggle('hidden', !isSub);
    $('new-proj-root-field').classList.toggle('hidden', isSub);
  };
  parentSel.onchange = syncParentFields;
  syncParentFields();

  if (preset.template) form.elements.template.value = preset.template;
  if (preset.blocker) form.elements.blocker.value = preset.blocker;
  if (preset.todo) form.elements.next_todo.value = preset.todo;
  $('modal-new-project').classList.remove('hidden');
}

/* ==================== EVENT WIRING ==================== */
function wireEvents() {
  // Theme buttons
  $('btn-theme-light').addEventListener('click', () => applyTheme('light'));
  $('btn-theme-dark').addEventListener('click', () => applyTheme('dark'));

  // Collapsible side hint-rails and inline hint-pills
  document.querySelectorAll('[data-collapse]').forEach((btn) => {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const key = btn.dataset.collapse;
      setCollapsed(key, !state.collapsed[key]);
    });
  });
  document.querySelectorAll('[data-expand]').forEach((el) => {
    el.addEventListener('click', (ev) => {
      if (ev.target.closest('#rail-open-settings') || ev.target.closest('#rail-back-home')) return;
      const key = el.dataset.expand;
      setCollapsed(key, false);
    });
  });
  const railSettings = $('rail-open-settings');
  if (railSettings) {
    railSettings.addEventListener('click', (ev) => {
      ev.stopPropagation();
      $('modal-settings').classList.remove('hidden');
    });
  }
  const railBack = $('rail-back-home');
  if (railBack) {
    railBack.addEventListener('click', (ev) => {
      ev.stopPropagation();
      backToHome();
    });
  }

  // Docked sidebar reader controls (Back, Wide & Fullscreen toggle + Esc exit)
  document.querySelectorAll('[data-close-reader]').forEach((btn) => {
    btn.addEventListener('click', () => closeSidebarReader(btn.dataset.closeReader));
  });
  document.querySelectorAll('[data-widen-reader]').forEach((btn) => {
    btn.addEventListener('click', () => {
      toggleReaderWide(btn.dataset.widenReader);
      const isWide = state.wideReader[btn.dataset.widenReader];
      btn.textContent = isWide ? '⤡ 还原' : '⤢ 宽屏';
    });
  });
  document.querySelectorAll('[data-fullscreen-reader]').forEach((btn) => {
    btn.addEventListener('click', () => toggleReaderFullscreen(btn.dataset.fullscreenReader));
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') {
      Object.keys(state.fullscreenReader).forEach((k) => {
        if (state.fullscreenReader[k]) toggleReaderFullscreen(k, false);
      });
    }
  });

  // Modal & Drawer closers
  document.querySelectorAll('[data-close]').forEach((btn) => {
    btn.addEventListener('click', () => $(btn.dataset.close).classList.add('hidden'));
  });
  document.querySelectorAll('.modal-backdrop, .drawer-backdrop').forEach((bg) => {
    bg.addEventListener('click', (ev) => {
      if (ev.target === bg) bg.classList.add('hidden');
    });
  });

  // Home controls & Idea Dialog flow
  $('btn-open-settings').addEventListener('click', () => $('modal-settings').classList.remove('hidden'));
  $('btn-new-idea').addEventListener('click', openIdeaDialog);
  $('btn-idea-back').addEventListener('click', backToHome);
  $('btn-idea-enter-project').addEventListener('click', () => {
    if (state.ideaCreatedProjectId) openProject(state.ideaCreatedProjectId);
  });
  $('idea-input-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const box = $('idea-input-box');
    const text = box.value.trim();
    if (!text) return;
    box.value = '';
    state.ideaMessages.push({ role: 'user', text });
    renderIdeaStream();

    if (!state.ideaCreatedProjectId) {
      try {
        const res = await apiSend('POST', '/api/projects/from-idea', { idea: text });
        const proj = res.project;
        state.ideaCreatedProjectId = proj.id;
        state.ideaMessages.push({ role: 'ai', text: res.distilled.reply });
        renderIdeaStream();
        $('idea-created-text').textContent = `🎉 已自动创建新项目「${proj.name}」（${proj.template}）`;
        $('idea-created-banner').classList.remove('hidden');
        $('btn-idea-send').textContent = '继续对话';
      } catch (err) {
        state.ideaMessages.push({ role: 'ai', text: `自动立项失败：${err.message}` });
        renderIdeaStream();
      }
    } else {
      // Follow-up message inside Idea dialog -> seamlessly open the new project workspace with this prompt!
      const pid = state.ideaCreatedProjectId;
      await openProject(pid);
      $('proj-input-box').value = text;
      $('proj-input-form').dispatchEvent(new Event('submit', { cancelable: true }));
    }
  });
  $('btn-home-add-decision').addEventListener('click', () => openDecisionModal('create'));
  $('btn-proj-add-decision').addEventListener('click', () => openDecisionModal('create', null, state.activeProjectId));
  $('btn-clear-date').addEventListener('click', () => {
    state.homeDateFilter = '';
    loadHome();
  });

  // Add / Edit Decision form submission
  $('form-decision').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const mode = form.elements.mode.value;
    const eventId = form.elements.event_id.value;
    const projectId = $('dec-project-select').value;
    const topic = form.elements.topic.value.trim();
    const summary = form.elements.summary.value.trim();
    const depRefs = form.elements.dep_refs.value.trim();
    try {
      if (mode === 'edit' && eventId) {
        await apiSend('PATCH', `/api/decisions/${encodeURIComponent(eventId)}`, {
          project_id: projectId,
          action: 'edit',
          topic,
          summary,
          dep_refs: depRefs,
        });
      } else {
        await apiSend('POST', '/api/decisions', {
          project_id: projectId,
          topic,
          summary,
          dep_refs: depRefs,
        });
      }
      $('modal-decision').classList.add('hidden');
      await refreshCurrentView();
    } catch (err) {
      alert(`保存决策失败：${err.message}`);
    }
  });

  // Home project status filters
  $('home-status-filters').querySelectorAll('.filter-pill').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.homeStatusFilter = btn.dataset.filter;
      $('home-status-filters').querySelectorAll('.filter-pill').forEach((el) => el.classList.toggle('active', el === btn));
      if (state.homeData) renderHome(state.homeData);
    });
  });

  // Home starter templates
  document.querySelectorAll('.template-card').forEach((btn) => {
    btn.addEventListener('click', () => {
      openNewProjectModal({
        template: btn.dataset.tpl,
        blocker: btn.dataset.blocker,
        todo: btn.dataset.todo,
      });
    });
  });

  // Home live search (debounced)
  let searchTimer = null;
  const searchInput = $('home-search-input');
  const searchClear = $('home-search-clear');
  searchInput.addEventListener('input', () => {
    state.homeQuery = searchInput.value.trim();
    searchClear.classList.toggle('hidden', !state.homeQuery);
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadHome(), 180);
  });
  searchClear.addEventListener('click', () => {
    searchInput.value = '';
    state.homeQuery = '';
    searchClear.classList.add('hidden');
    loadHome();
  });

  // Create new main project or sub-project
  $('form-new-project').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.target);
    const payload = Object.fromEntries(fd.entries());
    const res = await apiSend('POST', '/api/projects', payload);
    ev.target.reset();
    $('modal-new-project').classList.add('hidden');
    if (state.view === 'project' && res.project?.id) {
      await openProject(res.project.id);
    } else {
      await loadHome();
    }
  });

  // Workspace navigation & status
  $('btn-back-home').addEventListener('click', backToHome);
  $('btn-toggle-proj-status').addEventListener('click', async () => {
    const cur = state.projectData?.project?.status || 'active';
    const next = cur === 'active' ? 'paused' : 'active';
    await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, { status: next });
    await loadProjectDetail();
  });

  // Edit progress modal
  $('btn-edit-progress').addEventListener('click', () => {
    const p = state.projectData?.project || {};
    const form = $('form-edit-progress');
    form.elements.status.value = p.status || 'active';
    form.elements.blocker.value = p.blocker || '';
    form.elements.next_todo.value = p.next_todo || '';
    $('modal-edit-progress').classList.remove('hidden');
  });
  $('form-edit-progress').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.target);
    await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, Object.fromEntries(fd.entries()));
    $('modal-edit-progress').classList.add('hidden');
    await loadProjectDetail();
  });

  // Add resource
  $('btn-add-resource').addEventListener('click', async () => {
    const path = window.prompt('请输入要挂载的项目相对路径（例如 docs/plan.md）：');
    if (!path || !path.trim()) return;
    const clean = path.trim();
    const existing = (state.projectData?.project?.resources || []).map((r) => ({
      path: r.path,
      label: r.label,
      checked: r.checked,
    }));
    existing.push({ path: clean, label: clean.split('/').pop(), checked: true });
    await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, { resources: existing });
    await loadProjectDetail();
  });

  // Switch session
  $('proj-session-select').addEventListener('change', (ev) => {
    state.activeSessionId = ev.target.value;
    state.focusTurnUid = '';
    state.debugMessages = [];
    loadProjectDetail();
  });

  // Recall rules explanation drawer
  $('btn-recall-rules').addEventListener('click', () => {
    const r = state.homeData?.system?.memory_rules || {};
    openGenericDrawer(
      '热 / 温 / 冷记忆分级、降级与归档机制',
      `<div class="detail-block"><strong>1. 🔴 什么时候评为热记忆（保留完整上下文）？</strong>
• 得分 ≥ ${r.hot_min ?? 3.2}，或同一时期命中 ≥ ${r.hot_hits ?? 2} 个核心实义词，或触发「刚才/继续」时间续接。
• 仅保留最相关的前 ${r.hot_periods ?? 2} 个活跃时期（首条 ≤ ${r.primary_answer_cap ?? 2500} 字，次条 ≤ ${r.hot_answer_cap ?? 950} 字）。

<strong>2. 🟡 谁会被降级为温记忆（压缩为 ≤ ${r.warm_summary_cap ?? 240} 字摘要）？</strong>
• <strong>相关性降级</strong>：得分介于 ${r.warm_min ?? 1.35} ~ ${r.hot_min ?? 3.2} 之间，只需轻量摘要提示。
• <strong>名额挤出降级</strong>：虽达到热记忆分数，但排在前 ${r.hot_periods ?? 2} 个最热时期之后，为省 Token 自动降级为温摘要。

<strong>3. ❄️ 什么时候归档至冷记忆（不自动注入）？</strong>
• 得分低于 ${r.warm_min ?? 1.35} 或未命中当前核心实义词；
• 超出本轮召回上限或超出 ${r.context_limit ?? 4500} 字上下文预算。
• <strong>安全保障</strong>：归档绝不删除原件，所有冷记忆永久留在 SQLite 索引中，随时可点击按需回读全文与前后时间线。</div>`
    );
  });

  // Linked Agent / Model / Effort selectors
  $('proj-agent-select').addEventListener('change', async (ev) => {
    const newAgent = ev.target.value;
    const obj = (state.agentCatalog || []).find((a) => a.id === newAgent);
    const defaultModel = obj?.detected_model || obj?.models?.[0] || '';
    const defaultEffort = obj?.detected_effort || 'medium';
    syncAgentModelSelectors(newAgent, defaultModel, defaultEffort);
    await persistProjectEngineSelection();
  });

  $('proj-model-select').addEventListener('change', async (ev) => {
    const val = ev.target.value;
    const curAgent = $('proj-agent-select').value;
    if (val === CUSTOM_MODEL_SENTINEL) {
      const added = await promptAddCustomModel(curAgent);
      if (added) {
        syncAgentModelSelectors(curAgent, added, $('proj-effort-select').value);
        await persistProjectEngineSelection();
      } else {
        const p = state.projectData?.project || {};
        syncAgentModelSelectors(curAgent, p.active_model, p.reasoning_effort);
      }
      return;
    }
    await persistProjectEngineSelection();
  });

  $('proj-effort-select').addEventListener('change', async () => {
    await persistProjectEngineSelection();
  });

  // Live recall debug input submission
  $('proj-input-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const box = $('proj-input-box');
    const q = box.value.trim();
    if (!q) return;
    box.value = '';
    const agent = $('proj-agent-select').value;
    const model = $('proj-model-select').value;
    const agentObj = (state.agentCatalog || []).find((a) => a.id === agent);
    const effortTxt = agentObj?.supports_effort ? ` · 推理:${EFFORT_LABELS[$('proj-effort-select').value] || '中'}` : '';
    const engineLabel = `${agentObj?.name || agent} / ${model}${effortTxt}`;
    const useMemory = $('proj-use-memory').checked;
    const recall = await apiSend('POST', '/api/recall', {
      project_id: state.activeProjectId,
      query: q,
      session_id: state.activeSessionId,
      use_memory: useMemory,
    });
    const uid = `debug-${Date.now()}`;
    const injectedTok = recall.budget?.used_tokens || 0;
    const qTok = Math.max(1, Math.round(q.length * 0.65));
    const reply = `[Slice 1 实时记忆调试 · 当前执行：${engineLabel}]\n已运行真实 FTS5 检索引擎：命中 ${(recall.hot || []).length} 条热记忆、${(recall.warm || []).length} 条温记忆，归档 ${recall.cold_archive?.total_cold_count ?? 0} 轮至冷层（上下文注入 ${recall.budget?.used_chars ?? 0} 字 / 约 ${injectedTok} tok）。\n请在右侧查看每条记忆的精确得分、降级理由与归档依据。接入 Slice 3 Harness 后，将直接把此组合（${engineLabel}）传给对应 CLI/API 执行。`;
    state.debugMessages.push({
      turn_uid: uid,
      source: engineLabel,
      window_tag: '实时调试',
      created_at: new Date().toISOString().slice(0, 19),
      prompt: q,
      answer: reply,
      est_tokens: qTok + injectedTok,
    });
    state.focusTurnUid = uid;
    renderChatStream(state.projectData?.messages || []);
    renderRecallPanel(recall);
    updateTokenCounter({
      turn_tokens: qTok + injectedTok,
      session_tokens: (state.projectData?.token_counter?.session_tokens || 0) + qTok + injectedTok,
      injected_memory_tokens: injectedTok,
    });
  });
}

/* ==================== BOOT ==================== */
async function init() {
  applyTheme(localStorage.getItem('weavedesk_theme') || 'light');
  applyCollapseLayout();
  wireEvents();
  await loadHome();
}

init().catch((err) => {
  console.error(err);
  alert(`加载 WeaveDesk 失败：${err.message}`);
});
