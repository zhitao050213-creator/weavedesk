import { $, escapeHtml, fmtNum, fmtTime, apiSend } from './api.js';
import { openAllGlobalRulesReader, openDecisionDrawer } from './decisions.js';
import { updateProjectCollapseHints } from './layout.js';
import { openProjectFileInSidebar, openGenericDrawer, openTurnDrawer } from './readers.js';
import { FALLBACK_BUDGET_PRESETS, FALLBACK_TASK_INTENTS, state } from './state.js';

export function buildRecallParams() {
  const prefs = state.recallPrefs || {};
  const readback = prefs.memoryReadback && $('proj-agent-select')?.value === 'Ollama';
  const overrides = {};
  for (const [uid, lvl] of Object.entries(prefs.viewOverrides || {})) {
    const n = Number(lvl);
    if (uid && Number.isInteger(n) && n >= 0 && n <= 3) {
      overrides[uid] = n;
    }
  }
  return {
    memory_readback: Boolean(readback),
    memory_mode: !readback && prefs.memoryMode === 'classic' ? 'classic' : 'dynamic',
    budget_preset: readback ? 'compact' : ['compact', 'standard', 'detailed'].includes(prefs.budgetPreset)
      ? prefs.budgetPreset
      : 'standard',
    task_intent: typeof prefs.taskIntent === 'string' ? prefs.taskIntent : '',
    view_overrides: overrides,
  };
}

function getActiveRecallQuery() {
  const inputVal = ($('proj-input-box')?.value || '').trim();
  if (inputVal) return inputVal;
  if (state.lastRecallQuery) return state.lastRecallQuery;
  const allMsgs = [...(state.projectData?.messages || []), ...(state.debugMessages || [])];
  if (state.focusTurnUid) {
    const focused = allMsgs.find((m) => m.turn_uid === state.focusTurnUid);
    if (focused?.prompt) return String(focused.prompt).trim();
  }
  const recallQuery = (state.projectData?.recall?.query || '').trim();
  if (recallQuery) return recallQuery;
  const lastMsg = allMsgs[allMsgs.length - 1];
  return lastMsg?.prompt ? String(lastMsg.prompt).trim() : '';
}

export function updateSavingsHint(tcOverride = null, recallOverride = null) {
  const el = $('proj-savings-hint');
  if (!el) return;
  const tc = tcOverride || state.projectData?.token_counter || {};
  const recall = recallOverride || state.projectData?.recall || {};
  const parts = [];
  if (tc.resumed) {
    parts.push('延续当前对话');
  }
  const cacheRead = Number(tc.cache_read_tokens || 0);
  if (cacheRead > 0) {
    parts.push(`本轮缓存读取 ${cacheRead.toLocaleString('zh-CN')} tok`);
  }
  const skipped = Number(recall.skipped_seen_count || 0);
  if (skipped > 0) {
    parts.push(`已跳过 ${skipped} 条本会话已读记忆`);
  }
  if (!parts.length) {
    el.textContent = '';
    el.classList.add('hidden');
    return;
  }
  el.textContent = parts.join(' · ');
  el.classList.remove('hidden');
}

export function updateTokenCounter(tc) {
  if (!tc) return;
  $('proj-turn-tokens').textContent = fmtNum(tc.turn_tokens);
  const exactTag = tc.exact ? '实测 · ' : '';
  $('proj-token-breakdown').textContent = `${exactTag}注入记忆 ${fmtNum(tc.injected_memory_tokens)} tok · 本会话累计 ${fmtNum(tc.session_tokens)} tok`;
  // Update rail/pill hints on live token or recall changes
  if (state.projectData) {
    state.projectData.token_counter = { ...(state.projectData.token_counter || {}), ...(tc || {}) };
    updateProjectCollapseHints(state.projectData);
  }
  updateSavingsHint(state.projectData?.token_counter || tc);
}

/* ==================== WHITE-BOX RECALL PANEL (granular focus lens) ==================== */
// Four priority colors replace emoji markers: red > orange > blue > green (normal / already read).
const PRIORITY_CLASSES = ['red', 'orange', 'blue', 'green'];
const FALLBACK_VIEW_LEVELS = [
  { level: 0, label: '仅目录' },
  { level: 1, label: '短摘录' },
  { level: 2, label: '核心摘要' },
  { level: 3, label: '详细证据' },
];

export function prioClass(priority) {
  return PRIORITY_CLASSES.includes(priority) ? `prio-${priority}` : 'prio-blue';
}

function itemPriority(item) {
  if (item?.priority) return item.priority;
  return item?.tier === 'hot' ? 'red' : 'orange';
}

function fmtHours(hours) {
  const h = Number(hours || 0);
  if (h <= 0) return '';
  if (h >= 48) return `${Math.round(h / 24)} 天`;
  return `${Math.round(h)} 小时`;
}

function hasViewOverrides() {
  return Object.keys(state.recallPrefs.viewOverrides || {}).length > 0;
}

function setViewOverride(uid, level, reveal = false) {
  const n = Number(level);
  if (!uid || !Number.isInteger(n)) return;
  state.recallPrefs.viewOverrides[uid] = Math.max(0, Math.min(3, n));
  refreshRecallWithPrefs(reveal ? uid : '');
}

function clearViewOverride(uid) {
  if (!uid || !state.recallPrefs.viewOverrides) return;
  delete state.recallPrefs.viewOverrides[uid];
  refreshRecallWithPrefs();
}

function resetAllViewOverrides() {
  state.recallPrefs.viewOverrides = {};
  refreshRecallWithPrefs();
}

function recallInjectedItems(recall) {
  if (Array.isArray(recall?.injected) && recall.injected.length) return recall.injected;
  return [...(recall?.hot || []), ...(recall?.warm || [])];
}

function renderBudgetSpectrum(recall) {
  const b = recall?.budget || {};
  const max = Number(b.max_chars || 0);
  const used = Number(b.used_chars || 0);
  const segs =
    max > 0
      ? recallInjectedItems(recall)
          .map((it) => {
            const pct = Math.max(0.6, Math.min(100, (Number(it.used_chars || 0) / max) * 100));
            const tip = `${it.view_label || it.slot_label || ''} · ${fmtNum(it.used_chars || 0)} 字 · ${it.prompt_preview || ''}`;
            return `<span class="budget-seg ${prioClass(itemPriority(it))}" data-seg-uid="${escapeHtml(it.turn_uid || '')}" style="width:${pct.toFixed(2)}%" title="${escapeHtml(tip)}"></span>`;
          })
          .join('')
      : '';
  return `
    <div class="budget-spectrum">
      <div class="budget-spectrum-label">
        <span>已用 <strong>${fmtNum(used)}</strong> / ${fmtNum(max)} 字</span>
        <span>约 ${fmtNum(b.used_tokens || 0)} tok</span>
      </div>
      <div class="budget-track ${max > 0 && used > max ? 'is-over' : ''}" role="img" aria-label="记忆预算占用 ${used} / ${max} 字">${segs}</div>
    </div>`;
}

export function renderRecallControlBar(recall) {
  const bar = $('recall-control-bar');
  if (!bar) return;
  const presets = Array.isArray(recall?.budget_presets) && recall.budget_presets.length
    ? recall.budget_presets
    : FALLBACK_BUDGET_PRESETS;
  const intents = Array.isArray(recall?.available_intents) && recall.available_intents.length
    ? recall.available_intents
    : FALLBACK_TASK_INTENTS;
  const canReadback = $('proj-agent-select')?.value === 'Ollama';
  const readback = canReadback && state.recallPrefs.memoryReadback;
  const activeMode = readback ? 'readback' : state.recallPrefs.memoryMode === 'classic' ? 'classic' : 'dynamic';
  const activeBudget = readback ? 'compact' : state.recallPrefs.budgetPreset || 'standard';
  const manualIntent = state.recallPrefs.taskIntent || '';
  const detectedIntent = recall?.detected_task_intent || '';
  const resolveIntentLabel = (id) => {
    if (!id) return '自动识别';
    const found = intents.find((it) => it.id === id);
    return found?.label || id;
  };
  const intentText = manualIntent
    ? `${resolveIntentLabel(manualIntent)} · 已锁定`
    : detectedIntent
      ? `${resolveIntentLabel(detectedIntent)} · 自动`
      : '自动识别';
  const tp = recall?.time_profile;
  const halfLife = tp?.enabled ? fmtHours(tp.half_life_hours) : '';
  const timeText = tp?.label ? `${tp.label}${halfLife ? ` · 半衰期 ${halfLife}` : ''}` : '';

  const presetBtns = presets
    .map((p) => {
      const tipParts = [p.label || p.id];
      if (p.max_chars) tipParts.push(`约 ${p.max_chars} 字`);
      if (p.max_tokens) tipParts.push(`约 ${fmtNum(p.max_tokens)} tok`);
      return `<button type="button" class="recall-seg-btn ${activeBudget === p.id ? 'active' : ''}" data-recall-budget="${escapeHtml(p.id)}" title="${escapeHtml(tipParts.join(' · '))}" ${readback ? 'disabled' : ''}>${escapeHtml(p.label || p.id)}</button>`;
    })
    .join('');

  const intentTray = state.intentPickerOpen
    ? `<div class="recall-intent-tray" role="group" aria-label="切换任务意图">
        <button type="button" class="recall-intent-opt ${!manualIntent ? 'active' : ''}" data-recall-intent="">自动</button>
        ${intents
          .map(
            (it) =>
              `<button type="button" class="recall-intent-opt ${manualIntent === it.id ? 'active' : ''}" data-recall-intent="${escapeHtml(it.id)}">${escapeHtml(it.label || it.id)}</button>`
          )
          .join('')}
      </div>`
    : '';

  bar.innerHTML = `
    ${renderBudgetSpectrum(recall)}
    <div class="recall-control-row">
      <div class="recall-seg-group" role="group" aria-label="记忆预算档位">${presetBtns}</div>
      <div class="recall-seg-group" role="group" aria-label="记忆模式">
        <button type="button" class="recall-seg-btn ${activeMode === 'dynamic' ? 'active' : ''}" data-recall-mode="dynamic" title="按需缩放每条记忆的清晰度">智能缩放</button>
        <button type="button" class="recall-seg-btn ${activeMode === 'classic' ? 'active' : ''}" data-recall-mode="classic" title="经典热 / 温 / 冷固定分层">经典分层</button>
        ${canReadback ? `<button type="button" class="recall-seg-btn ${readback ? 'active' : ''}" data-recall-mode="readback" title="先送紧凑记忆，再由本机模型决定是否回读原文">自主回读</button>` : ''}
      </div>
    </div>
    <div class="recall-intent-row">
      <button type="button" id="btn-recall-intent-toggle" class="recall-intent-pill ${manualIntent ? 'is-manual' : ''}" aria-expanded="${state.intentPickerOpen ? 'true' : 'false'}" title="点击切换或锁定当前任务意图；时间策略随意图自动变化">
        <span class="recall-intent-text">${escapeHtml(intentText)}</span>
        ${timeText ? `<span class="recall-intent-time">${escapeHtml(timeText)}</span>` : ''}
        <span class="recall-intent-caret">${state.intentPickerOpen ? '▴' : '▾'}</span>
      </button>
      ${hasViewOverrides() ? '<button type="button" id="btn-recall-reset" class="chip-btn recall-reset-btn" title="清除所有手动调档与拉入，交还给自动分配">恢复自动分配</button>' : ''}
    </div>
    ${intentTray}
  `;

  bar.querySelectorAll('[data-recall-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const nextMode = btn.dataset.recallMode;
      if (activeMode === nextMode) return;
      state.recallPrefs.memoryReadback = nextMode === 'readback';
      if (!state.recallPrefs.memoryReadback) state.recallPrefs.memoryMode = nextMode;
      renderRecallControlBar(state.projectData?.recall || recall);
      refreshRecallWithPrefs();
    });
  });

  bar.querySelectorAll('[data-recall-budget]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const nextBudget = btn.dataset.recallBudget || 'standard';
      if (state.recallPrefs.budgetPreset === nextBudget) return;
      state.recallPrefs.budgetPreset = nextBudget;
      renderRecallControlBar(state.projectData?.recall || recall);
      refreshRecallWithPrefs();
    });
  });

  const intentToggle = bar.querySelector('#btn-recall-intent-toggle');
  if (intentToggle) {
    intentToggle.addEventListener('click', () => {
      state.intentPickerOpen = !state.intentPickerOpen;
      renderRecallControlBar(state.projectData?.recall || recall);
    });
  }

  bar.querySelectorAll('[data-recall-intent]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.recallPrefs.taskIntent = btn.dataset.recallIntent || '';
      state.intentPickerOpen = false;
      renderRecallControlBar(state.projectData?.recall || recall);
      refreshRecallWithPrefs();
    });
  });

  const resetBtn = bar.querySelector('#btn-recall-reset');
  if (resetBtn) resetBtn.addEventListener('click', resetAllViewOverrides);

  // Budget segments point at their cards: hover highlights, click scrolls into view.
  bar.querySelectorAll('.budget-seg[data-seg-uid]').forEach((seg) => {
    const findCard = () => injectedCard(seg.dataset.segUid);
    seg.addEventListener('mouseenter', () => findCard()?.classList.add('is-linked'));
    seg.addEventListener('mouseleave', () => findCard()?.classList.remove('is-linked'));
    seg.addEventListener('click', () => findCard()?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }));
  });
}

function injectedCard(uid) {
  return Array.from($('recall-injected-group').querySelectorAll('.recall-card[data-uid]'))
    .find(card => card.dataset.uid === uid);
}

export async function refreshRecallWithPrefs(revealUid = '') {
  if (!state.activeProjectId) return;
  const q = getActiveRecallQuery();
  if (!q) {
    renderRecallControlBar(state.projectData?.recall);
    return;
  }
  const reqSeq = ++state.recallRequestSeq;
  const projectId = state.activeProjectId;
  const sessionId = state.activeSessionId;
  const messages = state.debugMessages;
  const useMemory = $('proj-use-memory') ? $('proj-use-memory').checked : true;
  const scrollEl = $('recall-scroll');
  if (scrollEl) scrollEl.classList.add('is-updating');
  try {
    const recall = await apiSend('POST', '/api/recall', {
      project_id: projectId,
      query: q,
      session_id: sessionId,
      use_memory: useMemory,
      ...buildRecallParams(),
    });
    if (
      reqSeq !== state.recallRequestSeq ||
      state.view !== 'project' ||
      state.activeProjectId !== projectId ||
      state.activeSessionId !== sessionId ||
      messages !== state.debugMessages
    ) {
      return;
    }
    state.lastRecallQuery = q;
    renderRecallPanel(recall);
    if (revealUid) {
      const card = injectedCard(revealUid);
      if (card) {
        card.scrollIntoView({ block: 'nearest' });
        card.querySelector('.override-chip')?.focus({ preventScroll: true });
      } else {
        $('proj-recall-error').textContent = '该条记忆未能入选，请检查当前问题和记忆预算。';
      }
    }
    if (state.projectData?.token_counter) {
      updateTokenCounter({
        ...state.projectData.token_counter,
        injected_memory_tokens: recall.budget?.used_tokens || 0,
      });
    }
  } catch (err) {
    const errEl = $('proj-recall-error');
    if (errEl && reqSeq === state.recallRequestSeq) {
      errEl.textContent = `刷新记忆召回失败：${err.message}`;
    }
  } finally {
    if (scrollEl && reqSeq === state.recallRequestSeq) {
      scrollEl.classList.remove('is-updating');
    }
  }
}

function renderEvidenceBadges(badges) {
  if (!Array.isArray(badges) || !badges.length) return '';
  const items = badges
    .filter((b) => b && b.text)
    .map((b) => {
      const text = String(b.text);
      if (b.kind === 'path') {
        return `<button type="button" class="evidence-badge is-path" data-evidence-path="${escapeHtml(text)}" title="点击在右侧栏打开文件：${escapeHtml(text)}">${escapeHtml(text)}</button>`;
      }
      return `<span class="evidence-badge is-value" title="关键数值 / 版本证据">${escapeHtml(text)}</span>`;
    })
    .join('');
  return items ? `<div class="evidence-badges-row">${items}</div>` : '';
}

function renderGranularityMeter(uid, level, opts) {
  const levels = opts.levels;
  const cells = levels
    .map(({ level: lv, label }) => {
      const on = lv <= level ? 'is-on' : '';
      if (!opts.interactive) return `<i class="gran-cell ${on}" aria-hidden="true"></i>`;
      const blocked =
        lv === level || (lv > level && !opts.canExpand) || (lv < level && !opts.canShrink);
      return `<button type="button" class="gran-cell ${on}" data-set-level="${lv}" data-uid="${escapeHtml(uid)}" ${blocked ? 'disabled' : ''} title="切换为「${escapeHtml(label)}」" aria-label="切换为${escapeHtml(label)}"></button>`;
    })
    .join('');
  return `<span class="gran-meter" role="group" aria-label="清晰度刻度">${cells}</span>`;
}

function renderRecallMemoryCard(item, effectiveMode, ctx) {
  const uid = item.turn_uid || '';
  const tier = item.tier === 'hot' ? 'hot' : 'warm';
  const hasDynamicMeta = typeof item.view_level === 'number';
  const curLevel = hasDynamicMeta ? Number(item.view_level) : tier === 'hot' ? 3 : 2;
  const interactive = effectiveMode === 'dynamic' && hasDynamicMeta && Boolean(uid);
  const canExpand = interactive && Boolean(item.can_expand);
  const canShrink = interactive && Boolean(item.can_shrink);
  const isManual = Boolean(interactive && Object.prototype.hasOwnProperty.call(state.recallPrefs.viewOverrides || {}, uid));
  const levelLabel =
    item.view_label || ctx.levels.find((l) => l.level === curLevel)?.label || (tier === 'hot' ? '热记忆' : '温记忆');
  const snippetCls =
    curLevel >= 3 ? 'recall-snippet is-expanded' : curLevel <= 1 ? 'recall-snippet is-compact' : 'recall-snippet';
  const snippetText =
    curLevel <= 0 ? '' : item.summary_preview || item.context_preview || item.answer_excerpt || '';
  const metaParts = [
    item.used_chars ? `${fmtNum(item.used_chars)} 字` : '',
    fmtTime(item.created_at),
    item.source || '',
  ].filter(Boolean);

  const whyLines = [];
  if (item.reason) {
    whyLines.push(`<div><span class="reason-label">入选依据</span>${escapeHtml(item.reason)}</div>`);
  }
  if (ctx.timeEnabled && typeof item.time_weight === 'number') {
    whyLines.push(
      `<div><span class="reason-label">时间权重</span>${item.time_weight.toFixed(2)}（${escapeHtml(ctx.timeLabel)}）</div>`
    );
  }
  if (!interactive && item.demote_rule) {
    whyLines.push(`<div><span class="reason-label">何时精简</span>${escapeHtml(item.demote_rule)}</div>`);
  }
  if (!interactive && item.archive_rule) {
    whyLines.push(`<div><span class="reason-label">归档条件</span>${escapeHtml(item.archive_rule)}</div>`);
  }

  const zoomHtml = interactive
    ? `<button type="button" class="recall-zoom-btn" data-set-level="${curLevel - 1}" data-uid="${escapeHtml(uid)}" ${canShrink ? '' : 'disabled'} title="精简一档，省预算" aria-label="精简一档">−</button>
       <button type="button" class="recall-zoom-btn" data-set-level="${curLevel + 1}" data-uid="${escapeHtml(uid)}" ${canExpand ? '' : 'disabled'} title="放大一档，看更多细节" aria-label="放大一档">+</button>`
    : '';

  return `
    <div class="recall-card ${prioClass(itemPriority(item))}" data-uid="${escapeHtml(uid)}">
      <div class="recall-card-top">
        <div class="recall-card-level">
          ${renderGranularityMeter(uid, curLevel, { interactive, canExpand, canShrink, levels: ctx.levels })}
          <span class="recall-level-text">${escapeHtml(levelLabel)}</span>
          ${isManual ? `<button type="button" class="override-chip" data-clear-override="${escapeHtml(uid)}" title="取消手动调整，恢复自动分配">手动 ×</button>` : ''}
        </div>
        <span class="recall-card-meta">${escapeHtml(metaParts.join(' · '))}</span>
      </div>
      <div class="recall-card-title">${escapeHtml(item.prompt_preview || '(无标题)')}</div>
      ${snippetText ? `<div class="${snippetCls}">${escapeHtml(snippetText)}</div>` : ''}
      ${renderEvidenceBadges(item.evidence_badges)}
      <div class="recall-card-foot">
        <div class="recall-zoom-actions">${zoomHtml}</div>
        <div class="recall-card-links">
          ${whyLines.length ? '<button type="button" class="recall-why-btn" aria-expanded="false">依据</button>' : ''}
          <span class="recall-open-link">原文 →</span>
        </div>
      </div>
      ${whyLines.length ? `<div class="reason-box hidden">${whyLines.join('')}</div>` : ''}
    </div>`;
}

function renderRecallAnchors(recall) {
  // Exceptions first: conflict decisions and stale / conflicting deliverables.
  const alertsEl = $('recall-priority-alerts');
  const allDecs = state.projectData?.decisions || [];
  const delivs = state.projectData?.deliverables || [];
  const conflictDecs = allDecs.filter((d) => d.status === 'conflict');
  const abnormalDelivs = delivs.filter((f) => f.status === 'conflict' || f.status === 'stale');
  if (alertsEl) {
    if (conflictDecs.length || abnormalDelivs.length) {
      alertsEl.classList.remove('hidden');
      alertsEl.classList.toggle('stale-only', !conflictDecs.length && abnormalDelivs.every(f => f.status === 'stale'));
      const itemsHtml = [
        ...conflictDecs.map(
          (d, idx) => `
          <button type="button" class="priority-alert-item prio-red" data-alert-dec="${idx}">
            <span class="priority-alert-badge">冲突待裁定</span>
            <span class="priority-alert-text">${escapeHtml(d.topic)}（${escapeHtml(d.event_id)}）</span>
            <span class="priority-alert-action">看证据 →</span>
          </button>`
        ),
        ...abnormalDelivs.map(
          (f, idx) => `
          <button type="button" class="priority-alert-item ${f.status === 'conflict' ? 'prio-red' : 'prio-orange'}" data-alert-file="${idx}">
            <span class="priority-alert-badge">${f.status === 'conflict' ? '稿件冲突' : '前提变更'}</span>
            <span class="priority-alert-text">${escapeHtml(f.path)}</span>
            <span class="priority-alert-action">复核稿件 →</span>
          </button>`
        ),
      ].join('');
      alertsEl.innerHTML = `<div class="priority-alerts-head">优先处理 · ${conflictDecs.length + abnormalDelivs.length} 项异常</div>${itemsHtml}`;
      alertsEl.querySelectorAll('[data-alert-dec]').forEach((btn) => {
        btn.addEventListener('click', () => openDecisionDrawer(conflictDecs[Number(btn.dataset.alertDec)]));
      });
      alertsEl.querySelectorAll('[data-alert-file]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const f = abnormalDelivs[Number(btn.dataset.alertFile)];
          if (!f) return;
          openProjectFileInSidebar('projRight', state.activeProjectId, f.path, {
            title: f.path,
            sourceLabel: f.source_label,
            statusLabel: f.status_label,
            status: f.status,
            linkedDecision: f.linked_decision,
            linkedTurnUid: f.linked_turn_uid,
            updatedAt: f.updated_at,
          });
        });
      });
    } else {
      alertsEl.classList.add('hidden');
      alertsEl.innerHTML = '';
    }
  }

  // Anchors that never decay or truncate: global rules + formal decisions as one compact row.
  const row = $('recall-anchor-row');
  if (!row) return;
  const globalRules = recall.pinned_global_rules || state.projectData?.global_rules || [];
  const pinned = recall.pinned_decisions || [];
  const chips = [];
  if (globalRules.length) {
    chips.push(
      `<button type="button" class="anchor-chip prio-green" data-anchor="rules" title="${escapeHtml(globalRules.map((r) => r.title).join('；'))}"><i class="prio-dot" aria-hidden="true"></i>全局规定 ${globalRules.length} 条</button>`
    );
  }
  if (pinned.length) {
    const prio = pinned.some((d) => d.status === 'conflict')
      ? 'red'
      : pinned.some((d) => d.status === 'pending')
        ? 'orange'
        : 'green';
    chips.push(
      `<button type="button" class="anchor-chip ${prioClass(prio)}" data-anchor="decisions" title="${escapeHtml(pinned.map((d) => `${d.topic}（${d.status_label}）`).join('；'))}"><i class="prio-dot" aria-hidden="true"></i>正式决定 ${pinned.length} 条 · 永不截断</button>`
    );
  }
  row.classList.toggle('hidden', !chips.length);
  row.innerHTML = chips.join('');
  const rulesChip = row.querySelector('[data-anchor="rules"]');
  if (rulesChip) rulesChip.addEventListener('click', () => openAllGlobalRulesReader(globalRules));
  const decChip = row.querySelector('[data-anchor="decisions"]');
  if (decChip) {
    decChip.addEventListener('click', () => {
      const first = pinned.find((d) => d.status === 'conflict') || pinned.find((d) => d.status === 'pending') || pinned[0];
      openDecisionDrawer(first);
    });
  }
}

function renderColdDrawer(recall, effectiveMode) {
  const el = $('recall-cold-drawer');
  if (!el) return;
  const cold = recall.cold_archive || {};
  const seen = cold.skipped_seen_samples || [];
  const cands = cold.candidate_samples || cold.samples || [];
  const total = Number(cold.total_cold_count || 0);
  const seenCount = Number(recall.skipped_seen_count || 0);
  const open = Boolean(state.coldDrawerOpen);
  const pullLevel = Number.isInteger(recall.pull_level) ? recall.pull_level : 1;
  const summaryParts = [`未注入 ${fmtNum(total)} 轮`];
  if (seenCount) summaryParts.push(`已读跳过 ${seenCount}`);
  if (cands.length) summaryParts.push(`候补 ${cands.length}`);

  const rowHtml = (c, kind) => `
    <div class="cold-row ${prioClass(c.priority || (kind === 'seen' ? 'green' : 'blue'))}" data-uid="${escapeHtml(c.turn_uid || '')}">
      <i class="prio-dot" aria-hidden="true"></i>
      <div class="cold-row-main">
        <div class="cold-row-title">${escapeHtml(c.prompt_preview || '(无标题)')}</div>
        <div class="cold-row-meta">${escapeHtml([c.reason, fmtTime(c.created_at), c.source].filter(Boolean).join(' · '))}</div>
      </div>
      ${
        effectiveMode === 'dynamic' && c.can_pull && c.turn_uid
          ? `<button type="button" class="chip-btn cold-pull-btn" data-pull-uid="${escapeHtml(c.turn_uid || '')}" data-pull-level="${pullLevel}">${kind === 'seen' ? '重新载入' : '拉入本轮'}</button>`
          : ''
      }
    </div>`;

  el.innerHTML = `
    <button type="button" class="recall-cold-summary" aria-expanded="${open ? 'true' : 'false'}">
      <span class="tier-heading-title"><i class="prio-dot prio-blue" aria-hidden="true"></i>${escapeHtml(summaryParts.join(' · '))}</span>
      <span class="fold-caret ${open ? '' : 'is-closed'}">⌄</span>
    </button>
    <div class="recall-cold-body ${open ? '' : 'hidden'}">
      ${seen.length ? `<div class="cold-sub-head">已读跳过 · 本会话读过，省掉重复注入</div>${seen.map((c) => rowHtml(c, 'seen')).join('')}` : ''}
      ${cands.length ? `<div class="cold-sub-head">高分候补 · 差一点入选</div>${cands.map((c) => rowHtml(c, 'cold')).join('')}` : ''}
      ${!seen.length && !cands.length ? '<div class="empty-state">没有接近入选门槛的候补记忆</div>' : ''}
      ${effectiveMode !== 'dynamic' && cands.length ? '<div class="cold-hint">切换到「智能缩放」后可一键拉入本轮</div>' : ''}
    </div>`;
}

export function renderRecallPanel(recall, opts = {}) {
  if (!recall) return;
  if (opts.initialLoad) {
    if (recall.query) state.lastRecallQuery = recall.query;
    if (!buildRecallParams().memory_readback && (recall.memory_mode === 'dynamic' || recall.memory_mode === 'classic')) {
      state.recallPrefs.memoryMode = recall.memory_mode;
    }
    if (!buildRecallParams().memory_readback && ['compact', 'standard', 'detailed'].includes(recall.budget_preset)) {
      state.recallPrefs.budgetPreset = recall.budget_preset;
    }
    if (typeof recall.task_intent === 'string') {
      state.recallPrefs.taskIntent =
        recall.detected_task_intent && recall.task_intent !== recall.detected_task_intent ? recall.task_intent : '';
    }
  }
  if (state.projectData) {
    state.projectData.recall = recall;
    updateProjectCollapseHints(state.projectData);
  }
  renderRecallControlBar(recall);
  updateSavingsHint(null, recall);

  const terms = (recall.extracted_terms?.specific_keys || []).slice(0, 6).join('、') || '无核心实义词';
  $('recall-meta-line').textContent = `本轮关键词：${terms}`;

  renderRecallAnchors(recall);

  const effectiveMode = recall.memory_mode || state.recallPrefs.memoryMode || 'dynamic';
  const tp = recall.time_profile || {};
  const ctx = {
    levels: Array.isArray(recall.view_levels) && recall.view_levels.length ? recall.view_levels : FALLBACK_VIEW_LEVELS,
    timeEnabled: Boolean(tp.enabled),
    timeLabel: tp.label || '',
  };
  const coldRules = recall.cold_archive?.rules || [];
  const emptyText =
    recall.use_memory === false || !recall.query
      ? coldRules[0] || '本轮跳过记忆召回'
      : '本轮没有命中可注入的记忆';
  const cardsHtml = (items) =>
    items.length
      ? items.map((it) => renderRecallMemoryCard(it, effectiveMode, ctx)).join('')
      : `<div class="empty-state">${escapeHtml(emptyText)}</div>`;
  const heading = (prio, title, count) => `
    <div class="tier-heading">
      <span class="tier-heading-title"><i class="prio-dot ${prioClass(prio)}" aria-hidden="true"></i>${escapeHtml(title)}</span>
      <span>${count} 条</span>
    </div>`;

  const groupEl = $('recall-injected-group');
  if (groupEl) {
    if (effectiveMode === 'dynamic') {
      const injected = recallInjectedItems(recall);
      groupEl.innerHTML = `${heading('blue', '本轮已注入', injected.length)}${cardsHtml(injected)}`;
    } else {
      const hot = recall.hot || [];
      const warm = recall.warm || [];
      groupEl.innerHTML = `
        ${heading('red', '热记忆 · 核心上下文', hot.length)}${cardsHtml(hot)}
        ${warm.length ? `${heading('orange', '温记忆 · 精简摘要', warm.length)}${cardsHtml(warm)}` : ''}`;
    }
  }
  renderColdDrawer(recall, effectiveMode);

  const recallScroll = $('recall-scroll');
  if (!recallScroll) return;

  recallScroll.querySelectorAll('.evidence-badge.is-path[data-evidence-path]').forEach((badgeBtn) => {
    badgeBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const relPath = (badgeBtn.dataset.evidencePath || '').trim();
      if (!relPath) return;
      openProjectFileInSidebar('projRight', state.activeProjectId, relPath, {
        title: relPath,
        sourceLabel: '记忆证据引用',
      });
    });
  });

  // Granularity cells and -/+ share one handler: write a per-turn view override.
  recallScroll.querySelectorAll('[data-set-level][data-uid]').forEach((btn) => {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      if (btn.disabled) return;
      setViewOverride(btn.dataset.uid || '', Number(btn.dataset.setLevel));
    });
  });

  recallScroll.querySelectorAll('[data-clear-override]').forEach((btn) => {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      clearViewOverride(btn.dataset.clearOverride || '');
    });
  });

  recallScroll.querySelectorAll('[data-pull-uid]').forEach((btn) => {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      setViewOverride(btn.dataset.pullUid || '', Number(btn.dataset.pullLevel), true);
    });
  });

  recallScroll.querySelectorAll('.recall-why-btn').forEach((btn) => {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const box = btn.closest('.recall-card')?.querySelector('.reason-box');
      if (!box) return;
      const nowOpen = box.classList.contains('hidden');
      box.classList.toggle('hidden', !nowOpen);
      btn.setAttribute('aria-expanded', nowOpen ? 'true' : 'false');
    });
  });

  const coldSummary = recallScroll.querySelector('.recall-cold-summary');
  if (coldSummary) {
    coldSummary.addEventListener('click', () => {
      state.coldDrawerOpen = !state.coldDrawerOpen;
      const body = recallScroll.querySelector('.recall-cold-body');
      if (body) body.classList.toggle('hidden', !state.coldDrawerOpen);
      coldSummary.setAttribute('aria-expanded', state.coldDrawerOpen ? 'true' : 'false');
      coldSummary.querySelector('.fold-caret')?.classList.toggle('is-closed', !state.coldDrawerOpen);
    });
  }

  recallScroll.querySelectorAll('.recall-card[data-uid], .cold-row[data-uid]').forEach((card) => {
    card.addEventListener('click', (ev) => {
      if (ev.target.closest('button')) return;
      if (card.dataset.uid) openTurnDrawer(state.activeProjectId, card.dataset.uid);
    });
  });
}

export function wireRecallEvents() {
  // Recall rules explanation drawer (reflects active dynamic or classic rules from backend)
  $('btn-recall-rules').addEventListener('click', () => {
    const recall = state.projectData?.recall;
    const mode = recall?.memory_mode || state.recallPrefs.memoryMode || 'dynamic';
    const rules = recall?.cold_archive?.rules || [];
    const r = state.homeData?.system?.memory_rules;
    const legend = recall?.priority_legend || {
      red: '最高优先',
      orange: '重要',
      blue: '参考',
      green: '正常 · 已读',
    };
    const legendHtml = ['red', 'orange', 'blue', 'green']
      .map(
        (k) =>
          `<span class="rules-legend-item ${prioClass(k)}"><i class="prio-dot" aria-hidden="true"></i>${escapeHtml(legend[k] || k)}</span>`
      )
      .join('');
    const modeTitle = mode === 'dynamic' ? '当前模式：智能缩放（粒计算动态调度）' : '当前模式：经典分层（热 / 温 / 冷）';
    const listHtml = rules.length
      ? `<ul class="rules-plain-list">${rules.map((line) => `<li>${escapeHtml(line)}</li>`).join('')}</ul>`
      : r
        ? `<ul class="rules-plain-list">
            <li>热记忆阈值 ≥ ${r.hot_min}，最多保留前 ${r.hot_periods} 个活跃时期（首条 ≤ ${r.primary_answer_cap} 字，次条 ≤ ${r.hot_answer_cap} 字）</li>
            <li>温记忆阈值 ${r.warm_min} ~ ${r.hot_min}，压缩为 ≤ ${r.warm_summary_cap} 字精简摘要</li>
            <li>低于 ${r.warm_min} 或超出 ${r.context_limit} 字预算自动归冷层，原件永久保留在本地索引中</li>
          </ul>`
        : '<div class="empty-state">记忆规则暂未加载。</div>';
    openGenericDrawer(
      '记忆调度与分级规则',
      `<div class="detail-block">
        <strong>${escapeHtml(modeTitle)}</strong>
        ${listHtml}
        <div class="rules-legend-block">
          <strong>优先级色标说明</strong>
          <div class="rules-legend-row">${legendHtml}</div>
        </div>
      </div>`
    );
  });
}
