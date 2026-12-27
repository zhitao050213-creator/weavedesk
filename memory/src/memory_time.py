import re
import config as cfg


RECENT_CUE_RE = re.compile(r'接着|接续|继续|上次|上一步|刚才|交接')
REVERSE_CUE_RE = re.compile(r'上一轮|刚才|你说|反馈|不对|改成|确认|同意|就用|错了')
PRESENT_CUE_RE = re.compile(cfg.PRESENT_CUE_PATTERN)
TASK_PATTERNS = (
    ('核验', re.compile(r'原话|核实|核验|是否同意|确认过|精确参数')),
    ('调试', re.compile(r'调试|报错|排查|故障|异常|失败')),
    ('追溯', re.compile(r'当时|追溯|为什么|来龙去脉|历史|最早|最初|早期|起初')),
    ('接续', RECENT_CUE_RE),
    ('概览', re.compile(r'概览|介绍|概括|总结|全貌')),
    ('开发', re.compile(r'实现|开发|修改|编写|修复')),
    ('设计', re.compile(r'设计|规划|架构')),
)


def detect_task_intent(query: str) -> str:
    q = query or ''
    for name, pattern in TASK_PATTERNS:
        if pattern.search(q):
            return name
    return '通用'


def resolve_time_profile(query: str, task: str = '', *, manual_override: bool = False) -> tuple[float, float]:
    if not cfg.TIME_DECAY_ENABLED:
        return 0.0, 0.0
    effective = task if task in cfg.TASK_TIME_WEIGHTS else detect_task_intent(query)
    alpha, half_life = cfg.TASK_TIME_WEIGHTS.get(effective, (0.68, 42.0))
    if not manual_override and effective not in ('追溯', '核验') and PRESENT_CUE_RE.search(query or ''):
        boost_alpha, boost_hl = cfg.PRESENT_TIME_BOOST
        alpha = max(alpha, boost_alpha)
        half_life = min(half_life, boost_hl) if half_life > 0 else boost_hl
    return float(alpha), float(half_life)


def compute_time_weight(ts: float, anchor_ts: float, alpha: float, half_life_hours: float) -> float:
    if (
        not cfg.TIME_DECAY_ENABLED
        or alpha <= 0.0
        or half_life_hours <= 0.0
        or not ts
        or not anchor_ts
        or ts <= 0.0
        or anchor_ts <= ts
    ):
        return 1.0
    age_hours = (anchor_ts - ts) / 3600.0
    return (1.0 - alpha) + alpha * (0.5 ** (age_hours / half_life_hours))
