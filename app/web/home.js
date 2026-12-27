import { renderSettingsInfo } from './agents.js';
import { $, escapeHtml, fmtNum, fmtTime, apiSend } from './api.js';
import { openGlobalRuleModal, openGlobalRuleReader } from './decisions.js';
import { setCollapsed, openModal, applyCollapseLayout, updateHomeCollapseHints } from './layout.js';
import { prioClass } from './memory.js';
import { openProject, backToHome, openNewProjectModal } from './projects.js';
import { closeSidebarReader, openTurnDrawer } from './readers.js';
import { STARTER_TEMPLATES, state } from './state.js';
import { loadHome } from './views.js';

/* ==================== HOME VIEW ==================== */
export function renderHome(data) {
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
    <span class="sys-chip">可用引擎 ${readyAgents}/${state.agentCatalog.length}</span>
    ${data.system?.ollama_online ? '<span class="sys-chip">Ollama 在线</span>' : ''}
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
      <div class="kpi-value">${ov.active_projects ?? 0} <span class="kpi-value-unit">主 · ${ov.total_subprojects ?? 0} 子</span></div>
      <div class="kpi-sub">${ov.attention_projects ? `${ov.attention_projects} 项待裁定` : '主/子项目分工清晰'}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">长期记忆资产</div>
      <div class="kpi-value">${fmtNum(ov.total_turns ?? 0)} <span class="kpi-value-unit">轮</span></div>
      <div class="kpi-sub">${ov.total_decisions ?? 0} 决策 · ${ov.total_deliverables ?? 0} 交付</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">近 8 周 Token（估算）</div>
      <div class="kpi-value">${fmtNum(calTotal)}</div>
      <div class="kpi-sub">${data.calendar?.peak_day ? `峰值 ${data.calendar.peak_day.date.slice(5)} · ${fmtNum(data.calendar.peak_day.tokens)}` : '按日热力图实时聚合'}</div>
    </div>
    <div class="kpi-card kpi-card-clickable" id="kpi-sync-card">
      <div class="kpi-label">多 Agent 与跨端</div>
      <div class="kpi-value">${readyAgentsCnt} <span class="kpi-value-unit">/ ${totalAgentsCnt} 在线</span></div>
      <div class="kpi-sub">${escapeHtml(syncText)} · 详情</div>
    </div>
  `;
  const kpiSyncCard = $('kpi-sync-card');
  if (kpiSyncCard) kpiSyncCard.addEventListener('click', () => openModal('modal-settings'));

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
                : `<span class="subprojects-empty">暂无子项目，点击右上「＋ 子项目」拆分模块</span>`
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
          <div class="card-engine-pill" title="当前项目绑定的 Agent 与模型">${escapeHtml(p.active_agent || 'Antigravity')} · ${escapeHtml(p.active_model || '默认模型')}</div>
          <div class="card-activity">
            <div class="card-activity-label">最近动过什么</div>
            <div class="card-activity-text">${escapeHtml(recentLine + recentFile)}</div>
          </div>
          ${subsHtml}
          ${p.blocker ? `<div class="card-blocker" title="${escapeHtml(p.blocker)}">卡点：${escapeHtml(p.blocker)}</div>` : ''}
          ${p.next_todo ? `<div class="card-todo" title="${escapeHtml(p.next_todo)}">下一步：${escapeHtml(p.next_todo)}</div>` : ''}
          <div class="card-stats">
            <span>${p.stats.turn_count} 轮</span>
            <span>${p.stats.decision_count} 决策</span>
            <span>${p.stats.deliverable_count} 文件</span>
            <span>${fmtNum(p.stats.estimated_tokens)} tok</span>
          </div>
        </article>`;
    })
    .join('');

  const addTileHtml = `
    <button type="button" class="project-card-add" id="btn-inline-add-project">
      <span class="project-card-add-icon">＋</span>
      <span class="project-card-add-title">新建或挂载主项目</span>
      <span class="project-card-add-sub">支持在主项目下按 01/02… 拆分分工子项目</span>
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

  // Adaptive empty-state priority: lift "New Idea" Hub to top when user has 0 projects
  const isEmptyWorkspace = allProjects.length === 0;
  const homeCenter = $('home-center-col');
  if (homeCenter) homeCenter.classList.toggle('is-empty-workspace', isEmptyWorkspace);
  const ideaHub = $('home-idea-hub');
  if (ideaHub) ideaHub.classList.toggle('is-primary-hero', isEmptyWorkspace);
  const ideaBadge = $('home-idea-badge');
  if (ideaBadge) {
    ideaBadge.textContent = isEmptyWorkspace
      ? '首次使用 · 说一句大白话，10 秒建好你的第一个项目'
      : '零门槛 · 说句大白话就能开始';
  }

  // Right A: Global Rules (applies to ALL projects & ALL conversations)
  const rules = data.global_rules || [];
  const enabledRules = rules.filter((r) => r.enabled !== false);
  $('home-decisions-count').textContent = String(enabledRules.length);
  const decEl = $('home-decisions-list');
  if (!rules.length) {
    decEl.innerHTML = `<div class="empty-state">${state.homeQuery ? '无匹配的全局规定' : '尚未设置全局规定，点击右上「＋ 添加」新建'}</div>`;
  } else {
    decEl.innerHTML = rules
      .map((r) => {
        const enabled = r.enabled !== false;
        return `
          <div class="decision-card ${enabled ? '' : 'rule-card-disabled'}" data-rule-id="${escapeHtml(r.id)}">
            <div class="dec-top">
              <span class="dec-topic">${escapeHtml(r.title)}</span>
              <span class="dec-card-actions">
                <button class="dec-inline-edit" data-edit-rule="${escapeHtml(r.id)}" title="修改此全局规定">修改</button>
                <span class="dec-badge ${enabled ? 'dec-active' : 'dec-other'}">${enabled ? '全局生效' : '已停用'}</span>
              </span>
            </div>
            <div class="dec-summary">${escapeHtml(r.content)}</div>
            <div class="mem-meta">
              <span>${escapeHtml(r.id)} · 全项目/全对话必遵守</span>
              <span>${escapeHtml(fmtTime(r.updated_at || r.created_at))}</span>
            </div>
          </div>`;
      })
      .join('');

    decEl.querySelectorAll('.decision-card[data-rule-id]').forEach((el) => {
      const rule = rules.find((x) => x.id === el.dataset.ruleId);
      el.addEventListener('click', (ev) => {
        if (ev.target.closest('.dec-inline-edit')) return;
        openGlobalRuleReader(rule);
      });
    });
    decEl.querySelectorAll('.dec-inline-edit[data-edit-rule]').forEach((btn) => {
      const rule = rules.find((x) => x.id === btn.dataset.editRule);
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        openGlobalRuleModal(rule);
      });
    });
  }

  // Right B: Separated Memories (prioritizing most recent Hot Memories with priority color dots)
  const mems = data.memories || [];
  const hotCount = mems.filter((m) => m.memory_tier === 'hot').length;
  $('home-memories-count').textContent = state.homeQuery ? `${mems.length} 命中` : `${hotCount} 高优 / ${mems.length}`;
  const memEl = $('home-memories-list');
  if (!mems.length) {
    memEl.innerHTML = `<div class="empty-state">${state.homeQuery ? '未搜到相关记忆' : '暂无记忆条目'}</div>`;
  } else {
    memEl.innerHTML = mems
      .map((m, idx) => {
        const isHot = m.memory_tier === 'hot';
        const prio = m.priority || (isHot ? 'red' : 'orange');
        const tierLabel = m.memory_tier_label || (isHot ? '最近热记忆' : '温记忆');
        return `
        <div class="memory-card ${prioClass(prio)}" data-proj="${escapeHtml(m.project_id)}" data-uid="${escapeHtml(m.turn_uid)}">
          <div class="mem-top-row">
            <span class="mem-tier-pill ${prioClass(prio)}"><i class="prio-dot" aria-hidden="true"></i>${escapeHtml(tierLabel)}</span>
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

/* ==================== STARTER TEMPLATES & NEW IDEA DIALOG ==================== */
function renderStarterTemplates(containerId, inIdeaView = false) {
  const el = $(containerId);
  if (!el) return;
  el.innerHTML = STARTER_TEMPLATES.map(
    (t, idx) => `
      <div class="template-card" role="button" tabindex="0" data-tpl-idx="${idx}" title="用该场景填入项目想法">
        <div class="tpl-head">
          <span class="tpl-title">${escapeHtml(t.title)}</span>
          <span class="tpl-head-right">
            <span class="tpl-tag">${escapeHtml(t.tag)}</span>
            <button type="button" class="tpl-form-btn" data-tpl-form-idx="${idx}" title="直接打开建项表单">填表</button>
          </span>
        </div>
        <div class="tpl-desc">${escapeHtml(t.desc)}</div>
      </div>`
  ).join('');

  el.querySelectorAll('.tpl-form-btn').forEach((btn) => {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const t = STARTER_TEMPLATES[Number(btn.dataset.tplFormIdx)];
      if (!t) return;
      openNewProjectModal({ template: t.tpl, blocker: t.blocker, todo: t.todo });
    });
  });

  el.querySelectorAll('.template-card').forEach((card) => {
    const activate = () => {
      const t = STARTER_TEMPLATES[Number(card.dataset.tplIdx)];
      if (!t) return;
      if (inIdeaView) {
        setCollapsed('ideaTpl', true);
        const box = $('idea-input-box');
        if (box) {
          box.value = t.prompt;
          box.focus();
          box.setSelectionRange(box.value.length, box.value.length);
        }
      } else {
        openIdeaDialog({ prefillPrompt: t.prompt });
      }
    };
    card.addEventListener('click', (ev) => {
      if (ev.target.closest('.tpl-form-btn')) return;
      activate();
    });
    card.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' || ev.key === ' ') {
        ev.preventDefault();
        activate();
      }
    });
  });
}

function openIdeaDialog(opts = {}) {
  const options = opts && typeof opts === 'object' && !('target' in opts) ? opts : {};
  closeSidebarReader('homeRight');
  closeSidebarReader('projLeft');
  closeSidebarReader('projRight');
  state.view = 'idea';
  state.ideaCreatedProjectId = '';
  state.ideaFlow = { idea: '' };
  $('view-home').classList.add('hidden');
  $('view-project').classList.add('hidden');
  $('view-idea').classList.remove('hidden');
  $('idea-created-banner').classList.add('hidden');
  $('idea-draft-form').classList.add('hidden');
  $('idea-error').textContent = '';
  $('btn-idea-send').disabled = false;
  setIdeaInputVisible(true);
  renderStarterTemplates('idea-tpl-body', true);
  applyCollapseLayout();

  const box = $('idea-input-box');
  box.value = options.prefillPrompt || '';
  if (options.autoSubmit && options.prefillPrompt) {
    $('idea-input-form').requestSubmit();
  } else {
    box.focus();
    box.setSelectionRange(box.value.length, box.value.length);
  }
}

function setIdeaInputVisible(visible) {
  for (const id of ['idea-tpl-section', 'idea-starter-chips', 'idea-input-form']) {
    $(id).classList.toggle('hidden', !visible);
  }
}

/* ==================== IDEA PLACEHOLDER CAROUSEL ==================== */
const IDEA_PLACEHOLDERS = [
  '比如：“我想整理毕业论文文献，顺便把实验章节的大纲先理出来”…',
  '比如：“帮我做一个每天晚上复盘和记习惯的轻量本地工具”…',
  '比如：“我想写一本非虚构长文，先锁定核心论点和章节结构”…',
  '比如：“距离考研/考证还有 3 个月，帮我按薄弱专题排个复习计划”…',
  '比如：“把最近三次项目会议的决议、负责人和卡点整理成跟进台账”…',
  '比如：“我想对比 5 个同类产品的交互体验，沉淀一份有据可查的调研报告”…',
];

let ideaPlaceholderTimer = null;
let ideaPlaceholderIdx = 0;

export function startIdeaPlaceholderCarousel() {
  if (ideaPlaceholderTimer) return;
  const inputs = [$('home-idea-input'), $('idea-input-box')].filter(Boolean);
  if (!inputs.length) return;

  const applyIdx = (idx, animate = true) => {
    const nextText = IDEA_PLACEHOLDERS[idx % IDEA_PLACEHOLDERS.length];
    inputs.forEach((inp) => {
      if (document.activeElement === inp || inp.value.trim()) return;
      if (!animate) {
        inp.placeholder = nextText;
        return;
      }
      inp.classList.add('is-ph-fading');
      setTimeout(() => {
        if (document.activeElement !== inp && !inp.value.trim()) {
          inp.placeholder = nextText;
        }
        inp.classList.remove('is-ph-fading');
      }, 180);
    });
  };

  applyIdx(0, false);
  ideaPlaceholderTimer = setInterval(() => {
    ideaPlaceholderIdx = (ideaPlaceholderIdx + 1) % IDEA_PLACEHOLDERS.length;
    applyIdx(ideaPlaceholderIdx, true);
  }, 3600);
}

export function wireIdeasEvents() {
  $('btn-new-idea').addEventListener('click', () => openIdeaDialog());
  const homeIdeaForm = $('home-idea-form');
  if (homeIdeaForm) {
    homeIdeaForm.addEventListener('submit', (ev) => {
      ev.preventDefault();
      const input = $('home-idea-input');
      const val = (input?.value || '').trim();
      if (input) input.value = '';
      if (val) {
        openIdeaDialog({ prefillPrompt: val, autoSubmit: true });
      } else {
        openIdeaDialog();
      }
    });
  }
  document.querySelectorAll('#home-idea-quick-chips [data-idea-prompt]').forEach((btn) => {
    btn.addEventListener('click', () => {
      openIdeaDialog({ prefillPrompt: btn.dataset.ideaPrompt || '' });
    });
  });
  document.querySelectorAll('#idea-starter-chips [data-idea-fill]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const box = $('idea-input-box');
      if (!box) return;
      box.value = btn.dataset.ideaFill || '';
      box.focus();
      box.setSelectionRange(box.value.length, box.value.length);
    });
  });
  renderStarterTemplates('home-tpl-body', false);
  renderStarterTemplates('idea-tpl-body', true);

  $('btn-idea-back').addEventListener('click', backToHome);
  $('btn-idea-enter-project').addEventListener('click', () => {
    if (state.ideaCreatedProjectId) openProject(state.ideaCreatedProjectId);
  });
  $('idea-input-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const box = $('idea-input-box');
    const idea = box.value.trim();
    const flow = state.ideaFlow;
    const button = $('btn-idea-send');
    const error = $('idea-error');
    if (button.disabled || !idea) return;
    error.textContent = '';
    button.disabled = true;
    try {
      const { draft } = await apiSend('POST', '/api/projects/from-idea/draft', { idea });
      if (state.view !== 'idea' || state.ideaFlow !== flow || box.value.trim() !== idea) return;
      flow.idea = idea;
      const form = $('idea-draft-form');
      for (const [field, value] of Object.entries(draft)) {
        form.elements.namedItem(field).value = value;
      }
      setIdeaInputVisible(false);
      form.classList.remove('hidden');
      form.elements.namedItem('title').focus();
    } catch (err) {
      if (state.view === 'idea' && state.ideaFlow === flow) {
        error.textContent = `生成草稿失败：${err.message}`;
      }
    } finally {
      if (state.ideaFlow === flow) button.disabled = false;
    }
  });
  $('btn-revise-idea').addEventListener('click', () => {
    state.ideaFlow.idea = '';
    $('idea-draft-form').classList.add('hidden');
    $('idea-error').textContent = '';
    setIdeaInputVisible(true);
    $('idea-input-box').focus();
  });
  $('idea-draft-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const form = ev.currentTarget;
    const button = $('btn-confirm-idea');
    const revise = $('btn-revise-idea');
    const back = $('btn-idea-back');
    const error = $('idea-error');
    const idea = state.ideaFlow.idea;
    if (button.disabled || !idea) return;
    const payload = Object.fromEntries(new FormData(form));
    if (!payload.title.trim() || !payload.template.trim()) {
      error.textContent = '请填写项目名称和方向。';
      return;
    }
    error.textContent = '';
    button.disabled = revise.disabled = back.disabled = true;
    try {
      const { project } = await apiSend('POST', '/api/projects/from-idea', { ...payload, idea });
      state.ideaFlow.idea = '';
      state.ideaCreatedProjectId = project.id;
      form.classList.add('hidden');
      $('idea-created-text').textContent = `已创建项目「${project.name}」`;
      $('idea-created-banner').classList.remove('hidden');
      $('btn-idea-enter-project').focus();
    } catch (err) {
      error.textContent = `创建项目失败：${err.message}`;
    } finally {
      button.disabled = revise.disabled = back.disabled = false;
    }
  });
}

export function wireHomeEvents() {
  // Home project status filters
  $('home-status-filters').querySelectorAll('.filter-pill').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.homeStatusFilter = btn.dataset.filter;
      $('home-status-filters').querySelectorAll('.filter-pill').forEach((el) => el.classList.toggle('active', el === btn));
      if (state.homeData) renderHome(state.homeData);
    });
  });

  // Starter templates are dynamically rendered & wired by renderStarterTemplates()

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
}
