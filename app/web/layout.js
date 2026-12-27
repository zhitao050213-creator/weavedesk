import { $, escapeHtml, fmtNum } from './api.js';
import { COLLAPSE_STORAGE_KEY, state } from './state.js';

/* ==================== THEME & COLLAPSE LAYOUT ==================== */
export function applyTheme(theme) {
  const t = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem('weavedesk_theme', t);
  $('btn-theme-light').classList.toggle('active', t === 'light');
  $('btn-theme-dark').classList.toggle('active', t === 'dark');
}

export function setCollapsed(key, value) {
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

const SPLIT_BREAKPOINT = 1120;

export function isSplitMode() {
  return window.innerWidth <= SPLIT_BREAKPOINT;
}

export function setSplitDrawer(viewKey, side) {
  if (!(viewKey in state.splitDrawer)) return;
  state.splitDrawer[viewKey] = side || '';
  applyCollapseLayout();
}

export function closeSplitDrawers() {
  state.splitDrawer.home = '';
  state.splitDrawer.project = '';
  applyCollapseLayout();
}

export function openModal(modalId, focusEl = null) {
  const modal = $(modalId);
  if (!modal) return;
  const triggerEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  state.openModalStack = state.openModalStack.filter((m) => m.id !== modalId);
  state.openModalStack.push({ id: modalId, triggerEl });
  modal.classList.remove('hidden');
  setTimeout(() => {
    const target = focusEl || modal.querySelector('input:not([type="hidden"]), textarea, select, button.modal-close, button');
    if (target && typeof target.focus === 'function') target.focus();
  }, 20);
}

export function closeModal(modalId, restoreFocus = true) {
  const modal = $(modalId);
  if (modal) modal.classList.add('hidden');
  if (modalId === 'modal-quick-input' && quickInputResolver) {
    const fn = quickInputResolver;
    quickInputResolver = null;
    fn(null);
  }
  const idx = state.openModalStack.findIndex((m) => m.id === modalId);
  const entry = idx >= 0 ? state.openModalStack.splice(idx, 1)[0] : null;
  if (restoreFocus && entry?.triggerEl && document.contains(entry.triggerEl)) {
    entry.triggerEl.focus();
  }
}

export function closeTopModal() {
  if (state.openModalStack.length) {
    const top = state.openModalStack[state.openModalStack.length - 1];
    closeModal(top.id, true);
    return true;
  }
  const visible = Array.from(document.querySelectorAll('.modal-backdrop:not(.hidden)'));
  if (visible.length) {
    visible[visible.length - 1].classList.add('hidden');
    return true;
  }
  return false;
}

export function applyCollapseLayout() {
  const c = state.collapsed;
  const split = isSplitMode();
  document.body.classList.toggle('is-split-mode', split);

  // Home Left & Right sidebars (Wide: DSH collapse; Split <= 1120px: overlay drawers keeping center 100%)
  const homeLeftHidden = split ? state.splitDrawer.home !== 'left' : Boolean(c.homeLeft);
  const homeRightHidden = split ? state.splitDrawer.home !== 'right' : Boolean(c.homeRight);
  $('view-home').classList.toggle('left-collapsed', !split && Boolean(c.homeLeft));
  $('view-home').classList.toggle('right-collapsed', !split && Boolean(c.homeRight));
  $('home-col-left').classList.toggle('is-collapsed', !split && Boolean(c.homeLeft));
  $('home-col-right').classList.toggle('is-collapsed', !split && Boolean(c.homeRight));
  $('home-col-left').classList.toggle('split-open', split && state.splitDrawer.home === 'left');
  $('home-col-right').classList.toggle('split-open', split && state.splitDrawer.home === 'right');
  $('btn-expand-home-left').classList.toggle('hidden', !homeLeftHidden);
  $('btn-expand-home-right').classList.toggle('hidden', !homeRightHidden);

  // Home independent module folds (我的项目 stays permanently open!)
  togglePair('home-kpi-section', 'home-kpi-pill', Boolean(c.homeKpi));
  const kpiBtn = $('btn-toggle-home-kpi');
  if (kpiBtn) kpiBtn.textContent = c.homeKpi ? '展开总览 ⌄' : '收起总览 ⌃';
  const kpiCaret = $('caret-homeKpi');
  if (kpiCaret) kpiCaret.classList.toggle('is-closed', Boolean(c.homeKpi));
  setSectionFold('home-tpl-section', 'home-tpl-body', 'caret-homeTpl', Boolean(c.homeTpl));
  setSectionFold('idea-tpl-section', 'idea-tpl-body', 'caret-ideaTpl', Boolean(c.ideaTpl));

  setSectionFold('home-recent-section', 'home-recent-body', 'caret-homeRecent', Boolean(c.homeRecent));
  const recentHint = $('hint-homeRecent');
  if (recentHint) recentHint.classList.toggle('hidden', !c.homeRecent);
  setSectionFold('home-cal-section', 'home-cal-body', 'caret-homeCal', Boolean(c.homeCal));
  setSectionFold('home-dec-block', 'home-decisions-list', 'caret-homeDec', Boolean(c.homeDec));
  setSectionFold('home-mem-block', 'home-memories-list', 'caret-homeMem', Boolean(c.homeMem));
  $('home-dec-block').classList.toggle('expand-full', !c.homeDec && Boolean(c.homeMem));
  $('home-mem-block').classList.toggle('expand-full', !c.homeMem && Boolean(c.homeDec));

  // Project Left & Right sidebars (Wide: DSH collapse; Split <= 1120px: overlay drawers keeping center 100%)
  const projLeftHidden = split ? state.splitDrawer.project !== 'left' : Boolean(c.projLeft);
  const projRightHidden = split ? state.splitDrawer.project !== 'right' : Boolean(c.projRight);
  $('view-project').classList.toggle('left-collapsed', !split && Boolean(c.projLeft));
  $('view-project').classList.toggle('right-collapsed', !split && Boolean(c.projRight));
  $('proj-col-left').classList.toggle('is-collapsed', !split && Boolean(c.projLeft));
  $('proj-col-right').classList.toggle('is-collapsed', !split && Boolean(c.projRight));
  $('proj-col-left').classList.toggle('split-open', split && state.splitDrawer.project === 'left');
  $('proj-col-right').classList.toggle('split-open', split && state.splitDrawer.project === 'right');
  $('btn-expand-proj-left').classList.toggle('hidden', !projLeftHidden);
  $('btn-expand-proj-right').classList.toggle('hidden', !projRightHidden);

  const scrim = $('split-scrim');
  if (scrim) {
    const anyDrawerOpen = split && ((state.view === 'home' && Boolean(state.splitDrawer.home)) || (state.view === 'project' && Boolean(state.splitDrawer.project)));
    scrim.classList.toggle('hidden', !anyDrawerOpen);
  }

  // Project independent module folds (Center chat + input stays permanently open!)
  togglePair('proj-progress-banner', 'proj-progress-pill', Boolean(c.projProgress));
  const progBtn = $('btn-toggle-proj-progress');
  if (progBtn) progBtn.textContent = c.projProgress ? '展开 ⌄' : '收起 ⌃';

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

export function updateHomeCollapseHints(data) {
  const ov = data.overview || {};
  const recents = data.recent_conversations || [];
  const rules = data.global_rules || [];
  const activeRulesCnt = rules.filter((r) => r.enabled !== false).length;
  const mems = data.memories || [];
  const hotCnt = mems.filter((m) => m.memory_tier === 'hot').length;
  const calTok = data.calendar?.total_tokens || 0;
  const readyAgents = state.agentCatalog.filter((agent) => agent.can_execute ?? agent.ready).length;
  const totalAgents = (data.system?.agents || []).length;
  const hasConflict = (ov.attention_projects || 0) > 0;

  $('pill-home-left-txt').textContent = `对话(${recents.length}) · ${fmtNum(calTok)} tok`;
  $('pill-home-right-txt').textContent = `全局规定(${activeRulesCnt}) · 热记忆(${hotCnt})`;
  $('btn-expand-home-right').classList.toggle('pill-alert', hasConflict);

  $('hint-homeRecent').textContent = `${recents.length} 项`;
  $('home-kpi-pill').textContent = `▸ 工作台总览（已收起）· ${ov.active_projects ?? 0} 主 ${ov.total_subprojects ?? 0} 子 · ${fmtNum(ov.total_turns ?? 0)} 轮 · ${activeRulesCnt} 规定 · ${fmtNum(calTok)} tok · 点击展开`;
}

export function updateProjectCollapseHints(data) {
  const p = data.project || {};
  const resCnt = (p.resources || []).length;
  const subCnt = (data.hierarchy?.subprojects || []).length;
  const tok = data.token_counter?.turn_tokens ?? 0;
  const injectedCnt = (data.recall?.injected || []).length || ((data.recall?.hot || []).length + (data.recall?.warm || []).length);
  const delivs = data.deliverables || [];
  const staleDelivs = delivs.filter((d) => d.status === 'stale' || d.status === 'conflict').length;
  const hasAlerts = (p.stale_alerts || []).length > 0;

  $('pill-proj-left-txt').textContent = `子项(${subCnt}) · 资料(${resCnt}) · ${fmtNum(tok)} tok`;
  $('pill-proj-right-txt').textContent = `已注入(${injectedCnt}) · ${delivs.length}文件`;
  $('btn-expand-proj-right').classList.toggle('pill-alert', staleDelivs > 0);

  $('proj-res-count').textContent = String(resCnt);
  $('proj-subs-count').textContent = String(subCnt + 1);
  $('proj-tok-mini').textContent = `${fmtNum(tok)} tok`;

  const todoPreview = p.next_todo ? `下一步：${p.next_todo.slice(0, 28)}${p.next_todo.length > 28 ? '…' : ''}` : '待填写下一步';
  const blockerPreview = p.blocker ? `卡点：${p.blocker.slice(0, 24)}${p.blocker.length > 24 ? '…' : ''}` : '暂无卡点';
  $('proj-progress-pill').textContent = `${hasAlerts ? '待处理异常 · ' : ''}${todoPreview}  |  ${blockerPreview}  · 展开 ▾`;
  $('proj-progress-pill').classList.toggle('pill-alert', hasAlerts);
}

/* ==================== NATIVE QUICK INPUT & RESOURCE PICKER MODALS ==================== */
let quickInputResolver = null;

export function openQuickInputModal(opts = {}) {
  return new Promise((resolve) => {
    if (quickInputResolver) {
      quickInputResolver(null);
      quickInputResolver = null;
    }
    const modal = $('modal-quick-input');
    const field = $('quick-input-field');
    const dl = $('quick-input-datalist');
    const err = $('quick-input-error');
    $('quick-input-title').textContent = opts.title || '输入内容';
    $('quick-input-label').textContent = opts.label || '请输入';
    $('quick-input-hint').textContent = opts.hint || '';
    $('btn-quick-input-submit').textContent = opts.submitLabel || '确认';
    field.value = opts.defaultValue || '';
    field.placeholder = opts.placeholder || '';
    field.dataset.minLength = String(opts.minLength || 1);
    err.textContent = '';
    dl.innerHTML = (opts.suggestions || [])
      .map((s) => `<option value="${escapeHtml(s)}"></option>`)
      .join('');
    quickInputResolver = resolve;
    openModal('modal-quick-input', field);
    if (field.value) {
      field.setSelectionRange(0, field.value.length);
    }
  });
}

export function wireLayoutEvents(bindReaders) {
  // Theme buttons
  $('btn-theme-light').addEventListener('click', () => applyTheme('light'));
  $('btn-theme-dark').addEventListener('click', () => applyTheme('dark'));

  // Collapsible sidebars (wide desktop) & overlay drawers (split-screen <= 1120px)
  const SIDEBAR_KEYS = {
    homeLeft: ['home', 'left'],
    homeRight: ['home', 'right'],
    projLeft: ['project', 'left'],
    projRight: ['project', 'right'],
  };
  document.querySelectorAll('[data-collapse]').forEach((btn) => {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const key = btn.dataset.collapse;
      if (isSplitMode() && key in SIDEBAR_KEYS) {
        const [viewKey] = SIDEBAR_KEYS[key];
        setSplitDrawer(viewKey, '');
        return;
      }
      setCollapsed(key, !state.collapsed[key]);
    });
  });
  document.querySelectorAll('[data-expand]').forEach((el) => {
    el.addEventListener('click', () => {
      const key = el.dataset.expand;
      if (isSplitMode() && key in SIDEBAR_KEYS) {
        const [viewKey, side] = SIDEBAR_KEYS[key];
        setSplitDrawer(viewKey, state.splitDrawer[viewKey] === side ? '' : side);
        return;
      }
      setCollapsed(key, false);
    });
  });
  const scrim = $('split-scrim');
  if (scrim) {
    scrim.addEventListener('click', () => closeSplitDrawers());
  }
  window.addEventListener('resize', () => {
    if (!isSplitMode() && (state.splitDrawer.home || state.splitDrawer.project)) {
      state.splitDrawer.home = '';
      state.splitDrawer.project = '';
    }
    applyCollapseLayout();
  });

  bindReaders();

  // Modal & Drawer closers (with focus restoration)
  document.querySelectorAll('[data-close]').forEach((btn) => {
    btn.addEventListener('click', () => closeModal(btn.dataset.close, true));
  });
  document.querySelectorAll('.modal-backdrop').forEach((bg) => {
    bg.addEventListener('click', (ev) => {
      if (ev.target === bg) closeModal(bg.id, true);
    });
  });
}

export function wireQuickInputEvents() {
  // Reusable quick input modal form & cancel handling
  const quickForm = $('form-quick-input');
  if (quickForm) {
    quickForm.addEventListener('submit', (ev) => {
      ev.preventDefault();
      const field = $('quick-input-field');
      const err = $('quick-input-error');
      const minLen = Number(field.dataset.minLength || '1');
      const val = (field.value || '').trim();
      if (val.length < minLen) {
        err.textContent = `请至少输入 ${minLen} 个字符。`;
        return;
      }
      const resFn = quickInputResolver;
      quickInputResolver = null;
      closeModal('modal-quick-input', true);
      if (resFn) resFn(val);
    });
  }
  const quickModal = $('modal-quick-input');
  if (quickModal) {
    quickModal.querySelectorAll('[data-close="modal-quick-input"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (quickInputResolver) {
          const fn = quickInputResolver;
          quickInputResolver = null;
          fn(null);
        }
      });
    });
    quickModal.addEventListener('click', (ev) => {
      if (ev.target === quickModal && quickInputResolver) {
        const fn = quickInputResolver;
        quickInputResolver = null;
        fn(null);
      }
    });
  }
}
