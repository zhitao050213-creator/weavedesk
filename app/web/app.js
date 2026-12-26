/* WeaveDesk local workspace */

const EFFORT_LABELS = { off: '关', low: '低', medium: '中', high: '高', xhigh: '超高', max: '最大' };
const CUSTOM_MODEL_SENTINEL = '__ADD_CUSTOM_MODEL__';
const COLLAPSE_STORAGE_KEY = 'weavedesk_collapse_v1';
const FALLBACK_BUDGET_PRESETS = [
  { id: 'compact', label: '省流' },
  { id: 'standard', label: '标准' },
  { id: 'detailed', label: '详尽' },
];
const FALLBACK_TASK_INTENTS = [
  { id: '概览', label: '快速概览' },
  { id: '调试', label: '开发排查' },
  { id: '核验', label: '事实核验' },
  { id: '续聊', label: '连续追问' },
];

const DEFAULT_COLLAPSE = {
  homeLeft: false,
  homeRight: false,
  homeKpi: false,
  homeTpl: true,
  ideaTpl: true,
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

const STARTER_TEMPLATES = [
  {
    tpl: '软件开发',
    title: '软件研发',
    tag: '研发',
    desc: '代码仓 + 分支门禁 + 架构决策防返工',
    blocker: '核心功能范围与目录分支待确认',
    todo: '确定 V0.1 最小闭环并拉出独立开发分支',
    prompt: '我想开发一个软件/工具，先帮我明确核心场景、MVP 最小闭环和第一阶段开发步骤：',
  },
  {
    tpl: '毕业论文',
    title: '毕业论文 / 科研',
    tag: '学术',
    desc: '文献资料 + 方案演进 + 旧稿过期提醒',
    blocker: '实验方案与参考文献初稿待锁定',
    todo: '整理文献大纲并绑定方法章节决策依赖',
    prompt: '我想推进一篇毕业论文/科研项目，先帮我梳理研究问题、文献综述框架和实验计划：',
  },
  {
    tpl: '深度调研',
    title: '深度调研 / 竞品',
    tag: '研究',
    desc: '多源资料对照 + 结论溯源与证据沉淀',
    blocker: '待整理核心资料与待验证假设',
    todo: '导入竞品/参考文档并汇总首轮结论',
    prompt: '我想做一份深度调研/竞品对比报告，先帮我确定对比维度、核心样本和结论沉淀方式：',
  },
  {
    tpl: '数据分析',
    title: '数据分析 / 实验',
    tag: '数据',
    desc: '参数版本追踪 + 指标口径与结果复盘',
    blocker: '原始数据清洗口径与核心指标待统一',
    todo: '确认统计口径并记录首轮实验参数对照',
    prompt: '我想做一个数据分析/实验复盘项目，先帮我统一数据清洗口径和核心评价指标：',
  },
  {
    tpl: '产品设计',
    title: '产品方案 / PRD',
    tag: '产品',
    desc: '需求边界管理 + 拍板账本与变更联动',
    blocker: '用户核心痛点与 MVP 边界待拍板',
    todo: '画出核心页面草图并登记关键产品决策',
    prompt: '我想设计一个产品方案/PRD，先帮我梳理目标用户、核心痛点和首版功能边界：',
  },
  {
    tpl: '长文创作',
    title: '书籍 / 长文创作',
    tag: '创作',
    desc: '大纲与设定置顶 + 跨章节一致性校对',
    blocker: '章节大纲与核心人设/口径尚未定稿',
    todo: '锁定全篇大纲，防止后续章节前后矛盾',
    prompt: '我想创作一篇长文/一本书，先帮我锁定核心论点、章节大纲和全篇统一设定：',
  },
  {
    tpl: '学习备考',
    title: '个人学习 / 备考',
    tag: '学习',
    desc: '盲区定位 + 阶段复盘与热温冷复习',
    blocker: '知识盲区清单与复习节奏尚未拆解',
    todo: '梳理薄弱专题并建立高频错题记忆库',
    prompt: '我想建立一个个人学习/备考项目，先帮我盘点薄弱专题并排一个阶段复习节奏：',
  },
  {
    tpl: '会议跟进',
    title: '会议纪要 / 跟进',
    tag: '协作',
    desc: '决议自动归档 + 待办阻塞项持续跟踪',
    blocker: '多方共识与待办负责人待确认',
    todo: '汇总决议清单并追踪历史承诺落地情况',
    prompt: '我想长期跟进一系列会议与协作事项，帮我整理决议清单、负责人和阻塞追踪：',
  },
  {
    tpl: '通用研究',
    title: '自由空白项目',
    tag: '通用',
    desc: '零预设约束，按需挂载目录与多 Agent',
    blocker: '待明确项目目标与起步资料',
    todo: '挂载参考文件并开启第一轮对话',
    prompt: '我有一个自由探索的新想法，先帮我理清目标和第一步可以做什么：',
  },
];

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
  splitDrawer: { home: '', project: '' }, // '' | 'left' | 'right' when viewport <= 1120px
  openModalStack: [], // [{ id, triggerEl }]
  ideaCreatedProjectId: '',
  ideaFlow: null,
  projectData: null,
  agentCatalog: [],
  composerBusy: false,
  loadingSession: false,
  activeProjectId: '',
  activeSessionId: '',
  focusTurnUid: '',
  debugMessages: [],
  recallPrefs: {
    memoryMode: 'dynamic',
    memoryReadback: false,
    budgetPreset: 'standard',
    taskIntent: '',
    viewOverrides: {},
  },
  intentPickerOpen: false,
  coldDrawerOpen: false,
  lastRecallQuery: '',
  recallRequestSeq: 0,
};

const $ = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function renderInlineMd(raw) {
  const codeSlots = [];
  let s = escapeHtml(raw);
  // Protect inline code spans first
  s = s.replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = codeSlots.length;
    codeSlots.push(`<code class="md-inline-code">${code}</code>`);
    return `\u0000CODE${idx}\u0000`;
  });
  // Markdown links: distinguish local file:/// links from web links
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
    if (/^file:\/\//i.test(url)) {
      const cleanRel = label.replace(/^\.?\//, '');
      return `<span class="md-file-ref" data-md-file="${cleanRel}" title="本地文件：${cleanRel}">${label}</span>`;
    }
    if (/^https?:\/\//i.test(url)) {
      return `<a class="md-link" href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    }
    return `<span class="md-file-ref" data-md-file="${url}" title="${url}">${label}</span>`;
  });
  // Bold & italic
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
  // Restore inline code spans
  s = s.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeSlots[Number(i)] || '');
  return s;
}

function renderMarkdown(text) {
  const src = String(text || '').replace(/\r\n/g, '\n');
  if (!src.trim()) return '';
  const lines = src.split('\n');
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block (preserves ASCII art / diagrams with horizontal scroll, zero wrapping)
    const fenceMatch = line.match(/^(`{3,})([^\n]*)$/);
    if (fenceMatch) {
      const fenceLen = fenceMatch[1].length;
      const lang = (fenceMatch[2] || '').trim().split(/\s+/)[0] || '';
      const closeRe = new RegExp(`^\`{${fenceLen},}\\s*$`);
      const buf = [];
      i += 1;
      while (i < lines.length && !closeRe.test(lines[i])) {
        buf.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      const langTag = lang ? `<div class="md-pre-lang">${escapeHtml(lang)}</div>` : '';
      out.push(`<div class="md-pre-wrap">${langTag}<pre class="md-pre"><code>${escapeHtml(buf.join('\n'))}</code></pre></div>`);
      continue;
    }

    // Blank line
    if (!line.trim()) {
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
      out.push('<hr class="md-hr" />');
      i += 1;
      continue;
    }

    // Headings (# .. ####)
    const hMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      const lvl = Math.min(4, hMatch[1].length);
      out.push(`<h${lvl} class="md-h md-h${lvl}">${renderInlineMd(hMatch[2].trim())}</h${lvl}>`);
      i += 1;
      continue;
    }

    // Blockquote
    if (/^>\s?/.test(line)) {
      const qLines = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) {
        qLines.push(lines[i].replace(/^>\s?/, ''));
        i += 1;
      }
      out.push(`<blockquote class="md-quote">${qLines.map(renderInlineMd).join('<br />')}</blockquote>`);
      continue;
    }

    // Markdown table
    if (
      line.includes('|') &&
      i + 1 < lines.length &&
      /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])
    ) {
      const parseRow = (r) =>
        r
          .trim()
          .replace(/^\|/, '')
          .replace(/\|$/, '')
          .split('|')
          .map((c) => c.trim());
      const headers = parseRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(parseRow(lines[i]));
        i += 1;
      }
      const thHtml = headers.map((h) => `<th>${renderInlineMd(h)}</th>`).join('');
      const trHtml = rows
        .map((r) => `<tr>${headers.map((_, ci) => `<td>${renderInlineMd(r[ci] || '')}</td>`).join('')}</tr>`)
        .join('');
      out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${thHtml}</tr></thead><tbody>${trHtml}</tbody></table></div>`);
      continue;
    }

    // Unordered list
    if (/^\s*[-*•]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*•]\s+/, ''));
        i += 1;
      }
      out.push(`<ul class="md-list">${items.map((it) => `<li>${renderInlineMd(it)}</li>`).join('')}</ul>`);
      continue;
    }

    // Ordered list (preserve start number when interrupted by nested bullets)
    if (/^\s*\d+\.\s+/.test(line)) {
      const startNum = Number((line.match(/^\s*(\d+)\.\s+/) || [])[1] || 1);
      const items = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ''));
        i += 1;
      }
      const startAttr = startNum > 1 ? ` start="${startNum}"` : '';
      out.push(`<ol class="md-list"${startAttr}>${items.map((it) => `<li>${renderInlineMd(it)}</li>`).join('')}</ol>`);
      continue;
    }

    // Paragraph (coalesce consecutive plain lines; always consume at least one line to prevent loops)
    const pLines = [];
    while (i < lines.length) {
      const cur = lines[i];
      if (
        pLines.length > 0 &&
        (!cur.trim() ||
          /^`{3,}/.test(cur) ||
          /^(#{1,4})\s+.+$/.test(cur) ||
          /^>\s?/.test(cur) ||
          /^\s*([-*_])\1{2,}\s*$/.test(cur) ||
          /^\s*[-*•]\s+/.test(cur) ||
          /^\s*\d+\.\s+/.test(cur))
      ) {
        break;
      }
      pLines.push(cur);
      i += 1;
    }
    out.push(`<p class="md-p">${pLines.map(renderInlineMd).join('<br />')}</p>`);
  }

  return out.join('');
}

function wireMarkdownFileRefs(container, slotKey = 'projRight') {
  if (!container) return;
  container.querySelectorAll('.md-file-ref[data-md-file]').forEach((el) => {
    const rel = (el.dataset.mdFile || '').trim();
    if (!rel || rel.startsWith('http')) return;
    el.classList.add('is-clickable');
    el.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const pid = state.activeProjectId || state.homeData?.projects?.[0]?.id || 'weavedesk';
      openProjectFileInSidebar(slotKey, pid, rel, {
        title: `${rel}`,
        sourceLabel: '对话引用文件',
      });
    });
  });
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

const SPLIT_BREAKPOINT = 1120;

function isSplitMode() {
  return window.innerWidth <= SPLIT_BREAKPOINT;
}

function setSplitDrawer(viewKey, side) {
  if (!(viewKey in state.splitDrawer)) return;
  state.splitDrawer[viewKey] = side || '';
  applyCollapseLayout();
}

function closeSplitDrawers() {
  state.splitDrawer.home = '';
  state.splitDrawer.project = '';
  applyCollapseLayout();
}

function openModal(modalId, focusEl = null) {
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

function closeModal(modalId, restoreFocus = true) {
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

function closeTopModal() {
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

function applyCollapseLayout() {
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

function updateHomeCollapseHints(data) {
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

function updateProjectCollapseHints(data) {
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

function renderHarnessSettings(harnessCfg) {
  if (!harnessCfg) return;
  state.harnessConfig = harnessCfg;
  const ol = harnessCfg.ollama || {};
  const oa = harnessCfg.openai_compat || {};
  const olUrl = $('harness-ollama-url');
  const olModel = $('harness-ollama-model');
  const oaPreset = $('harness-openai-preset');
  const oaUrl = $('harness-openai-url');
  const oaModel = $('harness-openai-model');
  const oaKey = $('harness-openai-key');
  const keyStatus = $('harness-key-status');

  if (olUrl) olUrl.value = ol.base_url || 'http://127.0.0.1:11434';
  if (olModel) olModel.value = ol.default_model || 'qwen2.5:1.5b';
  if (oaPreset) {
    const presets = harnessCfg.presets || {};
    const keys = Object.keys(presets);
    if (keys.length) {
      oaPreset.innerHTML = keys
        .map((k) => `<option value="${escapeHtml(k)}">${escapeHtml(presets[k]?.label || k)}</option>`)
        .join('');
    }
    oaPreset.value = oa.preset || 'deepseek';
  }
  if (oaUrl) oaUrl.value = oa.base_url || 'https://api.deepseek.com/v1';
  if (oaModel) oaModel.value = oa.default_model || 'deepseek-chat';
  if (oaKey) oaKey.value = '';
  const cli = harnessCfg.cli || {};
  if ($('harness-cli-codex')) $('harness-cli-codex').value = cli.codex?.command || '';
  if ($('harness-cli-agy')) $('harness-cli-agy').value = cli.antigravity?.command || '';
  if ($('harness-cli-agy-policy')) $('harness-cli-agy-policy').value = cli.antigravity?.approval_policy || 'auto_read';
  if ($('harness-cli-dsh')) $('harness-cli-dsh').value = cli.dsh?.command || '';
  if ($('harness-cli-dsh-profile')) $('harness-cli-dsh-profile').value = cli.dsh?.profile || 'desktop';
  if (keyStatus) {
    if (oa.has_api_key) {
      const srcLabel = oa.api_key_source === 'config' ? '本地配置' : `环境变量 ${oa.api_key_source.replace(/^env:/, '')}`;
      keyStatus.textContent = `已配置（${srcLabel} · ${oa.api_key_preview}）`;
      keyStatus.classList.add('is-ready');
    } else {
      keyStatus.textContent = '未配置';
      keyStatus.classList.remove('is-ready');
    }
  }
}

async function openHarnessSettingsModal() {
  openModal('modal-settings');
  try {
    const res = await apiGet('/api/harness/config');
    if (res.harness) renderHarnessSettings(res.harness);
    if (res.agent_catalog) {
      state.agentCatalog = res.agent_catalog;
      if (state.homeData?.system) {
        state.homeData.system.agent_catalog = res.agent_catalog;
        state.homeData.system.harness = res.harness;
        renderSettingsInfo(state.homeData.system);
      }
    }
  } catch (err) {
    const msg = $('harness-save-msg');
    if (msg) {
      msg.textContent = `读取配置失败：${err.message}`;
      msg.className = 'harness-test-msg is-err';
    }
  }
}

function renderSettingsInfo(sys) {
  if (!sys) return;
  if (sys.harness) renderHarnessSettings(sys.harness);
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
          <span>${a.ready ? '已就绪 · ' : '未就绪 · '}${escapeHtml(a.detail)}</span>
        </div>
        <div class="agent-models-row">
          <span class="model-select-caption">可选模型：</span>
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

/* ==================== NATIVE QUICK INPUT & RESOURCE PICKER MODALS ==================== */
let quickInputResolver = null;

function openQuickInputModal(opts = {}) {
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

async function promptAddCustomModel(agentId) {
  const name = await openQuickInputModal({
    title: `＋ 为 ${agentId} 添加自定义模型`,
    label: '模型名称 *',
    placeholder: '例如 claude-opus-4 / deepseek-v3 / qwen2.5:7b',
    hint: '添加后会保存在本机配置并立即出现在该 Agent 的模型下拉列表中。',
  });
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

async function mountProjectResourcePath(relPath) {
  const clean = (relPath || '').replace(/\\/g, '/').trim();
  if (!clean || !state.activeProjectId) return;
  const existing = (state.projectData?.project?.resources || []).map((r) => ({
    path: r.path,
    label: r.label,
    checked: r.checked,
  }));
  const found = existing.find((r) => r.path === clean);
  if (found) {
    found.checked = true;
  } else {
    existing.push({ path: clean, label: clean.split('/').pop(), checked: true });
  }
  await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, { resources: existing });
  await loadProjectDetail();
}

async function loadResourcePickerList(q = '') {
  const listEl = $('res-picker-list');
  if (!listEl || !state.activeProjectId) return;
  listEl.innerHTML = '<div class="empty-state">正在扫描项目文件…</div>';
  try {
    const params = new URLSearchParams({ project_id: state.activeProjectId });
    if (q.trim()) params.set('q', q.trim());
    const data = await apiGet(`/api/files/list?${params.toString()}`);
    const files = data.files || [];
    if (!files.length) {
      listEl.innerHTML = '<div class="empty-state">未找到匹配的项目文件，可在上方直接拖入或上传本地文件。</div>';
      return;
    }
    listEl.innerHTML = files
      .map(
        (f) => `
        <button type="button" class="res-picker-row ${f.mounted ? 'is-mounted' : ''}" data-pick-path="${escapeHtml(f.path)}">
          <span>${f.mounted ? '已挂载 · ' : ''}${escapeHtml(f.path)}</span>
          <span class="res-picker-meta">${f.mounted ? '已挂载' : `${fmtNum(f.size)} B · 点击挂载`}</span>
        </button>`
      )
      .join('');
    listEl.querySelectorAll('[data-pick-path]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const p = btn.dataset.pickPath;
        const msg = $('res-modal-msg');
        try {
          await mountProjectResourcePath(p);
          if (msg) {
            msg.textContent = `已挂载并勾选：${p}`;
            msg.className = 'harness-test-msg is-ok';
          }
          await loadResourcePickerList($('res-picker-search')?.value || '');
        } catch (err) {
          if (msg) {
            msg.textContent = `挂载失败：${err.message}`;
            msg.className = 'harness-test-msg is-err';
          }
        }
      });
    });
  } catch (err) {
    listEl.innerHTML = `<div class="empty-state">扫描失败：${escapeHtml(err.message)}</div>`;
  }
}

async function handleResourceFileUpload(file) {
  const msg = $('res-modal-msg');
  if (!file || !state.activeProjectId) return;
  if (file.size > 512 * 1024) {
    if (msg) {
      msg.textContent = '单份上传资料不能超过 512 KB';
      msg.className = 'harness-test-msg is-err';
    }
    return;
  }
  if (msg) {
    msg.textContent = `正在导入 ${file.name}…`;
    msg.className = 'harness-test-msg';
  }
  try {
    const content = await file.text();
    const res = await apiSend('POST', '/api/files/import', {
      project_id: state.activeProjectId,
      filename: file.name,
      content,
    });
    if (msg) {
      msg.textContent = `已导入并挂载：${res.path}`;
      msg.className = 'harness-test-msg is-ok';
    }
    await loadProjectDetail();
    await loadResourcePickerList($('res-picker-search')?.value || '');
  } catch (err) {
    if (msg) {
      msg.textContent = `导入失败：${err.message}`;
      msg.className = 'harness-test-msg is-err';
    }
  }
}

function openAddResourceModal() {
  if ($('res-picker-search')) $('res-picker-search').value = '';
  if ($('res-manual-path')) $('res-manual-path').value = '';
  if ($('res-modal-msg')) {
    $('res-modal-msg').textContent = '';
    $('res-modal-msg').className = 'harness-test-msg';
  }
  openModal('modal-add-resource', $('res-picker-search'));
  loadResourcePickerList('');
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

function newClientSessionId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `wd-${crypto.randomUUID()}`;
  }
  const ts = Date.now().toString(36);
  const rand = Math.random().toString(36).slice(2, 10) + Math.random().toString(36).slice(2, 10);
  return `wd-${ts}-${rand}`;
}

async function openProject(projectId, sessionId = '', turnUid = '') {
  closeSidebarReader('homeRight');
  closeSidebarReader('projLeft');
  closeSidebarReader('projRight');
  if (!$('btn-stop-chat').classList.contains('hidden')) {
    $('btn-stop-chat').textContent = '停止上一会话';
    $('btn-run-chat').textContent = '上一会话执行中…';
  }
  if (state.activeProjectId !== projectId || state.activeSessionId !== sessionId) {
    $('proj-input-box').value = '';
  }
  state.activeProjectId = projectId;
  state.activeSessionId = sessionId;
  state.focusTurnUid = turnUid;
  state.debugMessages = [];
  state.recallPrefs.taskIntent = '';
  state.recallPrefs.viewOverrides = {};
  state.intentPickerOpen = false;
  state.lastRecallQuery = '';
  state.view = 'project';
  $('view-home').classList.add('hidden');
  $('view-idea').classList.add('hidden');
  $('view-project').classList.remove('hidden');
  $('proj-recall-error').textContent = '';
  updateSavingsHint({}, {});
  clearChatErrorActions();
  await loadComposerSession();
}

async function loadComposerSession() {
  const messages = state.debugMessages;
  state.loadingSession = true;
  setComposerBusy();
  try {
    await loadProjectDetail();
  } catch (err) {
    if (messages === state.debugMessages) {
      $('proj-recall-error').textContent = `加载会话失败，请重新打开项目。 ${err.message}`;
    }
    return;
  }
  if (messages === state.debugMessages) {
    state.loadingSession = false;
    setComposerBusy();
  }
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
  const messages = state.debugMessages;
  const params = new URLSearchParams({ history: 'project' });
  if (state.activeSessionId) params.set('session_id', state.activeSessionId);
  if (state.focusTurnUid) params.set('turn_uid', state.focusTurnUid);
  if (query) params.set('query', query);
  const data = await apiGet(`/api/projects/${encodeURIComponent(state.activeProjectId)}?${params.toString()}`);
  if (state.view !== 'project' || messages !== state.debugMessages) return;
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
    alertEl.classList.toggle('stale-only', !(data.decisions || []).some(d => d.status === 'conflict'));
    alertEl.classList.remove('hidden');
    alertEl.textContent = `决策联动预警：${p.stale_alerts.join('；')}`;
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
          title: `${btn.dataset.resLabel}`,
          sourceLabel: '项目参考资料（Resources）',
        });
      });
    });
  }

  // Chat stream + Debug turns
  renderChatStream(data.messages || []);

  // Token counter
  updateTokenCounter(data.token_counter);

  // Right Upper: Explainable Hot/Warm/Cold Recall (surface priority alerts first)
  renderRecallPanel(data.recall, { initialLoad: true });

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
  const chosenModel = (agentId === activeAgentObj.id && modelName)
    || activeAgentObj.default_model || activeAgentObj.detected_model || models[0] || '';
  if (chosenModel && !models.includes(chosenModel)) {
    models.unshift(chosenModel);
  }
  const modelLabels = activeAgentObj.model_labels || {};
  modelSel.innerHTML =
    models
      .map((m) => {
        const label = modelLabels[m] ? `${modelLabels[m]} (${m})` : m;
        return `<option value="${escapeHtml(m)}" ${m === chosenModel ? 'selected' : ''}>${escapeHtml(label)}</option>`;
      })
      .join('') +
    `<option value="${CUSTOM_MODEL_SENTINEL}">＋ 自定义模型…</option>`;

  const canExecute = activeAgentObj.can_execute ?? activeAgentObj.ready;
  dot.classList.toggle('offline', !canExecute);

  const { effortOptions, selectedEffort } = modelEfforts(activeAgentObj, chosenModel, agentId === activeAgentObj.id && effort);
  effortSel.innerHTML = effortOptions
    .map(level => `<option value="${escapeHtml(level)}">${escapeHtml(EFFORT_LABELS[level] || level)}</option>`)
    .join('');
  effortSel.value = selectedEffort || '';
  effortWrap.classList.toggle('hidden', !selectedEffort);
  const effortBadge = selectedEffort
    ? `<span class="engine-mini-pill">推理：${escapeHtml(EFFORT_LABELS[selectedEffort] || selectedEffort)}</span>`
    : '';
  const statusBadge = canExecute
    ? `<span class="engine-status-pill online">● 在线</span>`
    : `<span class="engine-status-pill offline">○ 待连接</span>`;
  const chosenLabel = modelLabels[chosenModel] || chosenModel;
  $('proj-engine-text').innerHTML = `
    <div class="engine-main-line">${escapeHtml(activeAgentObj.name)} · ${escapeHtml(chosenLabel)}</div>
    <div class="engine-sub-line">${effortBadge}${statusBadge}</div>
  `;
}

function setComposerBusy(busy = state.composerBusy) {
  state.composerBusy = busy;
  for (const id of ['proj-agent-select', 'proj-model-select', 'proj-effort-select', 'proj-use-memory',
    'btn-run-chat', 'btn-new-chat', 'btn-open-harness-settings']) {
    const el = $(id);
    if (el) el.disabled = Boolean(busy || state.loadingSession);
  }
}

async function changeProjectEngine(agent, model, effort) {
  const project = state.projectData?.project;
  if (!project || $('btn-run-chat').disabled) return;
  const messages = state.debugMessages;
  const current = () => state.view === 'project' && state.debugMessages === messages;
  const beforeReadback = state.recallPrefs.memoryReadback && project.active_agent === 'Ollama';
  setComposerBusy(true);
  try {
    if (model === CUSTOM_MODEL_SENTINEL) {
      model = await promptAddCustomModel(agent);
      if (!current()) return;
      if (!model) {
        syncAgentModelSelectors(project.active_agent, project.active_model, project.reasoning_effort);
        return;
      }
    }
    syncAgentModelSelectors(agent, model, effort);
    const selection = {
      active_agent: $('proj-agent-select').value,
      active_model: $('proj-model-select').value,
      reasoning_effort: $('proj-effort-select').value,
    };
    if (!selection.active_model || selection.active_model === CUSTOM_MODEL_SENTINEL) {
      throw new Error('请先配置可用模型');
    }
    const res = await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, selection);
    if (!current()) return;
    const saved = res.project;
    Object.assign(state.projectData.project, {
      active_agent: saved.active_agent,
      active_model: saved.active_model,
      reasoning_effort: saved.reasoning_effort,
    });
    syncAgentModelSelectors(saved.active_agent, saved.active_model, saved.reasoning_effort);
    $('proj-recall-error').textContent = '';
    clearChatErrorActions();
  } catch (err) {
    if (!current()) return;
    syncAgentModelSelectors(project.active_agent, project.active_model, project.reasoning_effort);
    $('proj-recall-error').textContent = `切换失败：${err.message}`;
  } finally {
    setComposerBusy(false);
    if (current()) {
      renderRecallControlBar(state.projectData?.recall);
      if (Boolean(beforeReadback) !== buildRecallParams().memory_readback) refreshRecallWithPrefs();
    }
  }
}

function buildRecallParams() {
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

function updateSavingsHint(tcOverride = null, recallOverride = null) {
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

function updateTokenCounter(tc) {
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

function renderChatStream(messages) {
  const stream = $('proj-chat-stream');
  const allMsgs = [...messages, ...state.debugMessages];
  if (!allMsgs.length) {
    stream.innerHTML = `<div class="empty-state">该项目尚无对话。在下方输入消息开始。</div>`;
    return;
  }

  stream.innerHTML = allMsgs
    .map((m) => {
      const focused = m.turn_uid === state.focusTurnUid ? 'focused' : '';
      return `
        <div class="turn-pair ${focused}" data-turn-uid="${escapeHtml(m.turn_uid)}">
          <div class="msg-row user">
            <div class="msg-bubble" title="查看本轮记忆的入选依据">${escapeHtml(m.prompt)}</div>
            <div class="msg-meta">${escapeHtml(m.source)} · ${escapeHtml(m.window_tag || '调试')} · ${escapeHtml(fmtTime(m.created_at))} · 本轮 ${fmtNum(m.est_tokens)} tok</div>
          </div>
          <div class="msg-row ai">
            <div class="msg-bubble md-content">${renderMarkdown(m.answer)}</div>
          </div>
        </div>`;
    })
    .join('');

  wireMarkdownFileRefs(stream, 'projRight');

  stream.querySelectorAll('.turn-pair').forEach((pair, index) => {
    const msg = allMsgs[index];
    const uid = msg.turn_uid;
    pair.querySelector('.msg-row.user .msg-bubble').addEventListener('click', async () => {
      if ($('btn-run-chat').disabled) return;
      state.focusTurnUid = uid;
      state.recallPrefs.viewOverrides = {};
      state.lastRecallQuery = msg.prompt || '';
      stream.querySelectorAll('.turn-pair').forEach((el) => el.classList.toggle('focused', el.dataset.turnUid === uid));
      const messages = state.debugMessages;
      const recall = await apiSend('POST', '/api/recall', {
        project_id: state.activeProjectId,
        query: msg.prompt,
        session_id: state.activeSessionId,
        use_memory: $('proj-use-memory').checked,
        ...buildRecallParams(),
      });
      if (messages !== state.debugMessages || $('btn-run-chat').disabled || state.focusTurnUid !== uid) return;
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
  if (focusedEl && focusedEl !== stream.lastElementChild) {
    focusedEl.scrollIntoView({ block: 'nearest' });
  } else {
    stream.scrollTop = stream.scrollHeight;
  }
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

function prioClass(priority) {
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

function renderRecallControlBar(recall) {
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

async function refreshRecallWithPrefs(revealUid = '') {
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

function renderRecallPanel(recall, opts = {}) {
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
            <span class="deliverable-path" title="${escapeHtml(f.path)}">${escapeHtml(f.path)}</span>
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
        title: `${f.path}`,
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
  if (isSplitMode()) {
    const viewKey = slotKey === 'homeRight' ? 'home' : 'project';
    const side = slotKey === 'projLeft' ? 'left' : 'right';
    setSplitDrawer(viewKey, side);
  } else if (state.collapsed[cfg.collapseKey]) {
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
  if (wBtn) wBtn.textContent = '宽屏';
  const fBtn = document.querySelector(`[data-fullscreen-reader="${slotKey}"]`);
  if (fBtn) fBtn.textContent = '全屏';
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
  if (fBtn) {
    fBtn.textContent = next ? '退出全屏' : '全屏';
    if (!next && document.activeElement === fBtn) {
      fBtn.blur();
    }
  }
}

async function openProjectFileInSidebar(slotKey, projectId, relPath, meta = {}) {
  const title = meta.title || `${relPath}`;
  openSidebarReader(slotKey, title, '<div class="empty-state">正在读取本地文件内容…</div>');
  try {
    const f = await apiGet(`/api/file?project_id=${encodeURIComponent(projectId)}&path=${encodeURIComponent(relPath)}`);
    const isMarkdown = !f.binary && /\.(md|markdown)$/i.test(f.path || relPath);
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

    const modeTabs = isMarkdown
      ? `<div class="reader-mode-switch" role="tablist">
           <button type="button" class="reader-mode-btn active" data-reader-mode="preview">预览</button>
           <button type="button" class="reader-mode-btn" data-reader-mode="source">&lt;/&gt; 源码</button>
         </div>`
      : '';
    const jumpAction = meta.linkedTurnUid
      ? `<button type="button" class="chip-btn chip-accent" id="btn-jump-file-turn">查看产出原对话</button>`
      : '';
    const toolbar = modeTabs || jumpAction ? `<div class="reader-toolbar">${modeTabs}${jumpAction}</div>` : '';
    const truncNote = f.truncated
      ? `<div class="stale-alert-row">文件较大，当前已截取前 120 KB 预览。</div>`
      : '';

    const contentBlock = isMarkdown
      ? `<div class="reader-md md-content" id="reader-md-view">${renderMarkdown(f.content)}</div>
         <pre class="reader-code hidden" id="reader-raw-view">${escapeHtml(f.content)}</pre>`
      : `<pre class="reader-code">${escapeHtml(f.content)}</pre>`;

    const bodyEl = openSidebarReader(
      slotKey,
      title,
      `<div class="reader-meta-bar">${metaTags}</div>${toolbar}${truncNote}${contentBlock}`
    );

    if (isMarkdown) {
      const mdView = bodyEl.querySelector('#reader-md-view');
      const rawView = bodyEl.querySelector('#reader-raw-view');
      wireMarkdownFileRefs(mdView, slotKey);
      bodyEl.querySelectorAll('.reader-mode-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          const isPrev = btn.dataset.readerMode === 'preview';
          bodyEl.querySelectorAll('.reader-mode-btn').forEach((b) => b.classList.toggle('active', b === btn));
          if (mdView) mdView.classList.toggle('hidden', !isPrev);
          if (rawView) rawView.classList.toggle('hidden', isPrev);
        });
      });
    }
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

function openGlobalRuleModal(rule = null) {
  const form = $('form-global-rule');
  form.reset();
  if (rule) {
    $('modal-global-rule-title').textContent = `修改全局规定 · ${rule.id}`;
    $('btn-global-rule-submit').textContent = '保存修改';
    form.elements.rule_id.value = rule.id;
    form.elements.title.value = rule.title || '';
    form.elements.content.value = rule.content || '';
    form.elements.enabled.checked = rule.enabled !== false;
  } else {
    $('modal-global-rule-title').textContent = '添加全局规定';
    $('btn-global-rule-submit').textContent = '保存并全局生效';
    form.elements.rule_id.value = '';
    form.elements.enabled.checked = true;
  }
  openModal('modal-global-rule', $('rule-title-input'));
}

function openGlobalRuleReader(rule) {
  if (!rule) return;
  const enabled = rule.enabled !== false;
  const html = `
    <div class="detail-block"><strong>标题：</strong>${escapeHtml(rule.title)}\n<strong>编号：</strong>${escapeHtml(rule.id)}\n<strong>生效范围：</strong>所有项目 · 所有对话必遵守（永不截断）\n<strong>状态：</strong>${enabled ? '全局生效中' : '已停用'}\n<strong>更新时间：</strong>${escapeHtml(rule.updated_at || rule.created_at || '')}</div>
    <div class="detail-block"><strong>规定正文：</strong>\n${escapeHtml(rule.content)}</div>
    <div class="drawer-actions">
      <button id="reader-rule-edit" class="btn-primary">修改规定</button>
      <button id="reader-rule-toggle" class="btn-secondary">${enabled ? '暂停生效' : '重新启用'}</button>
      <button id="reader-rule-delete" class="btn-danger">删除</button>
    </div>
  `;
  const bodyEl = openSidebarReader(activeRightSlot(), `全局规定 · ${rule.id}`, html);
  bodyEl.querySelector('#reader-rule-edit').addEventListener('click', () => {
    closeSidebarReader(activeRightSlot());
    openGlobalRuleModal(rule);
  });
  bodyEl.querySelector('#reader-rule-toggle').addEventListener('click', async () => {
    const res = await apiSend('PATCH', `/api/global-rules/${encodeURIComponent(rule.id)}`, { enabled: !enabled });
    await refreshCurrentView();
    openGlobalRuleReader(res.rule);
  });
  bodyEl.querySelector('#reader-rule-delete').addEventListener('click', async () => {
    if (!window.confirm(`确认删除全局规定「${rule.title}」？`)) return;
    await apiSend('DELETE', `/api/global-rules/${encodeURIComponent(rule.id)}`, {});
    closeSidebarReader(activeRightSlot());
    await refreshCurrentView();
  });
}

function openAllGlobalRulesReader(rules) {
  const blocks = (rules || [])
    .map(
      (r) =>
        `<div class="detail-block"><strong>${escapeHtml(r.id)} · ${escapeHtml(r.title)}</strong>\n${escapeHtml(r.content)}</div>`
    )
    .join('');
  openSidebarReader(
    activeRightSlot(),
    `全局规定 (${(rules || []).length})`,
    `<div class="reader-meta-bar"><span>作用域：所有项目、所有子项目、所有对话自动置顶遵守</span></div>${blocks || '<div class="empty-state">暂无全局规定</div>'}`
  );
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
    $('modal-decision-title').textContent = isActive ? `修改决策 · ${dec.event_id}` : `确认并修订建议 · ${dec.event_id}`;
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
    $('modal-decision-title').textContent = '添加重要决策';
    $('btn-decision-submit').textContent = '保存并生效';
    projSel.disabled = false;
    topicInput.readOnly = false;
    topicNote.textContent = '';
    auditHint.textContent =
      '提交后将自动写入本地原话证据并通过 V0.5 硬核验，所有 Agent（Antigravity / Codex / DSH）下次对话自动置顶遵守。';
  }

  openModal('modal-decision', mode === 'edit' ? summaryInput : topicInput);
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
        <button id="drawer-dec-edit" class="btn-primary">${dec.status === 'pending' ? '修改并拍板生效' : '修改此决策'}</button>
        ${isActiveConfirmed ? '<button id="drawer-dec-bind" class="btn-secondary">绑定受影响稿件</button>' : ''}
        ${isActiveConfirmed ? '<button id="drawer-dec-retract" class="btn-danger">撤回此决策</button>' : ''}
      </div>`
    : '';

  const html = `
    <div class="detail-block"><strong>主题：</strong>${escapeHtml(dec.topic)}\n<strong>编号：</strong>${escapeHtml(dec.event_id)}\n<strong>状态：</strong>${escapeHtml(dec.status_label)}（${escapeHtml(dec.kind)}）\n<strong>登记方：</strong>${escapeHtml(dec.recorded_by)}\n<strong>时间：</strong>${escapeHtml(dec.occurred_at)}${superseded}</div>
    <div class="detail-block"><strong>核心摘要：</strong>\n${escapeHtml(dec.summary)}</div>
    <div class="detail-block"><strong>本地硬核验原话：</strong>\n「${escapeHtml(dec.quote)}」\n\n证据位置：${escapeHtml(dec.source_file)} #${escapeHtml(dec.message_id)}</div>
    ${deps ? `<div class="detail-block"><strong>绑定稿件依赖：</strong>\n${escapeHtml(deps)}</div>` : ''}
    ${actionsHtml}
  `;
  openGenericDrawer(`重要决策 · ${dec.event_id}`, html);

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
      let suggestions = [];
      try {
        const listed = await apiGet(`/api/files/list?project_id=${encodeURIComponent(dec.project_id || state.activeProjectId || 'weavedesk')}`);
        suggestions = (listed.files || []).map((f) => f.path);
      } catch {
        // ignore autocomplete lookup errors
      }
      const ref = await openQuickInputModal({
        title: `绑定受影响稿件 · ${dec.event_id}`,
        label: '项目相对路径 *',
        placeholder: '例如 docs/method.md（可从下拉提示选择）',
        hint: '绑定后，若此决策日后被修订或撤回，该稿件将自动亮起 stale 预警提醒复核。',
        suggestions,
      });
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
      const reason = await openQuickInputModal({
        title: `撤回决定 · ${dec.event_id}`,
        label: `撤回「${dec.topic}」的理由（至少 4 个字）*`,
        defaultValue: `撤回决定 ${dec.event_id}，暂不设替代`,
        minLength: 4,
        submitLabel: '确认撤回',
        hint: '撤回将写入原话证据，并自动把已绑定的旧稿标记为 stale。',
      });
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
          .map((t) => `${t.is_anchor ? '> ' : '  '}[${t.created_at}] ${t.prompt_preview}`)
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
  openModal('modal-new-project', form.elements.name);
}

/* ==================== EVENT WIRING ==================== */
function wireEvents() {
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

  // Docked sidebar reader controls (Back, Wide & Fullscreen toggle + Esc exit / Modal Esc + Focus Return)
  document.querySelectorAll('[data-close-reader]').forEach((btn) => {
    btn.addEventListener('click', () => closeSidebarReader(btn.dataset.closeReader));
  });
  document.querySelectorAll('[data-widen-reader]').forEach((btn) => {
    btn.addEventListener('click', () => {
      toggleReaderWide(btn.dataset.widenReader);
      const isWide = state.wideReader[btn.dataset.widenReader];
      btn.textContent = isWide ? '还原' : '宽屏';
    });
  });
  document.querySelectorAll('[data-fullscreen-reader]').forEach((btn) => {
    btn.addEventListener('click', () => toggleReaderFullscreen(btn.dataset.fullscreenReader));
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Escape') return;
    // 1. Exit fullscreen reader first
    const fsKeys = Object.keys(state.fullscreenReader).filter((k) => state.fullscreenReader[k]);
    if (fsKeys.length) {
      fsKeys.forEach((k) => toggleReaderFullscreen(k, false));
      return;
    }
    // 2. Close topmost open modal/drawer and restore keyboard focus to trigger
    if (closeTopModal()) {
      return;
    }
    // 3. Close split-screen overlay sidebar drawer if open
    if (isSplitMode() && (state.splitDrawer.home || state.splitDrawer.project)) {
      closeSplitDrawers();
    }
  });

  // Modal & Drawer closers (with focus restoration)
  document.querySelectorAll('[data-close]').forEach((btn) => {
    btn.addEventListener('click', () => closeModal(btn.dataset.close, true));
  });
  document.querySelectorAll('.modal-backdrop').forEach((bg) => {
    bg.addEventListener('click', (ev) => {
      if (ev.target === bg) closeModal(bg.id, true);
    });
  });

  // Home controls & Idea Dialog flow (Hero Idea Hub + Quick Chips + Collapsible Starter Templates)
  $('btn-open-settings').addEventListener('click', () => openHarnessSettingsModal());
  const btnOpenHarness = $('btn-open-harness-settings');
  if (btnOpenHarness) {
    btnOpenHarness.addEventListener('click', () => openHarnessSettingsModal());
  }

  // Harness local config & connectivity test
  const presetSel = $('harness-openai-preset');
  if (presetSel) {
    presetSel.addEventListener('change', () => {
      const presets = state.harnessConfig?.presets || {};
      const chosen = presets[presetSel.value];
      if (!chosen) return;
      if ($('harness-openai-url')) $('harness-openai-url').value = chosen.base_url || '';
      if ($('harness-openai-model')) $('harness-openai-model').value = chosen.default_model || '';
    });
  }

  const saveHarnessFromForm = async (extraOpenAi = {}) => {
    const saveMsg = $('harness-save-msg');
    const btn = $('btn-save-harness');
    if (btn) btn.disabled = true;
    if (saveMsg) {
      saveMsg.textContent = '正在保存到本机配置…';
      saveMsg.className = 'harness-test-msg';
    }
    try {
      const payload = {
        ollama: {
          base_url: ($('harness-ollama-url')?.value || '').trim(),
          default_model: ($('harness-ollama-model')?.value || '').trim(),
        },
        openai_compat: {
          preset: $('harness-openai-preset')?.value || 'custom',
          base_url: ($('harness-openai-url')?.value || '').trim(),
          default_model: ($('harness-openai-model')?.value || '').trim(),
          api_key: ($('harness-openai-key')?.value || '').trim(),
          ...extraOpenAi,
        },
        cli: {
          codex: { command: ($('harness-cli-codex')?.value || '').trim() },
          antigravity: {
            command: ($('harness-cli-agy')?.value || '').trim(),
            approval_policy: $('harness-cli-agy-policy')?.value || 'auto_read',
          },
          dsh: {
            command: ($('harness-cli-dsh')?.value || '').trim(),
            profile: ($('harness-cli-dsh-profile')?.value || '').trim(),
          },
        },
      };
      const res = await apiSend('POST', '/api/harness/config', payload);
      if (res.harness) renderHarnessSettings(res.harness);
      if (res.agent_catalog) {
        state.agentCatalog = res.agent_catalog;
        if (state.homeData?.system) {
          state.homeData.system.agent_catalog = res.agent_catalog;
          state.homeData.system.harness = res.harness;
          renderSettingsInfo(state.homeData.system);
        }
        if (state.view === 'project' && state.projectData?.project) {
          const curAgent = $('proj-agent-select')?.value || state.projectData.project.active_agent;
          const curModel = $('proj-model-select')?.value || state.projectData.project.active_model;
          const curEffort = $('proj-effort-select')?.value || state.projectData.project.reasoning_effort;
          syncAgentModelSelectors(curAgent, curModel, curEffort);
        }
      }
      if (saveMsg) {
        saveMsg.textContent = '已保存到本机 .local-memory/harness_config.json';
        saveMsg.className = 'harness-test-msg is-ok';
      }
      return true;
    } catch (err) {
      if (saveMsg) {
        saveMsg.textContent = `保存失败：${err.message}`;
        saveMsg.className = 'harness-test-msg is-err';
      }
      return false;
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  const harnessForm = $('form-harness-config');
  if (harnessForm) {
    harnessForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      await saveHarnessFromForm();
    });
  }

  const clearKeyBtn = $('btn-clear-openai-key');
  if (clearKeyBtn) {
    clearKeyBtn.addEventListener('click', async () => {
      if ($('harness-openai-key')) $('harness-openai-key').value = '';
      await saveHarnessFromForm({ api_key: '', clear_api_key: true });
    });
  }

  const wireHarnessTest = (btnId, provider, msgId) => {
    const btn = $(btnId);
    if (!btn) return;
    btn.addEventListener('click', async () => {
      const msgEl = $(msgId);
      btn.disabled = true;
      if (msgEl) {
        msgEl.textContent = '正在保存并测试连通…';
        msgEl.className = 'harness-test-msg';
      }
      const saved = await saveHarnessFromForm();
      if (!saved) {
        btn.disabled = false;
        return;
      }
      try {
        const res = await apiSend('POST', '/api/harness/test', { provider });
        if (msgEl) {
          const lat = res.latency_ms !== undefined ? `（${res.latency_ms}ms）` : '';
          msgEl.textContent = `${res.ok ? '正常 · ' : '异常 · '}${res.detail || ''}${lat}`;
          msgEl.className = `harness-test-msg ${res.ok ? 'is-ok' : 'is-err'}`;
        }
      } catch (err) {
        if (msgEl) {
          msgEl.textContent = `检测失败：${err.message}`;
          msgEl.className = 'harness-test-msg is-err';
        }
      } finally {
        btn.disabled = false;
      }
    });
  };
  wireHarnessTest('btn-test-ollama', 'ollama', 'harness-ollama-test-msg');
  wireHarnessTest('btn-test-openai', 'openai_compat', 'harness-openai-test-msg');
  const installAgyBtn = $('btn-install-agy-cli');
  if (installAgyBtn) {
    installAgyBtn.addEventListener('click', () => {
      runOneClickInstallAntigravityCli($('harness-cli-test-msg'), installAgyBtn);
    });
  }

  const loginAgyBtn = $('btn-login-agy-cli');
  if (loginAgyBtn) {
    loginAgyBtn.addEventListener('click', () => {
      runOpenAntigravityCliLogin($('harness-cli-test-msg'), loginAgyBtn);
    });
  }

  const testCliBtn = $('btn-test-cli');
  if (testCliBtn) {
    testCliBtn.addEventListener('click', async () => {
      const msgEl = $('harness-cli-test-msg');
      testCliBtn.disabled = true;
      if (msgEl) {
        msgEl.textContent = '正在保存并探测 Codex / DSH / Antigravity CLI…';
        msgEl.className = 'harness-test-msg';
      }
      const saved = await saveHarnessFromForm();
      if (!saved) {
        testCliBtn.disabled = false;
        return;
      }
      try {
        const results = await Promise.all([
          apiSend('POST', '/api/harness/test', { provider: 'codex' }),
          apiSend('POST', '/api/harness/test', { provider: 'dsh' }),
          apiSend('POST', '/api/harness/test', { provider: 'antigravity' }),
        ]);
        const summary = results
          .map((r) => `${r.ok ? '可用 · ' : '未检测到 · '}${r.detail}`)
          .join(' ｜ ');
        const anyOk = results.some((r) => r.ok);
        if (msgEl) {
          msgEl.textContent = summary;
          msgEl.className = `harness-test-msg ${anyOk ? 'is-ok' : ''}`;
        }
      } catch (err) {
        if (msgEl) {
          msgEl.textContent = `探测失败：${err.message}`;
          msgEl.className = 'harness-test-msg is-err';
        }
      } finally {
        testCliBtn.disabled = false;
      }
    });
  }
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
  $('btn-home-add-rule').addEventListener('click', () => openGlobalRuleModal());
  $('btn-proj-add-decision').addEventListener('click', () => openDecisionModal('create', null, state.activeProjectId));
  $('btn-clear-date').addEventListener('click', () => {
    state.homeDateFilter = '';
    loadHome();
  });

  // Add / Edit Global Rule submission
  $('form-global-rule').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const ruleId = form.elements.rule_id.value.trim();
    const payload = {
      title: form.elements.title.value.trim(),
      content: form.elements.content.value.trim(),
      enabled: form.elements.enabled.checked,
    };
    try {
      if (ruleId) {
        await apiSend('PATCH', `/api/global-rules/${encodeURIComponent(ruleId)}`, payload);
      } else {
        await apiSend('POST', '/api/global-rules', payload);
      }
      closeModal('modal-global-rule', true);
      await refreshCurrentView();
    } catch (err) {
      alert(`保存全局规定失败：${err.message}`);
    }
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
      closeModal('modal-decision', true);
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

  // Create new main project or sub-project
  $('form-new-project').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.target);
    const payload = Object.fromEntries(fd.entries());
    const res = await apiSend('POST', '/api/projects', payload);
    ev.target.reset();
    closeModal('modal-new-project', true);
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
    openModal('modal-edit-progress', form.elements.next_todo);
  });
  $('form-edit-progress').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.target);
    await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, Object.fromEntries(fd.entries()));
    closeModal('modal-edit-progress', true);
    await loadProjectDetail();
  });

  // Add / Upload resource (visual modal with file picker & drag-drop)
  $('btn-add-resource').addEventListener('click', () => openAddResourceModal());

  let resSearchTimer = null;
  const resSearchInput = $('res-picker-search');
  if (resSearchInput) {
    resSearchInput.addEventListener('input', () => {
      clearTimeout(resSearchTimer);
      resSearchTimer = setTimeout(() => loadResourcePickerList(resSearchInput.value), 160);
    });
  }
  const resPickBtn = $('btn-res-pick-local');
  const resFileInput = $('res-file-input');
  const resDropZone = $('res-drop-zone');
  if (resPickBtn && resFileInput) {
    resPickBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      resFileInput.click();
    });
    resFileInput.addEventListener('change', () => {
      const f = resFileInput.files?.[0];
      if (f) handleResourceFileUpload(f);
      resFileInput.value = '';
    });
  }
  if (resDropZone && resFileInput) {
    resDropZone.addEventListener('click', () => resFileInput.click());
    resDropZone.addEventListener('dragover', (ev) => {
      ev.preventDefault();
      resDropZone.classList.add('is-dragover');
    });
    resDropZone.addEventListener('dragleave', () => resDropZone.classList.remove('is-dragover'));
    resDropZone.addEventListener('drop', (ev) => {
      ev.preventDefault();
      resDropZone.classList.remove('is-dragover');
      const f = ev.dataTransfer?.files?.[0];
      if (f) handleResourceFileUpload(f);
    });
  }
  const resManualForm = $('form-res-manual');
  if (resManualForm) {
    resManualForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const inp = $('res-manual-path');
      const msg = $('res-modal-msg');
      const val = (inp?.value || '').trim();
      if (!val) return;
      try {
        await mountProjectResourcePath(val);
        inp.value = '';
        if (msg) {
          msg.textContent = `已挂载：${val}`;
          msg.className = 'harness-test-msg is-ok';
        }
        await loadResourcePickerList($('res-picker-search')?.value || '');
      } catch (err) {
        if (msg) {
          msg.textContent = `挂载失败：${err.message}`;
          msg.className = 'harness-test-msg is-err';
        }
      }
    });
  }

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

  // One-click install project memory hooks in Settings
  const installHooksBtn = $('btn-install-project-hooks');
  if (installHooksBtn) {
    installHooksBtn.addEventListener('click', async () => {
      const msgEl = $('harness-hooks-msg');
      const pid = state.activeProjectId || state.homeData?.projects?.[0]?.id || 'weavedesk';
      installHooksBtn.disabled = true;
      if (msgEl) {
        msgEl.textContent = '正在为当前项目安装 Antigravity & Codex 记忆钩子…';
        msgEl.className = 'harness-test-msg';
      }
      try {
        const res = await apiSend('POST', `/api/projects/${encodeURIComponent(pid)}/install-hooks`, { dry_run: false });
        if (res.agent_catalog) {
          state.agentCatalog = res.agent_catalog;
          if (state.homeData?.system) {
            state.homeData.system.agent_catalog = res.agent_catalog;
            renderSettingsInfo(state.homeData.system);
          }
        }
        if (msgEl) {
          msgEl.textContent = `已为项目安装并保护记忆钩子（${res.project_root}）`;
          msgEl.className = 'harness-test-msg is-ok';
        }
      } catch (err) {
        if (msgEl) {
          msgEl.textContent = `安装失败：${err.message}`;
          msgEl.className = 'harness-test-msg is-err';
        }
      } finally {
        installHooksBtn.disabled = false;
      }
    });
  }

  $('btn-new-chat').addEventListener('click', () => {
    $('proj-input-box').value = '';
    $('proj-recall-error').textContent = '';
    clearChatErrorActions();
    state.activeSessionId = newClientSessionId();
    state.focusTurnUid = '';
    state.debugMessages = [];
    state.recallPrefs.viewOverrides = {};
    state.intentPickerOpen = false;
    state.lastRecallQuery = '';
    updateSavingsHint({}, {});
    loadComposerSession();
  });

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

  // Linked Agent / Model / Effort selectors
  $('proj-agent-select').addEventListener('change', ev => changeProjectEngine(ev.target.value));
  for (const id of ['proj-model-select', 'proj-effort-select']) {
    $(id).addEventListener('change', () => changeProjectEngine(
      $('proj-agent-select').value, $('proj-model-select').value, $('proj-effort-select').value
    ));
  }

  // Real model execution via Harness SSE Streaming + Stop Generation (Enter submits directly)
  let activeChatAbort = null;
  const runChatBtn = $('btn-run-chat');
  const stopChatBtn = $('btn-stop-chat');
  const projInputForm = $('proj-input-form');
  if (stopChatBtn) {
    stopChatBtn.addEventListener('click', () => {
      if (!activeChatAbort) return;
      stopChatBtn.disabled = true;
      runChatBtn.textContent = '断开中…';
      activeChatAbort.abort();
    });
  }
  if (projInputForm && runChatBtn) {
    projInputForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const box = $('proj-input-box');
      const originalInput = box.value;
      const q = originalInput.trim();
      const messages = state.debugMessages;
      const current = () => state.view === 'project' && state.debugMessages === messages;
      const error = $('proj-recall-error');
      const streamEl = $('proj-chat-stream');
      if (runChatBtn.disabled) return;
      if (!q) {
        box.focus();
        return;
      }

      const projectId = state.activeProjectId;
      const sessionId = state.activeSessionId;
      const agent = $('proj-agent-select').value;
      const model = $('proj-model-select').value;
      const effort = $('proj-effort-select')?.value || '';
      const useMemory = $('proj-use-memory').checked;

      error.textContent = '';
      clearChatErrorActions();
      if (!agent || !model || model === CUSTOM_MODEL_SENTINEL) {
        error.textContent = '请先选择 Agent 和模型。';
        return;
      }
      // Clear composer immediately on send so sent messages never linger in the input box.
      box.value = '';
      setComposerBusy(true);
      stopChatBtn.disabled = false;
      stopChatBtn.classList.remove('hidden');
      const stopLabel = stopChatBtn.textContent;
      const origLabel = runChatBtn.textContent;
      runChatBtn.textContent = '发送中…';

      const controller = new AbortController();
      activeChatAbort = controller;

      // Append live streaming bubble immediately
      const livePair = document.createElement('div');
      livePair.className = 'turn-pair focused';
      livePair.innerHTML = `
        <div class="msg-row user">
          <div class="msg-bubble">${escapeHtml(q)}</div>
          <div class="msg-meta">${escapeHtml(agent)} / ${escapeHtml(model)}</div>
        </div>
        <div class="msg-row ai">
          <div class="msg-bubble md-content streaming-bubble">
            <div class="streaming-status" role="status">正在组装记忆与全局规定…</div>
            <div class="streaming-permissions"></div>
            <div class="streaming-text"></div>
          </div>
        </div>`;
      if (streamEl) {
        const empty = streamEl.querySelector('.empty-state');
        if (empty) empty.remove();
        streamEl.appendChild(livePair);
        streamEl.scrollTop = streamEl.scrollHeight;
      }
      const statusNode = livePair.querySelector('.streaming-status');
      const permNode = livePair.querySelector('.streaming-permissions');
      const textNode = livePair.querySelector('.streaming-text');

      let accText = '';
      let donePayload = null;
      let streamErr = '';
      let streamErrCode = '';
      let cancelled = false;
      let disconnected = false;

      // A late preview must not replace the execution's recall panel.
      state.recallRequestSeq += 1;
      $('recall-scroll').classList.remove('is-updating');
      if (q !== state.lastRecallQuery) {
        state.recallPrefs.viewOverrides = {};
      }
      state.lastRecallQuery = q;

      try {
        const resp = await fetch('/api/chat/stream', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            project_id: projectId,
            session_id: sessionId,
            prompt: q,
            agent,
            model,
            reasoning_effort: effort,
            use_memory: useMemory,
            persist: true,
            ...buildRecallParams(),
          }),
          signal: controller.signal,
        });
        if (!resp.ok || !resp.body) {
          const failure = await resp.json().catch(() => ({}));
          streamErr = failure.error || `HTTP ${resp.status}`;
          streamErrCode = failure.code || '';
          throw new Error(streamErr);
        }
        const reader = resp.body.getReader();
        const decoder = new TextDecoder('utf-8');
        let buffer = '';

        const handleBlock = (block) => {
          let evName = 'message';
          const dataLines = [];
          for (const rawLine of block.split(/\r?\n/)) {
            if (rawLine.startsWith('event:')) evName = rawLine.slice(6).trim();
            else if (rawLine.startsWith('data:')) dataLines.push(rawLine.slice(5).trim());
          }
          if (!dataLines.length || donePayload || cancelled || streamErr) return;
          let payload;
          try {
            payload = JSON.parse(dataLines.join('\n'));
          } catch {
            return;
          }
          if (evName === 'cancelled') {
            cancelled = true;
            if (!accText && payload.partial) {
              accText = payload.partial;
              textNode.innerHTML = renderMarkdown(accText);
            }
          } else if (evName === 'meta') {
            if (current()) runChatBtn.textContent = '等待响应…';
            if (statusNode) statusNode.textContent = `已加载 ${(payload.recall?.pinned_global_rules || []).length} 条全局规定，等待 ${agent} 响应…`;
            if (current() && payload.recall) renderRecallPanel(payload.recall);
          } else if (evName === 'reasoning') {
            if (!accText) {
              if (current()) runChatBtn.textContent = '推理中…';
              statusNode.textContent = '正在推理，等待正文…';
            }
          } else if (evName === 'status') {
            if (statusNode) statusNode.textContent = payload.message || '执行中…';
          } else if (evName === 'permission_auto') {
            if (statusNode && !accText) {
              const tName = payload.tool_name || '只读操作';
              const tTitle = payload.title && payload.title !== tName ? ` · ${payload.title}` : '';
              const cnt = Number(payload.count || 0);
              const suffix = cnt > 0 ? `（本轮已自动放行 ${cnt} 项只读）` : '';
              statusNode.classList.remove('hidden');
              statusNode.textContent = `自动审核放行：${tName}${tTitle}${suffix}`;
            }
          } else if (evName === 'permission_request') {
            if (current()) runChatBtn.textContent = '等待授权…';
            if (statusNode) {
              statusNode.classList.remove('hidden');
              statusNode.textContent = payload.reason
                ? `需要你审核（${payload.reason}），确认后继续执行…`
                : '需要你在下方确认工具权限后继续执行…';
            }
            if (permNode && payload.request_id) {
              const card = document.createElement('div');
              card.className = 'perm-card';
              card.dataset.permId = payload.request_id;
              const opts = Array.isArray(payload.options) ? payload.options : [];
              const detailText = payload.detail || payload.title || '';
              const reasonHtml = payload.reason ? `<span class="perm-reason">${escapeHtml(payload.reason)}</span>` : '';
              card.innerHTML = `
                <div class="perm-head">
                  <span class="perm-badge">需要审核</span>
                  <span class="perm-tool">${escapeHtml(payload.tool_name || '工具调用')}</span>
                  ${reasonHtml}
                </div>
                ${detailText ? `<div class="perm-detail">${escapeHtml(detailText)}</div>` : ''}
                <div class="perm-actions">
                  ${opts
                    .map((opt) => {
                      const isAllow = /^allow/i.test(opt.kind || '') || /^allow/i.test(opt.option_id || '');
                      const cls = isAllow ? 'btn-primary perm-opt-btn' : 'btn-secondary perm-opt-btn';
                      return `<button type="button" class="${cls}" data-opt-id="${escapeHtml(opt.option_id || '')}">${escapeHtml(opt.name || opt.option_id || '确认')}</button>`;
                    })
                    .join('')}
                </div>`;
              card.querySelectorAll('.perm-opt-btn').forEach((btn) => {
                btn.addEventListener('click', async () => {
                  const optId = btn.dataset.optId || '';
                  card.querySelectorAll('.perm-opt-btn').forEach((b) => {
                    b.disabled = true;
                  });
                  btn.textContent = '提交中…';
                  try {
                    await apiSend('POST', '/api/chat/permission', {
                      request_id: payload.request_id,
                      option_id: optId,
                    });
                  } catch (err) {
                    card.querySelectorAll('.perm-opt-btn').forEach((b) => {
                      b.disabled = false;
                    });
                    if (error) error.textContent = `提交授权失败：${err.message}`;
                  }
                });
              });
              permNode.appendChild(card);
              if (current() && streamEl) streamEl.scrollTop = streamEl.scrollHeight;
            }
          } else if (evName === 'permission_resolved') {
            if (current()) runChatBtn.textContent = '执行中…';
            if (statusNode) statusNode.textContent = '已处理授权，继续执行…';
            const card = permNode?.querySelector(`.perm-card[data-perm-id="${CSS.escape(payload.request_id || '')}"]`);
            if (card) {
              const isAllow = /^allow/i.test(payload.kind || '') || /^allow/i.test(payload.option_id || '');
              card.classList.add(isAllow ? 'is-allowed' : 'is-denied');
              const actions = card.querySelector('.perm-actions');
              if (actions) {
                actions.innerHTML = `<span class="perm-result-tag">${isAllow ? '✓ ' : '✕ '}${escapeHtml(payload.option_name || payload.option_id || '已处理')}</span>`;
              }
            }
          } else if (evName === 'delta') {
            if (!payload.text) return;
            if (current()) runChatBtn.textContent = '生成中…';
            statusNode.classList.add('hidden');
            accText += payload.text || '';
            if (textNode) textNode.innerHTML = renderMarkdown(accText);
            if (current()) streamEl.scrollTop = streamEl.scrollHeight;
          } else if (evName === 'done') {
            donePayload = payload;
          } else if (evName === 'error') {
            streamErr = payload.error || '执行失败';
            streamErrCode = payload.code || '';
          }
        };

        while (true) {
          const { value, done } = await reader.read();
          if (done) {
            buffer += decoder.decode();
            break;
          }
          buffer += decoder.decode(value, { stream: true });
          const parts = buffer.split(/\r?\n\r?\n/);
          buffer = parts.pop() || '';
          for (const part of parts) {
            if (part.trim()) handleBlock(part);
          }
          if (donePayload || cancelled || streamErr) {
            reader.cancel().catch(() => {});
            break;
          }
        }
        if (buffer.trim()) handleBlock(buffer);
      } catch (err) {
        disconnected = controller.signal.aborted;
        if (!disconnected && !streamErr) streamErr = `连接中断，后台状态未知。 ${err.message}`;
      } finally {
        activeChatAbort = null;
        setComposerBusy(false);
        stopChatBtn.classList.add('hidden');
        stopChatBtn.textContent = stopLabel;
        runChatBtn.textContent = origLabel;
      }

      if (!current()) {
        if (disconnected && state.view === 'project') {
          error.textContent = '已断开上一会话的输出，后台可能仍在运行。';
        }
        return;
      }
      if (!donePayload) {
        let notice = '连接提前结束，后台状态未知。请先核对项目记录再重试。';
        if (cancelled) notice = '后台已确认取消本次执行。';
        else if (disconnected) notice = '已停止接收输出，后台可能仍在运行。请先核对项目记录再重试。';
        else if (streamErr) notice = streamErr;
        if (accText) {
          statusNode.classList.remove('hidden');
          statusNode.textContent = '部分输出';
        } else {
          livePair.remove();
          if (!cancelled && !box.value) {
            box.value = originalInput;
          }
        }
        error.textContent = notice;
        if (streamErr) renderChatErrorActions(agent, streamErrCode, streamErr);
        return;
      }

      state.activeSessionId = donePayload.session_id || state.activeSessionId;
      state.focusTurnUid = donePayload.turn?.turn_uid || '';
      statusNode.classList.remove('hidden');
      statusNode.textContent = '执行完成，正在刷新记录…';
      textNode.innerHTML = renderMarkdown(donePayload.turn?.answer || accText);
      messages.length = 0;
      setComposerBusy(true);
      runChatBtn.textContent = '刷新中…';
      try {
        await loadProjectDetail(q);
      } catch (err) {
        if (current()) {
          statusNode.textContent = '执行完成';
          error.textContent = `执行已完成，记录刷新失败。请重新打开项目查看。 ${err.message}`;
        }
        return;
      } finally {
        setComposerBusy(false);
        runChatBtn.textContent = origLabel;
      }
      if (!current()) return;
      state.recallPrefs.viewOverrides = {};
      if (donePayload.recall) {
        renderRecallPanel(donePayload.recall);
      }
      if (donePayload.token_counter) {
        updateTokenCounter({
          turn_tokens: donePayload.token_counter.turn_tokens || 0,
          session_tokens: state.projectData?.token_counter?.session_tokens || donePayload.token_counter.turn_tokens || 0,
          injected_memory_tokens: donePayload.token_counter.injected_memory_tokens || 0,
          exact: Boolean(donePayload.token_counter.exact),
          resumed: Boolean(donePayload.token_counter.resumed),
          cache_read_tokens: Number(donePayload.token_counter.cache_read_tokens || 0),
        });
      }
    });
  }
}

async function runOneClickInstallAntigravityCli(msgEl, btnEl, { onDone } = {}) {
  const origLabel = btnEl ? btnEl.textContent : '';
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = '正在安装 agy…';
  }
  if (msgEl) {
    msgEl.textContent = '正在下载并运行 Antigravity CLI 官方安装脚本，预计需 10～60 秒…';
    msgEl.className = 'harness-test-msg';
  }
  try {
    const res = await apiSend('POST', '/api/harness/install-cli', { agent: 'antigravity', open_login: false });
    if (res.config?.cli?.antigravity?.command && $('harness-cli-agy')) {
      $('harness-cli-agy').value = res.config.cli.antigravity.command;
    }
    if (res.agent_catalog) {
      state.agentCatalog = res.agent_catalog;
      if (state.homeData?.system) {
        state.homeData.system.agent_catalog = res.agent_catalog;
        if (res.harness && state.homeData.system.harness) {
          state.homeData.system.harness.cli = res.harness;
        }
        renderSettingsInfo(state.homeData.system);
      }
      if (state.projectData) {
        state.projectData.agent_catalog = res.agent_catalog;
      }
    }
    if (msgEl) {
      msgEl.textContent = `${res.message}`;
      msgEl.className = 'harness-test-msg is-ok';
    }
    if (typeof onDone === 'function') onDone(res);
    return res;
  } catch (err) {
    if (msgEl) {
      msgEl.textContent = `安装失败：${err.message}`;
      msgEl.className = 'harness-test-msg is-err';
    }
    return null;
  } finally {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = origLabel;
    }
  }
}

async function runOpenAntigravityCliLogin(msgEl, btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await apiSend('POST', '/api/harness/open-cli-login', { agent: 'antigravity' });
    if (msgEl) {
      msgEl.textContent = `${res.message}`;
      msgEl.className = 'harness-test-msg is-ok';
    }
  } catch (err) {
    if (msgEl) {
      msgEl.textContent = `${err.message}`;
      msgEl.className = 'harness-test-msg is-err';
    }
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function clearChatErrorActions() {
  const box = $('proj-error-actions');
  if (!box) return;
  box.innerHTML = '';
  box.classList.add('hidden');
}

function renderChatErrorActions(agent, errCode, errMsg) {
  const box = $('proj-error-actions');
  if (!box) return;
  box.innerHTML = '';
  const needsSetup =
    errCode === 'cli_not_found' ||
    errCode === 'auth_error' ||
    errCode === 'config_error' ||
    errCode === 'rate_limited' ||
    /未找到.*CLI|未配置 API Key|quota|usage limit|RESOURCE_EXHAUSTED/i.test(errMsg || '');
  if (!needsSetup) {
    box.classList.add('hidden');
    return;
  }

  const fallback = state.agentCatalog.find(item => item.id !== agent && item.can_execute);

  if (fallback) {
    const switchBtn = document.createElement('button');
    switchBtn.type = 'button';
    switchBtn.className = 'chip-btn chip-accent';
    switchBtn.textContent = `一键改用 ${fallback.label || fallback.name}`;
    switchBtn.addEventListener('click', () => changeProjectEngine(fallback.id));
    box.appendChild(switchBtn);
  }

  if (agent === 'Antigravity' && (errCode === 'cli_not_found' || /未找到/.test(errMsg || ''))) {
    const installBtn = document.createElement('button');
    installBtn.type = 'button';
    installBtn.className = 'chip-btn';
    installBtn.textContent = '一键安装并配置 Antigravity CLI';
    installBtn.addEventListener('click', () => {
      const errNode = $('proj-recall-error');
      runOneClickInstallAntigravityCli(errNode, installBtn, {
        onDone: (res) => {
          box.innerHTML = '';
          if (res?.needs_login) {
            const loginBtn = document.createElement('button');
            loginBtn.type = 'button';
            loginBtn.className = 'chip-btn chip-accent';
            loginBtn.textContent = '打开终端完成首次登录';
            loginBtn.addEventListener('click', () => runOpenAntigravityCliLogin(errNode, loginBtn));
            box.appendChild(loginBtn);
          }
        },
      });
    });
    box.appendChild(installBtn);
  }

  const cfgBtn = document.createElement('button');
  cfgBtn.type = 'button';
  cfgBtn.className = 'chip-btn';
  cfgBtn.textContent = '打开 API 配置';
  cfgBtn.addEventListener('click', () => {
    $('btn-open-harness-settings')?.click();
  });
  box.appendChild(cfgBtn);

  box.classList.remove('hidden');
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

function startIdeaPlaceholderCarousel() {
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

/* ==================== VOICE INPUT (WEB SPEECH API + CTRL+M) ==================== */
const voiceState = {
  recognition: null,
  activeInput: null,
  activeBtn: null,
  prefixText: '',
  finalText: '',
  listening: false,
};

function getSpeechRecognitionCtor() {
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}

function showVoiceFeedback(inputEl, message) {
  if (!message) return;
  if (inputEl && inputEl.id === 'proj-input-box' && $('proj-recall-error')) {
    $('proj-recall-error').textContent = message;
    return;
  }
  if (inputEl && inputEl.id === 'idea-input-box' && $('idea-error')) {
    $('idea-error').textContent = message;
    return;
  }
  const badge = $('home-idea-badge');
  if (badge) {
    if (!badge.dataset.defaultText) badge.dataset.defaultText = badge.textContent;
    badge.textContent = message;
    clearTimeout(badge._voiceTimer);
    badge._voiceTimer = setTimeout(() => {
      badge.textContent = badge.dataset.defaultText || '零门槛 · 说句大白话就能开始';
    }, 5000);
  }
}

function clearVoiceFeedback(inputEl) {
  if (inputEl && inputEl.id === 'proj-input-box' && $('proj-recall-error')) {
    if (/语音|麦克风|Win \+ H|Fn/.test($('proj-recall-error').textContent || '')) {
      $('proj-recall-error').textContent = '';
    }
  } else if (inputEl && inputEl.id === 'idea-input-box' && $('idea-error')) {
    if (/语音|麦克风|Win \+ H|Fn/.test($('idea-error').textContent || '')) {
      $('idea-error').textContent = '';
    }
  }
}

function setVoiceBtnListening(btn, listening) {
  if (!btn) return;
  btn.classList.toggle('is-listening', listening);
  btn.setAttribute('aria-pressed', listening ? 'true' : 'false');
  btn.title = listening ? '正在聆听，再次点击或按 Ctrl + M 停止' : '语音输入（Ctrl + M）';
}

function stopVoiceInput() {
  if (!voiceState.recognition) return;
  try {
    voiceState.recognition.stop();
  } catch (_) {
    // ignore stop race
  }
}

async function toggleVoiceInput(targetId, btnEl) {
  const inputEl = $(targetId);
  if (!inputEl) return;

  // Inside Windows desktop WebView2, invoke native Windows Voice Typing (Win+H)
  // because standalone WebView2 Runtime omits Chromium's proprietary Web Speech API keys.
  if (window.pywebview?.api?.start_native_dictation) {
    clearVoiceFeedback(inputEl);
    inputEl.focus();
    try {
      const nativeRes = await window.pywebview.api.start_native_dictation();
      if (nativeRes && nativeRes.ok) {
        return;
      }
    } catch (_) {
      // Fall through to Web Speech API
    }
  }

  if (voiceState.listening) {
    const sameTarget = voiceState.activeInput === inputEl;
    stopVoiceInput();
    if (sameTarget) return;
  }

  const SpeechCtor = getSpeechRecognitionCtor();
  const isMac = /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || '');
  const sysHint = isMac ? '按两下 Fn 键' : '按 Win + H';
  if (!SpeechCtor) {
    showVoiceFeedback(inputEl, `当前窗口不支持网页语音 API，可直接${sysHint}使用系统语音输入`);
    return;
  }

  clearVoiceFeedback(inputEl);
  const rec = new SpeechCtor();
  rec.lang = 'zh-CN';
  rec.continuous = true;
  rec.interimResults = true;

  const existing = inputEl.value || '';
  voiceState.recognition = rec;
  voiceState.activeInput = inputEl;
  voiceState.activeBtn = btnEl || document.querySelector(`.voice-btn[data-voice-target="${targetId}"]`);
  voiceState.prefixText = existing && !/\s$/.test(existing) ? `${existing} ` : existing;
  voiceState.finalText = '';
  voiceState.listening = true;
  setVoiceBtnListening(voiceState.activeBtn, true);
  inputEl.focus();

  rec.onresult = (ev) => {
    let interim = '';
    let finals = '';
    for (let i = 0; i < ev.results.length; i += 1) {
      const part = ev.results[i][0]?.transcript || '';
      if (ev.results[i].isFinal) {
        finals += part;
      } else {
        interim += part;
      }
    }
    voiceState.finalText = finals;
    const nextVal = `${voiceState.prefixText}${finals}${interim}`.trimStart();
    inputEl.value = nextVal;
    inputEl.dispatchEvent(new Event('input', { bubbles: true }));
  };

  rec.onerror = (ev) => {
    const code = ev?.error || '';
    if (code === 'aborted' || code === 'no-speech') return;
    let msg = `语音识别失败（${code || '未知错误'}），也可直接${sysHint}使用系统语音输入`;
    if (code === 'not-allowed' || code === 'service-not-allowed') {
      msg = `未获得麦克风权限，请在系统隐私设置中允许访问麦克风，或${sysHint}使用系统语音输入`;
    } else if (code === 'audio-capture') {
      msg = '未检测到可用麦克风，请检查麦克风设备连接';
    } else if (code === 'network') {
      msg = `浏览器语音服务连接失败（需联网/代理），可直接${sysHint}使用系统自带语音输入`;
    }
    showVoiceFeedback(inputEl, msg);
  };

  rec.onend = () => {
    setVoiceBtnListening(voiceState.activeBtn, false);
    if (voiceState.activeInput === inputEl) {
      voiceState.listening = false;
      voiceState.recognition = null;
      voiceState.activeInput = null;
      voiceState.activeBtn = null;
      inputEl.focus();
    }
  };

  try {
    rec.start();
  } catch (err) {
    setVoiceBtnListening(voiceState.activeBtn, false);
    voiceState.listening = false;
    voiceState.recognition = null;
    showVoiceFeedback(inputEl, `无法启动语音识别：${err.message || err}`);
  }
}

function resolveDefaultVoiceTarget() {
  const active = document.activeElement;
  if (active && active.id && document.querySelector(`.voice-btn[data-voice-target="${active.id}"]`)) {
    return active.id;
  }
  if (state.view === 'project' && $('proj-input-box')) return 'proj-input-box';
  if (state.view === 'idea' && $('idea-input-box')) return 'idea-input-box';
  return 'home-idea-input';
}

function wireVoiceInputs() {
  document.querySelectorAll('.voice-btn[data-voice-target]').forEach((btn) => {
    btn.addEventListener('click', () => {
      toggleVoiceInput(btn.dataset.voiceTarget || '', btn);
    });
  });

  document.addEventListener('keydown', (ev) => {
    if (ev.ctrlKey && !ev.metaKey && !ev.altKey && (ev.key === 'm' || ev.key === 'M')) {
      ev.preventDefault();
      const targetId = resolveDefaultVoiceTarget();
      const btn = document.querySelector(`.voice-btn[data-voice-target="${targetId}"]`);
      toggleVoiceInput(targetId, btn);
    }
  });
}

/* ==================== UNIVERSAL HARNESS ONBOARDING WIZARD ==================== */
const ONBOARDING_STORAGE_KEY = 'weavedesk_onboarding_done_v1';
const CUSTOM_CLI_TEMPLATES = [
  { id: 'qwen', label: 'Qwen Code (qwen)', command: 'qwen', args: ['-p', '{prompt}'] },
  { id: 'goose', label: 'Goose (goose)', command: 'goose', args: ['run', '-t', '{prompt}'] },
  { id: 'cline', label: 'Cline CLI (cline)', command: 'cline', args: ['{prompt}'] },
  { id: 'generic', label: '通用 stdin CLI', command: '', args: [] },
];

const onbState = {
  step: 1,
  selectedId: '',
  autoChecked: false,
};

function _onbCatalog() {
  return Array.isArray(state.agentCatalog) ? state.agentCatalog : [];
}

function _onbAgentById(id) {
  const list = _onbCatalog();
  return list.find((a) => a.id === id) || list[0] || null;
}

function _onbStatusMeta(agent) {
  if (agent.can_execute) return { cls: 'is-ready', text: '● 已就绪' };
  if (agent.installed || agent.ready) return { cls: 'is-pending', text: '● 已安装 · 待登录' };
  return { cls: 'is-missing', text: '○ 未安装' };
}

function _onbPickInitialAgent() {
  const list = _onbCatalog();
  if (!list.length) return 'DSH';
  const cur = list.find((a) => a.id === onbState.selectedId);
  if (cur) return cur.id;
  const ready = list.find((a) => a.can_execute);
  if (ready) return ready.id;
  const installed = list.find((a) => a.installed);
  if (installed) return installed.id;
  return list[0].id;
}

function setOnboardingStep(step) {
  onbState.step = step;
  for (const s of [1, 2, 3]) {
    const el = $(`onb-stage-${s}`);
    if (el) el.classList.toggle('hidden', s !== step);
  }
  document.querySelectorAll('#onb-stepper .onb-step').forEach((btn) => {
    const n = Number(btn.dataset.onbStep || 0);
    btn.classList.toggle('active', n === step);
    btn.classList.toggle('done', n < step);
  });
  if (step === 1) renderOnboardingStep1();
  if (step === 2) renderOnboardingStep2();
  if (step === 3) renderOnboardingStep3();
}

function renderOnboardingStep1() {
  const list = _onbCatalog();
  onbState.selectedId = _onbPickInitialAgent();
  const readyCnt = list.filter((a) => a.can_execute).length;
  const installedCnt = list.filter((a) => a.installed && !a.can_execute).length;
  const summaryEl = $('onb-scan-summary');
  if (summaryEl) {
    summaryEl.textContent =
      readyCnt > 0
        ? `已扫描本机 ${list.length} 个通道：${readyCnt} 个已就绪${installedCnt ? `，${installedCnt} 个已安装待登录` : ''}。点击任意一个即可查看或配置接入：`
        : `已扫描本机 ${list.length} 个通道：当前暂无已就绪引擎${installedCnt ? `（${installedCnt} 个已安装待登录）` : ''}。点选你手上的任意一个，下一步一键点亮：`;
  }

  const groups = [
    { title: '本地 Agent Harness（CLI）', items: list.filter((a) => (a.category || 'cli') === 'cli') },
    { title: '零费用本机模型', items: list.filter((a) => a.category === 'local') },
    { title: '云端 API（零安装，填 Key 即用）', items: list.filter((a) => a.category === 'api') },
  ].filter((g) => g.items.length > 0);

  const container = $('onb-cards-container');
  if (!container) return;
  container.innerHTML = groups
    .map(
      (g) => `
      <div>
        <div class="onb-group-title">${escapeHtml(g.title)}</div>
        <div class="onb-grid">
          ${g.items
            .map((a) => {
              const st = _onbStatusMeta(a);
              const sel = a.id === onbState.selectedId ? 'is-selected' : '';
              return `
                <button type="button" class="onb-card ${sel}" data-onb-agent="${escapeHtml(a.id)}">
                  <div class="onb-card-head">
                    <span class="onb-card-name">${escapeHtml(a.name || a.id)}</span>
                    <span class="onb-pill ${st.cls}">${st.text}</span>
                  </div>
                  <div class="onb-card-desc">${escapeHtml(a.tagline || a.detail || '')}</div>
                </button>`;
            })
            .join('')}
        </div>
      </div>`
    )
    .join('');

  container.querySelectorAll('.onb-card').forEach((card) => {
    card.addEventListener('click', () => {
      onbState.selectedId = card.dataset.onbAgent || onbState.selectedId;
      container.querySelectorAll('.onb-card').forEach((c) => {
        c.classList.toggle('is-selected', c.dataset.onbAgent === onbState.selectedId);
      });
    });
    card.addEventListener('dblclick', () => {
      onbState.selectedId = card.dataset.onbAgent || onbState.selectedId;
      setOnboardingStep(2);
    });
  });
}

function _onbSetMsg(elId, text, cls = '') {
  const el = $(elId);
  if (!el) return;
  el.textContent = text || '';
  el.className = `harness-test-msg ${cls}`.trim();
}

function _onbSyncCatalog(catalog, harnessCfg) {
  if (Array.isArray(catalog) && catalog.length) {
    state.agentCatalog = catalog;
    if (state.homeData?.system) {
      state.homeData.system.agent_catalog = catalog;
      state.homeData.system.agents = catalog;
      renderSettingsInfo(state.homeData.system);
    }
    if (state.projectData) {
      state.projectData.agent_catalog = catalog;
      renderEngineSelectors(state.projectData.project, catalog);
    }
  }
  if (harnessCfg) {
    renderHarnessSettings(harnessCfg);
  }
}

function renderOnboardingStep2() {
  const agent = _onbAgentById(onbState.selectedId);
  const panel = $('onb-step2-panel');
  if (!agent || !panel) return;
  _onbSetMsg('onb-step2-msg', '');
  const st = _onbStatusMeta(agent);
  const cfg = state.harnessConfig || {};

  if ((agent.category || 'cli') === 'cli') {
    const cliKey = agent.cli_key || 'dsh';
    const cliEntry = (cfg.cli && cfg.cli[cliKey]) || {};
    const cmdVal = cliEntry.command || agent.resolved_path || '';
    const argsVal = Array.isArray(cliEntry.args) ? cliEntry.args.join(' ') : '';
    const agyPolicy = cliEntry.approval_policy || 'auto_read';

    const installBtnHtml = agent.can_install
      ? `<button type="button" id="btn-onb-install" class="chip-btn chip-accent">${agent.installed ? '已检测到 · 重新配置' : `一键安装 ${escapeHtml(agent.name)}`}</button>`
      : '';
    const loginBoxHtml = agent.can_login
      ? `
        <div class="onb-action-box">
          <div class="onb-action-head">
            <span class="onb-action-title">第二步 · 完成一次账号登录授权</span>
            <button type="button" id="btn-onb-login" class="chip-btn chip-accent">打开终端一键登录</button>
          </div>
          <div class="setting-desc">${escapeHtml(agent.login_hint || '弹出本机终端完成首次登录后回到织台点击测通即可。')}</div>
        </div>`
      : '';
    const policyBoxHtml =
      cliKey === 'antigravity'
        ? `
          <label class="field">
            <span>权限审核策略（推荐默认，像 Antigravity 本体一样只读自动放行）</span>
            <select id="onb-agy-policy">
              <option value="auto_read" ${agyPolicy === 'auto_read' ? 'selected' : ''}>智能审核（推荐：只读自动放行，动本地文件需确认）</option>
              <option value="manual" ${agyPolicy === 'manual' ? 'selected' : ''}>全部手动审核（每次工具调用均弹窗确认）</option>
              <option value="auto_all" ${agyPolicy === 'auto_all' ? 'selected' : ''}>全自动放行（无人值守）</option>
            </select>
          </label>`
        : '';
    const customBoxHtml =
      cliKey === 'custom'
        ? `
          <div class="onb-template-chips">
            <span class="setting-desc">快捷模板：</span>
            ${CUSTOM_CLI_TEMPLATES.map((t) => `<button type="button" class="chip-btn onb-tpl-btn" data-tpl-id="${t.id}">${escapeHtml(t.label)}</button>`).join('')}
          </div>
          <label class="field">
            <span>参数模板（支持 {prompt} / {model} / {workspace}，留空则通过 stdin 传提问）</span>
            <input id="onb-cli-args" type="text" value="${escapeHtml(argsVal)}" placeholder="例如：-p {prompt}" />
          </label>`
        : '';

    panel.innerHTML = `
      <div class="onb-banner">
        <div>
          <strong>${escapeHtml(agent.name || agent.id)}</strong>
          <div class="setting-desc">${escapeHtml(agent.detail || agent.tagline || '')}</div>
        </div>
        <span class="onb-pill ${st.cls}">${st.text}</span>
      </div>

      <div class="onb-action-box">
        <div class="onb-action-head">
          <span class="onb-action-title">第一步 · 确认本机已安装命令行</span>
          ${installBtnHtml}
        </div>
        <div class="setting-desc">${escapeHtml(agent.install_hint || '')}</div>
        <label class="field">
          <span>可执行文件路径（留空自动探测）</span>
          <input id="onb-cli-cmd" type="text" value="${escapeHtml(cmdVal)}" placeholder="留空自动探测本机路径，或粘贴完整可执行文件路径" />
        </label>
        ${customBoxHtml}
        ${policyBoxHtml}
      </div>

      ${loginBoxHtml}

      <div class="onb-action-box">
        <div class="onb-action-head">
          <span class="onb-action-title">${agent.can_login ? '第三步' : '第二步'} · 保存配置并测通</span>
          <button type="button" id="btn-onb-test" class="btn-primary">保存并测通此 Harness</button>
        </div>
        <div class="setting-desc">点击后将保存路径/策略并立即检测该 Harness 是否可正常响应。</div>
      </div>`;

    panel.querySelectorAll('.onb-tpl-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tpl = CUSTOM_CLI_TEMPLATES.find((t) => t.id === btn.dataset.tplId);
        if (!tpl) return;
        if ($('onb-cli-cmd')) $('onb-cli-cmd').value = tpl.command;
        if ($('onb-cli-args')) $('onb-cli-args').value = tpl.args.join(' ');
      });
    });

    const installBtn = $('btn-onb-install');
    if (installBtn) {
      installBtn.addEventListener('click', async () => {
        installBtn.disabled = true;
        _onbSetMsg('onb-step2-msg', `正在一键安装/配置 ${agent.name}（请稍候，最长可能需要 1~2 分钟）…`);
        try {
          const res = await apiSend('POST', '/api/harness/install-cli', { agent: cliKey, open_login: false });
          _onbSyncCatalog(res.agent_catalog, res.config);
          renderOnboardingStep2();
          _onbSetMsg('onb-step2-msg', `✓ ${res.message || '安装配置成功'}`, 'is-ok');
        } catch (err) {
          _onbSetMsg('onb-step2-msg', `安装提示：${err.message}`, 'is-err');
        } finally {
          installBtn.disabled = false;
        }
      });
    }

    const loginBtn = $('btn-onb-login');
    if (loginBtn) {
      loginBtn.addEventListener('click', async () => {
        loginBtn.disabled = true;
        _onbSetMsg('onb-step2-msg', `正在打开 ${agent.name} 登录终端…`);
        try {
          const cmd = ($('onb-cli-cmd')?.value || '').trim();
          if (cmd) {
            await apiSend('POST', '/api/harness/config', { cli: { [cliKey]: { command: cmd } } });
          }
          const res = await apiSend('POST', '/api/harness/open-cli-login', { agent: cliKey });
          _onbSetMsg('onb-step2-msg', `✓ ${res.message || '已打开终端，完成登录后点击下方测通'}`, 'is-ok');
        } catch (err) {
          _onbSetMsg('onb-step2-msg', `打开登录终端失败：${err.message}`, 'is-err');
        } finally {
          loginBtn.disabled = false;
        }
      });
    }

    const testBtn = $('btn-onb-test');
    if (testBtn) {
      testBtn.addEventListener('click', async () => {
        testBtn.disabled = true;
        _onbSetMsg('onb-step2-msg', `正在保存并探测 ${agent.name}…`);
        try {
          const patchEntry = { command: ($('onb-cli-cmd')?.value || '').trim() };
          if (cliKey === 'custom' && $('onb-cli-args')) {
            patchEntry.args = ($('onb-cli-args').value || '').trim();
          }
          if (cliKey === 'antigravity' && $('onb-agy-policy')) {
            patchEntry.approval_policy = $('onb-agy-policy').value || 'auto_read';
          }
          const saved = await apiSend('POST', '/api/harness/config', { cli: { [cliKey]: patchEntry } });
          _onbSyncCatalog(saved.agent_catalog, saved.harness);
          const tested = await apiSend('POST', '/api/harness/test', { provider: cliKey });
          _onbSyncCatalog(tested.agent_catalog, saved.harness);
          renderOnboardingStep2();
          _onbSetMsg(
            'onb-step2-msg',
            `${tested.ok ? '✓ 已就绪 · ' : '⚠ 尚未就绪 · '}${tested.detail || ''}`,
            tested.ok ? 'is-ok' : 'is-err'
          );
        } catch (err) {
          _onbSetMsg('onb-step2-msg', `探测失败：${err.message}`, 'is-err');
        } finally {
          testBtn.disabled = false;
        }
      });
    }
    return;
  }

  if (agent.id === 'Ollama') {
    const ol = cfg.ollama || {};
    panel.innerHTML = `
      <div class="onb-banner">
        <div>
          <strong>Ollama 本地模型（零费用离线）</strong>
          <div class="setting-desc">${escapeHtml(agent.detail || '')}</div>
        </div>
        <span class="onb-pill ${st.cls}">${st.text}</span>
      </div>
      <div class="onb-action-box">
        <div class="setting-desc">${escapeHtml(agent.install_hint || '')}</div>
        <div class="field-row">
          <label class="field">
            <span>Ollama 服务地址</span>
            <input id="onb-ollama-url" type="text" value="${escapeHtml(ol.base_url || 'http://127.0.0.1:11434')}" />
          </label>
          <label class="field">
            <span>默认模型</span>
            <input id="onb-ollama-model" type="text" value="${escapeHtml(ol.default_model || agent.detected_model || 'qwen2.5:1.5b')}" />
          </label>
        </div>
        <div>
          <button type="button" id="btn-onb-test-ollama" class="btn-primary">保存并探测本机模型</button>
        </div>
      </div>`;
    const btn = $('btn-onb-test-ollama');
    if (btn) {
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        _onbSetMsg('onb-step2-msg', '正在连接本机 Ollama…');
        try {
          const saved = await apiSend('POST', '/api/harness/config', {
            ollama: {
              base_url: ($('onb-ollama-url')?.value || '').trim(),
              default_model: ($('onb-ollama-model')?.value || '').trim(),
            },
          });
          const tested = await apiSend('POST', '/api/harness/test', { provider: 'ollama' });
          _onbSyncCatalog(tested.agent_catalog || saved.agent_catalog, saved.harness);
          renderOnboardingStep2();
          _onbSetMsg('onb-step2-msg', `${tested.ok ? '✓ ' : '⚠ '}${tested.detail || ''}`, tested.ok ? 'is-ok' : 'is-err');
        } catch (err) {
          _onbSetMsg('onb-step2-msg', `连接失败：${err.message}`, 'is-err');
        } finally {
          btn.disabled = false;
        }
      });
    }
    return;
  }

  // OpenAI-API (9 mainstream presets + custom)
  const oa = cfg.openai_compat || {};
  const presets = cfg.presets || {};
  const presetKeys = Object.keys(presets).length
    ? Object.keys(presets)
    : ['deepseek', 'moonshot', 'zhipu', 'qwen', 'siliconflow', 'openai', 'gemini', 'openrouter', 'custom'];
  const curPreset = oa.preset || 'deepseek';
  panel.innerHTML = `
    <div class="onb-banner">
      <div>
        <strong>云端兼容 API（零安装，填 Key 即用）</strong>
        <div class="setting-desc">${escapeHtml(agent.detail || '')}</div>
      </div>
      <span class="onb-pill ${st.cls}">${st.text}</span>
    </div>
    <div class="onb-action-box">
      <div class="field-row">
        <label class="field">
          <span>选择服务商预设（覆盖主流厂商）</span>
          <select id="onb-oa-preset">
            ${presetKeys
              .map((k) => `<option value="${escapeHtml(k)}" ${k === curPreset ? 'selected' : ''}>${escapeHtml(presets[k]?.label || k)}</option>`)
              .join('')}
          </select>
        </label>
        <label class="field">
          <span>默认模型</span>
          <input id="onb-oa-model" type="text" value="${escapeHtml(oa.default_model || 'deepseek-chat')}" />
        </label>
      </div>
      <label class="field">
        <span>API Base URL</span>
        <input id="onb-oa-url" type="text" value="${escapeHtml(oa.base_url || 'https://api.deepseek.com/v1')}" />
      </label>
      <label class="field">
        <span>API Key（仅保存在本机 .local-memory，永不上传）</span>
        <input id="onb-oa-key" type="password" autocomplete="off" placeholder="${oa.has_api_key ? `已保存（${oa.api_key_preview}），留空保持不变` : '粘贴你的 API Key（如 sk-...）'}" />
      </label>
      <div>
        <button type="button" id="btn-onb-test-oa" class="btn-primary">保存并测通 API</button>
      </div>
    </div>`;

  const presetSel = $('onb-oa-preset');
  if (presetSel) {
    presetSel.addEventListener('change', () => {
      const p = presets[presetSel.value];
      if (!p) return;
      if ($('onb-oa-url')) $('onb-oa-url').value = p.base_url || '';
      if ($('onb-oa-model')) $('onb-oa-model').value = p.default_model || '';
    });
  }
  const btnOa = $('btn-onb-test-oa');
  if (btnOa) {
    btnOa.addEventListener('click', async () => {
      btnOa.disabled = true;
      _onbSetMsg('onb-step2-msg', '正在保存并测试 API 连通性…');
      try {
        const oaPatch = {
          preset: $('onb-oa-preset')?.value || 'deepseek',
          base_url: ($('onb-oa-url')?.value || '').trim(),
          default_model: ($('onb-oa-model')?.value || '').trim(),
        };
        const rawKey = ($('onb-oa-key')?.value || '').trim();
        if (rawKey) oaPatch.api_key = rawKey;
        const saved = await apiSend('POST', '/api/harness/config', { openai_compat: oaPatch });
        const tested = await apiSend('POST', '/api/harness/test', { provider: 'openai_compat' });
        _onbSyncCatalog(tested.agent_catalog || saved.agent_catalog, saved.harness);
        renderOnboardingStep2();
        _onbSetMsg('onb-step2-msg', `${tested.ok ? '✓ ' : '⚠ '}${tested.detail || ''}`, tested.ok ? 'is-ok' : 'is-err');
      } catch (err) {
        _onbSetMsg('onb-step2-msg', `测试失败：${err.message}`, 'is-err');
      } finally {
        btnOa.disabled = false;
      }
    });
  }
}

function modelEfforts(agent, model, preferred) {
  const perModel = agent.model_efforts?.[model];
  const effortOptions = agent.supports_effort
    ? (Array.isArray(perModel) ? perModel : (agent.efforts || []))
    : [];
  const selectedEffort = [preferred, agent.default_efforts?.[model], agent.default_effort,
    agent.detected_effort, effortOptions[0]].find(level => effortOptions.includes(level));
  return { effortOptions, selectedEffort };
}

function renderOnboardingStep3() {
  const agent = _onbAgentById(onbState.selectedId);
  const panel = $('onb-step3-panel');
  if (!agent || !panel) return;
  _onbSetMsg('onb-step3-msg', '');
  const st = _onbStatusMeta(agent);
  const models = Array.isArray(agent.models) && agent.models.length ? agent.models : [agent.detected_model || 'default'];
  const supportsHooks = ['Antigravity', 'Codex', 'DSH'].includes(agent.id);
  const defaultProj = state.view === 'project' ? state.projectData?.project : state.homeData?.projects?.[0];
  onbState.targetProjectId = defaultProj?.id;

  panel.innerHTML = `
    <div class="onb-banner">
      <div>
        <strong>已选择主力引擎：${escapeHtml(agent.name || agent.id)}</strong>
        <div class="setting-desc">${escapeHtml(agent.detail || '')}</div>
      </div>
      <span class="onb-pill ${st.cls}">${st.text}</span>
    </div>
    <div class="onb-action-box">
      <label class="field">
        <span>默认模型</span>
        <select id="onb-final-model">
          ${models.map((m) => `<option value="${escapeHtml(m)}">${escapeHtml((agent.model_labels && agent.model_labels[m]) ? `${agent.model_labels[m]} (${m})` : m)}</option>`).join('')}
        </select>
      </label>
      ${
        defaultProj
          ? `<label class="onb-check-row">
              <input id="onb-apply-default" type="checkbox" checked />
              <span>将 <strong>${escapeHtml(agent.name || agent.id)}</strong> 设为项目「${escapeHtml(defaultProj.name)}」的默认对话引擎</span>
            </label>`
          : ''
      }
      ${
        defaultProj && supportsHooks
          ? `<label class="onb-check-row">
              <input id="onb-install-hooks" type="checkbox" />
              <span>为「${escapeHtml(defaultProj.name)}」安装跨端记忆钩子（可选，需本机 Python 3，织台内对话可直接使用记忆）</span>
            </label>`
          : ''
      }
    </div>`;
}

async function openOnboardingModal(initialStep = 1) {
  openModal('modal-onboarding');
  try {
    const res = await apiGet('/api/harness/config');
    if (res.harness) renderHarnessSettings(res.harness);
    if (res.agent_catalog) _onbSyncCatalog(res.agent_catalog, res.harness);
  } catch {
    // Use cached catalog if offline
  }
  setOnboardingStep(initialStep);
}

function maybeAutoOpenOnboarding(homeData) {
  if (onbState.autoChecked) return;
  onbState.autoChecked = true;
  if (localStorage.getItem(ONBOARDING_STORAGE_KEY) === '1') return;
  const catalog = homeData?.system?.agent_catalog || homeData?.system?.agents || [];
  if (catalog.length > 0 && !catalog.some((a) => a.can_execute)) {
    openOnboardingModal(1);
  }
}

function wireOnboardingEvents() {
  const openBtn = $('btn-open-onboarding');
  if (openBtn) openBtn.addEventListener('click', () => openOnboardingModal(1));
  const settingsBtn = $('btn-settings-onboarding');
  if (settingsBtn) {
    settingsBtn.addEventListener('click', () => {
      closeModal('modal-settings');
      openOnboardingModal(1);
    });
  }
  document.querySelectorAll('#onb-stepper .onb-step').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = Number(btn.dataset.onbStep || 1);
      if (target >= 1 && target <= 3) setOnboardingStep(target);
    });
  });

  const rescanBtn = $('btn-onb-rescan');
  if (rescanBtn) {
    rescanBtn.addEventListener('click', async () => {
      rescanBtn.disabled = true;
      rescanBtn.textContent = '扫描中…';
      try {
        const res = await apiSend('POST', '/api/harness/test', { provider: 'all' });
        _onbSyncCatalog(res.agent_catalog, res.harness);
        renderOnboardingStep1();
      } catch (err) {
        const s = $('onb-scan-summary');
        if (s) s.textContent = `扫描失败：${err.message}`;
      } finally {
        rescanBtn.disabled = false;
        rescanBtn.textContent = '重新扫描本机';
      }
    });
  }

  const skipBtn = $('btn-onb-skip');
  if (skipBtn) {
    skipBtn.addEventListener('click', () => {
      localStorage.setItem(ONBOARDING_STORAGE_KEY, '1');
      closeModal('modal-onboarding');
    });
  }
  const to2 = $('btn-onb-to-step2');
  if (to2) to2.addEventListener('click', () => setOnboardingStep(2));
  const back1 = $('btn-onb-back-step1');
  if (back1) back1.addEventListener('click', () => setOnboardingStep(1));
  const to3 = $('btn-onb-to-step3');
  if (to3) to3.addEventListener('click', () => setOnboardingStep(3));
  const back2 = $('btn-onb-back-step2');
  if (back2) back2.addEventListener('click', () => setOnboardingStep(2));

  const finishBtn = $('btn-onb-finish');
  if (finishBtn) {
    finishBtn.addEventListener('click', async () => {
      const agent = _onbAgentById(onbState.selectedId);
      const projectId = onbState.targetProjectId;
      const applyDefault = Boolean($('onb-apply-default')?.checked);
      const installHooks = Boolean($('onb-install-hooks')?.checked);
      const chosenModel = $('onb-final-model')?.value || agent?.detected_model || '';

      finishBtn.disabled = true;
      _onbSetMsg('onb-step3-msg', '正在保存默认配置…');
      try {
        if (projectId && agent && applyDefault) {
          await apiSend('PATCH', `/api/projects/${encodeURIComponent(projectId)}`, {
            active_agent: agent.id,
            active_model: chosenModel,
            reasoning_effort: modelEfforts(agent, chosenModel).selectedEffort || '',
          });
        }
        if (projectId && installHooks) {
          await apiSend('POST', `/api/projects/${encodeURIComponent(projectId)}/install-hooks`, { dry_run: false });
        }
        localStorage.setItem(ONBOARDING_STORAGE_KEY, '1');
        closeModal('modal-onboarding');
        await loadHome();
        if (state.view === 'project' && state.activeProjectId === projectId) {
          await loadProjectDetail();
        }
      } catch (err) {
        _onbSetMsg('onb-step3-msg', `应用配置失败：${err.message}`, 'is-err');
      } finally {
        finishBtn.disabled = false;
      }
    });
  }
}

/* ==================== BOOT ==================== */
async function init() {
  applyTheme(localStorage.getItem('weavedesk_theme') || 'light');
  applyCollapseLayout();
  wireEvents();
  wireOnboardingEvents();
  wireVoiceInputs();
  startIdeaPlaceholderCarousel();
  await loadHome();
  maybeAutoOpenOnboarding(state.homeData);
  document.documentElement.dataset.workspaceReady = 'true';
}

init().catch((err) => {
  console.error(err);
  alert(`加载 WeaveDesk 失败：${err.message}`);
});
