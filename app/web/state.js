/* WeaveDesk local workspace */

export const EFFORT_LABELS = { off: '关', low: '低', medium: '中', high: '高', xhigh: '超高', max: '最大' };
export const CUSTOM_MODEL_SENTINEL = '__ADD_CUSTOM_MODEL__';
export const COLLAPSE_STORAGE_KEY = 'weavedesk_collapse_v1';
export const FALLBACK_BUDGET_PRESETS = [
  { id: 'compact', label: '省流' },
  { id: 'standard', label: '标准' },
  { id: 'detailed', label: '详尽' },
];
export const FALLBACK_TASK_INTENTS = [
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

export const STARTER_TEMPLATES = [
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

export const state = {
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
  composerDrafts: {},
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
