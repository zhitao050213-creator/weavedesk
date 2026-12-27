import collections
import datetime as dt
import re
import config as cfg


MARK = '【本地记忆·历史摘录】'

OPT_OUT_RE = re.compile(r'不带记忆')
INTERNAL_WRAPPER_RE = re.compile(
    r'^\s*(?:<environment_context>|<codex_delegation>|<realtime_delegation>)',
    re.I,
)

# High-confidence credential & inline privacy patterns redacted in-place instead of dropping normal technical discussions.
REDACT_PATTERNS = [
    (
        re.compile(r'(?is)<private>[\s\S]*?</private>'),
        '[已隐藏私密]',
    ),
    (
        re.compile(r'【私密】[\s\S]*?【/私密】'),
        '[已隐藏私密]',
    ),
    (
        re.compile(
            r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----'
        ),
        '[已脱敏私钥]',
    ),
    (
        re.compile(
            r'\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,})\b'
        ),
        '[已脱敏密钥]',
    ),
    (
        re.compile(r'(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]{16,}'),
        r'\1[已脱敏]',
    ),
    (
        re.compile(
            r'(?i)([?&](?:token|access_token|key|api_key|apikey|secret|password|passwd|auth|signature|sig|cookie|session)=)[^&\s"\'<>]+'
        ),
        r'\1[已脱敏]',
    ),
    (
        re.compile(
            r'(?i)((?:password|passwd|api[_-]?key|secret|access[_-]?token|cookie)\s*[:=]\s*["\']?)[^\s"\'`,;]{8,}'
        ),
        r'\1[已脱敏]',
    ),
]

TEST_MARKERS = (
    '仅用于虚构跨端接续测试',
    '虚构保存检查',
    'SMOKE_TEST_ONLY',
)

BOOTSTRAP_MARKERS = (
    '按原有八窗分工恢复的独立分窗',
    '本次仅做窗口迁移恢复与上下文对齐',
)

WINDOW_PATTERNS = [
    ('00主窗', re.compile(r'「00｜|#\s*00｜|作为项目的主窗口|00\s*主窗口|00｜主窗口')),
    ('01产品', re.compile(r'「01｜|##?\s*01｜|01｜产品')),
    ('02架构', re.compile(r'「02｜|##?\s*02｜|02｜系统架构')),
    ('03记忆', re.compile(r'「03｜|##?\s*03｜|03｜上下文与记忆')),
    ('04调度', re.compile(r'「04｜|##?\s*04｜|04｜Multi-Agent')),
    ('05论文', re.compile(r'「05｜|##?\s*05｜|05｜毕业论文')),
    ('06工程', re.compile(r'「06｜|##?\s*06｜|06｜工程开发')),
    ('07学习', re.compile(r'「07｜|##?\s*07｜|07｜软件开发学习')),
]
_KNOWN_WINDOW_TAGS = frozenset(tag for tag, _ in WINDOW_PATTERNS)
EXPLICIT_WINDOW_TAG_RE = re.compile(r'^\s*\[([^\[\]\r\n｜|·：:()（）]{1,24})\](?!\()(?:\s+|$)')
_NON_WINDOW_TAGS = frozenset({'已脱敏', '已隐藏私密', '已脱敏密钥', '已脱敏私钥', 'x', 'X'})

# Synonym & voice-dictation typo normalization (applied ONLY to indexing & query terms).
NORM_PAIRS = [
    ('热温冷', '热记忆'),
    ('冷温热', '热记忆'),
    ('热机', '热记忆'),
    ('热季', '热记忆'),
    ('温机', '温记忆'),
    ('温季', '温记忆'),
    ('冷机', '冷记忆'),
    ('冷季', '冷记忆'),
    ('antiquity', 'antigravity'),
    ('gitclone', 'git clone'),
    ('拉去', '拉取'),
    ('近义词', '同义词'),
    ('同义字', '同义词'),
    ('语意', '语义'),
    ('向量模型', '语义模型'),
    ('本地小模型', '本地模型'),
    ('费用', '成本'),
    ('花费', '成本'),
    ('开销', '消耗'),
    ('历史记录', '对话记录'),
    ('聊天记录', '对话记录'),
]

STOP_TERMS = set(
    (
        '帮我 这个 那个 一下 怎么 可以 能否 如何 我们 之前 继续 现在 什么 需要 上次 一个 进行 能不 不能 '
        '就是 不是 然后 有没 没有 我的 你的 你能 就用 你就 目前 自己 这样 提供 你说 你要 问题 一些 时候 '
        '关于 是否 方面 不要 还有 还是 这些 能够 第一 一步 第二 二步 第三 三步 先做 就按 好的 可以吗 '
        '请问 告诉 一下吧 看看 做吧 怎么改 应该 怎样 如果 已经 正在 这里 那里 东西 事情 办法 地方 '
        '现在用 这套 那个词 一下我 给我 帮我把 把它 让他 让我 接着 接续 上一步 刚才 交接 '
        '着上 次继 续做 按这 个方 案改 就这 照这 按此 改吧 做完 开始 '
        '你认 认为 你觉 觉得 才能 方式'
    ).split()
)

# Pure Chinese grammatical particles that should never form high-IDF boundary bigrams (e.g. "的思", "前的", "着之").
STOP_PARTICLE_CHARS = set('的了着吗呢吧啊哦呀嘛么')

WEAK_GENERIC_TERMS = set(
    '方案 项目 平台 窗口 记忆 系统 对话 记录 文件 目录 模型 测试 工具 功能 任务 进度 内容 流程'.split()
)


def is_opt_out(prompt: str) -> bool:
    return bool(prompt and OPT_OUT_RE.search(prompt))


def is_internal_payload(text: str) -> bool:
    return bool(text and INTERNAL_WRAPPER_RE.search(text))


def redact(text: str) -> str:
    if not text:
        return ''
    out = text
    for pat, repl in REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def normalize_text(text: str) -> str:
    s = (text or '').lower()
    for src, dst in NORM_PAIRS:
        s = s.replace(src, dst)
    return s


def extract_terms(text: str, drop_stop: bool = False) -> collections.Counter:
    c = collections.Counter()
    for word in re.findall(r'[一-鿿]+|[a-z0-9]+', normalize_text(text)):
        if word.isascii():
            if len(word) >= cfg.MIN_TERM and (not drop_stop or word not in STOP_TERMS):
                c[word] += 1
        elif len(word) == 1:
            if not drop_stop:
                c[word] += 1
        else:
            for i in range(len(word) - 1):
                bg = word[i : i + 2]
                if not drop_stop or (
                    bg not in STOP_TERMS
                    and bg[0] not in STOP_PARTICLE_CHARS
                    and bg[1] not in STOP_PARTICLE_CHARS
                ):
                    c[bg] += 1
    return c


def clean_qwen_text(text: str, max_len: int = cfg.QWEN_LIMIT) -> str:
    """Clean repetition loops and prompt-echo artifacts from small local models."""
    if not text:
        return ''
    lines = []
    for line in text.strip().splitlines():
        s = line.strip()
        if not s:
            continue
        if re.search(r'(?:^\*\*任务\*\*|^任务[：:]|压缩问答为\d+字|只输出摘要|不要回答)', s):
            continue
        lines.append(s)
    cleaned = ' '.join(lines)
    parts = re.split(r'([，,、；;])', cleaned)
    seen = set()
    out_parts = []
    i = 0
    while i < len(parts):
        seg = parts[i].strip()
        sep = parts[i + 1] if i + 1 < len(parts) else ''
        if seg:
            key = seg.lower()
            if key not in seen:
                seen.add(key)
                out_parts.append(seg + sep)
        i += 2
    return ''.join(out_parts).strip('，,、；; ')[:max_len].strip()


def infer_window_tag(rows: dict, session_id: str = '') -> str:
    ordered = sorted(rows.items(), key=lambda kv: kv[1][0])
    sid = (session_id or '').strip()
    for _, (_, r, b) in ordered[:cfg.TAG_ROWS]:
        if r != '用户':
            continue
        m = EXPLICIT_WINDOW_TAG_RE.match((b or '')[:cfg.TAG_HEAD])
        if m:
            cand = m.group(1).strip()
            if cand and cand not in _NON_WINDOW_TAGS and (
                sid.startswith('wd-')
                or cand in _KNOWN_WINDOW_TAGS
                or bool(re.match(r'^\d{2}\S', cand))
            ):
                return cand
        break
    head_text = '\n'.join(b[:cfg.TAG_HEAD] for _, (_, r, b) in ordered[:cfg.TAG_ROWS] if r != '进度')
    best = None
    for tag, pat in WINDOW_PATTERNS:
        m = pat.search(head_text)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), tag)
    if best:
        return best[1]
    for _, (_, r, b) in ordered:
        if r == '进度':
            continue
        for tag, pat in WINDOW_PATTERNS:
            if pat.search(b[:cfg.TAG_SAMPLE]):
                return tag
    return '通用'


def classify_turn(prompt_raw: str, answer_raw: str) -> str:
    p = (prompt_raw or '').strip()
    a = (answer_raw or '').strip()
    if is_internal_payload(p) or is_internal_payload(a):
        return 'system'
    if any(m in p for m in TEST_MARKERS):
        return 'test'
    if all(m in p for m in BOOTSTRAP_MARKERS):
        return 'bootstrap'
    if not a:
        return 'system'
    return 'normal'


def parse_timestamp(ts: str) -> float:
    if not ts:
        return 0.0
    try:
        return dt.datetime.fromisoformat(ts.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0.0


def to_fts_tokens(text: str) -> str:
    """Pre-tokenize Chinese bigrams & ASCII words with capped term frequency for SQLite FTS5 unicode61."""
    tc = extract_terms(text, drop_stop=True)
    tokens = []
    for term, cnt in tc.items():
        if len(term) >= cfg.MIN_TERM:
            tokens.extend([term] * min(cfg.TF_CAP, cnt))
    return ' '.join(tokens)


def _quote_fts_term(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'
