"""Shared V0.5 defaults. Character budgets count Python characters, not tokens."""

VERSION = 'V0.5'
CODEX_RETRIES = (0, 0.12, 0.3, 0.6, 1)
AG_RETRIES = (0, 0.15, 0.35, 0.65)
DSH_RETRIES = (0, 0.15, 0.35, 0.65)

# Client log locations relative to the current account's home directory.
CODEX_SESSIONS = ('.codex', 'sessions')
AG_HOME = '.gemini'
AG_CLIENTS = ('antigravity', 'antigravity-ide', 'antigravity-cli')
AG_LOG_DIR = ('.system_generated', 'logs')
AG_TRANSCRIPT = 'transcript.jsonl'
AG_FULL_TRANSCRIPT = 'transcript_full.jsonl'
DSH_HOME = '.dsh'
DSH_SESSIONS = ('sessions',)

# Index and candidate selection
PERIOD_SECONDS = 1800
PERIOD_TURNS = 4
MIN_TERM = 2
TF_CAP = 6
MIN_DOC = 20
DEFAULT_AVG = 200.0
SMALL_CORPUS = 5
IDF_FLOOR = 0.9
COARSE_LIMIT = 100
RECENT_MATCH_LIMIT = 24
MATCH_TERMS = 40
SIBLING_SEEDS = 40
RECENT_LIMIT = 4
RECALL_WEIGHTS = (0.0, 2.0, 1.0, 1.0, 1.0)
UI_WEIGHTS = (0.0, 2.0, 1.0, 1.2, 1.0)

# Ranking and period selection
K1 = 1.2
TF_SCALE = K1 + 1
LENGTH_BASE = 0.45
LENGTH_WEIGHT = 0.55
SPECIFIC_WEIGHT = 1.25
GENERIC_WEIGHT = 0.55
CLUE_BONUS = 0.9
PHRASE_MIN = 4
PHRASE_BONUS = 3.5
WINDOW_WEIGHT = 1.12
MULTI_KEY_MIN = 3
LONG_KEY = 4
SINGLE_IDF_MIN = 1.8
WARM_MIN = 1.35
HOT_MIN = 3.2
HOT_HITS = 2
SINGLE_HOT_MIN = 2.0
SECOND_HOT_MIN = 2.8
HOT_PERIODS = 2
WARM_PERIODS = 2
RANKED_LIMIT = 3
PERIOD_COHERENCE_BONUS = 0.05

# Task-aware dynamic time decay: (time_share alpha in [0, 1], half_life_hours)
# w_time(age_hours) = (1 - alpha) + alpha * (0.5 ** (age_hours / half_life_hours))
TIME_DECAY_ENABLED = True
PRESENT_CUE_PATTERN = r'现在|目前|当前|最新|当下|如今|现行'
PRESENT_TIME_BOOST = (0.88, 12.0)
TASK_TIME_WEIGHTS = {
    '接续': (0.90, 6.0),
    '开发': (0.82, 18.0),
    '设计': (0.78, 24.0),
    '通用': (0.82, 12.0),
    '调试': (0.78, 24.0),
    '概览': (0.60, 48.0),
    '核验': (0.10, 336.0),
    '追溯': (0.00, 720.0),
}

# Automatic minimal-weight recent catalog (V0 index for LLM autonomous readback)
AUTO_RECENT_ENABLED = True
AUTO_RECENT_COUNT = 5
AUTO_RECENT_WINDOW_HOURS = 12.0
AUTO_RECENT_MAX_VIEW = 0
AUTO_RECENT_BUDGET_CHARS = 900
AUTO_RECENT_ORIGIN = '近期目录'
AUTO_RECENT_SKIP_TASKS = ('追溯', '核验')
AUTO_RECENT_PRIORITY = 0.05

# Context and compact previews
CONTEXT_LIMIT = 4500
READBACK_MAX_CALLS = 3
READBACK_FOCUSED_CHARS = 1000
READBACK_ANCHOR_CHARS = 180
READBACK_PAGE_CHARS = 1800
READBACK_TOTAL_CHARS = 6000
READBACK_SEARCH_LIMIT = 5
READBACK_NUM_CTX = 6144
DYNAMIC_CONTEXT_ENABLED = False
SCHEDULER_CANDIDATES = 16
SCHEDULER_MAX_ITEMS = 8
VIEW_LIMITS = (60, 150, 400, 1500)
PATH_EVIDENCE_LIMIT = 3
VALUE_EVIDENCE_PER_TYPE = 2
VALUE_EVIDENCE_CANDIDATES = 6
VALUE_EVIDENCE_CONTEXT = 20
QUESTION_MODEL_ENV = 'MEMORY_QWEN_DECOMPOSE'
QUESTION_MODEL = 'qwen3:4b'
QUESTION_MODEL_TIMEOUT = 12
QUESTION_CANDIDATE_LIMIT = 20
QUESTION_EVIDENCE_LIMIT = 4
PASSAGE_MODEL_ENV = 'MEMORY_PASSAGE_MODEL'
PASSAGE_PORT_ENV = 'MEMORY_PASSAGE_PORT'
PASSAGE_MIN_CHARS = 400
PASSAGE_CHARS = 220
PASSAGE_SUPPLEMENT_CHARS = 120
PASSAGE_SUPPLEMENT_MIN_CHARS = 60
PASSAGE_LIMIT = 24
PASSAGE_TIMEOUT = 2
PASSAGE_MIN_COSINE = 0.45
PASSAGE_MIN_MARGIN = 0.03
# Query cues and answer cues for long passages without useful lexical anchors.
EVIDENCE_CUES = (
    (r'多少|几[个本册次人件台天秒分钟]|上限|限额|容量',
     r'(?:[0-9]+(?:\.[0-9]+)?|[零〇一二两三四五六七八九十百千万]+)\s*(?:册|本|件|个|台|人|次|天|秒|分钟|小时|条|份|公斤|%|％)'),
    (r'为什么|原因|为何', r'因为|由于|原因是|源于|所致'),
    (r'在哪|哪里|位置|何处', r'位于|设在|放在|安置于'),
)
# Target view for the strongest hit and supporting turns.
TASK_VIEWS = {
    '概览': (2, 1), '设计': (3, 2), '开发': (3, 2),
    '调试': (3, 3), '追溯': (3, 3), '核验': (3, 2),
    '接续': (3, 1), '通用': (2, 1),
}
BUDGET_PRESETS = {
    'compact': 1600,
    'standard': 4500,
    'detailed': 8000,
}
BUDGET_PRESET_LABELS = {
    'compact': '省流',
    'standard': '标准',
    'detailed': '详细',
}
DEFAULT_BUDGET_PRESET = 'standard'
DEFAULT_MEMORY_MODE = 'dynamic'
TASK_INTENT_LABELS = {
    '概览': '快速概览',
    '设计': '方案设计',
    '开发': '编码开发',
    '调试': '问题调试',
    '追溯': '历史追溯',
    '核验': '事实核验',
    '接续': '续接上次',
    '通用': '通用检索',
}
VIEW_LEVEL_LABELS = {
    0: '仅目录',
    1: '短摘录',
    2: '核心摘要',
    3: '详细证据',
}
EVIDENCE_TOP_K = 3
EVIDENCE_BADGE_LIMIT = 4
# Desktop recall panel: four priority colors replace emoji markers.
# red > orange > blue > green (green = normal / already read / no action needed).
PRIORITY_LABELS = {
    'red': '最高优先',
    'orange': '重要',
    'blue': '参考',
    'green': '正常 · 已读',
}
VIEW_LEVEL_PRIORITY = {3: 'red', 2: 'orange', 1: 'blue', 0: 'blue'}
TIER_PRIORITY = {'hot': 'red', 'warm': 'orange', 'cold': 'blue', 'seen': 'green'}
# Time-share alpha thresholds (descending) mapped to plain-language strategy labels.
TIME_PROFILE_LABELS = ((0.5, '偏重近期'), (0.15, '兼顾新旧'), (0.0, '新旧平等'))
# View level used when the user pulls a cold candidate or a skipped seen turn back in.
RECALL_PULL_LEVEL = 1
RECALL_CANDIDATE_SAMPLES = 5
RECALL_PULLABLE_REASONS = ('预算不足', '条数上限', '本会话已读，已跳过')
RECALL_SEEN_REASON = '本会话已读，已跳过'
PRIMARY_PROMPT = 800
PRIMARY_ANSWER = 2500
HOT_PROMPT = 500
HOT_ANSWER = 950
ADJACENT_PROMPT = 240
PREVIOUS_ANSWER = 320
WARM_PROMPT = 180
WARM_SUMMARY = 240
WARM_FOLLOWUP = 140
EXCERPT = 360
SEARCH_LIMIT = 10
SEARCH_PROMPT = 100
SEARCH_SUMMARY = 120
TIMELINE_RADIUS = 2
TIMELINE_PROMPT = 160
TIMELINE_ANSWER = 200
QWEN_LIMIT = 160
TAG_HEAD = 600
TAG_ROWS = 4
TAG_SAMPLE = 300

# Message snapshot and Tk theme
CHUNK_STEP = 300
CHUNK_SIZE = 360
CHUNK_NORMALIZER = 180
UI_MATCH_BONUS = 4.0
UI_HOT = 3
UI_LIMIT = 8
FONT = 'PingFang SC'
TITLE_FONT = (FONT, 20, 'bold')
INPUT_FONT = (FONT, 14)
BODY_FONT = (FONT, 13)
MATCH_BG = '#ffedba'
MATCH_FG = '#222222'
GEOMETRY = '1050x720'
MIN_SIZE = (820, 520)
PADDING = 18
HINT_GAP = 5
OPTION_GAP = 6
PANEL_GAP = 9
LIST_WIDTH = 320
TEXT_WIDTH = 50
TEXT_PAD = 12
LINE_GAP = 5

# One-hop evidence and optional, bounded local semantic reranking.
EDGE_LIMIT = 3
ENTITY_LIMIT = 64
BGE_DIR_ENV = 'MEMORY_BGE_DIR'
BGE_MAX_TOKENS = 240
BGE_CANDIDATES = 32
BGE_MIN_COSINE = 0.66
BGE_MIN_MARGIN = 0.08
BGE_MAX_GAP = 0.10
RRF_K = 60

# Optional local Ollama endpoint for offline clue & summary enrichment
OLLAMA_URL = 'http://127.0.0.1:11434/api/generate'
OLLAMA_MODEL = 'qwen2.5:1.5b'
OLLAMA_TIMEOUT = 120
