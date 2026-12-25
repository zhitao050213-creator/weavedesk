"""On-demand views over redacted turns. V4 uses store.get_entry(uid, raw_dir)."""
import json
import re
from bisect import bisect_left
from dataclasses import dataclass

import config as cfg
import semantic
import store

_PATH_QUERY = re.compile(r'文件|源码|脚本|路径|目录|\.[a-zA-Z][a-zA-Z0-9]{0,7}\b')
_VERIFY_QUERY = re.compile(r'核对|核实|核验')
_FILE_PATH = re.compile(
    r'(?<![\w./\\:-])(?:file:///[A-Za-z]:[/\\]|/?[A-Za-z]:[/\\]|[/\\])?'
    r'(?:[\w.@+~-]+[/\\])+[\w.@+~-]+\.[A-Za-z][A-Za-z0-9]{0,9}\b'
    r'(?::\d+(?::\d+)?|#L\d+(?:-L\d+)?)?'
)


@dataclass
class View:
    level: int
    entry: tuple
    cost: int
    coverage: set


def _focus(answer, prompt, keys):
    """Find a dense cluster of distinct query terms, favoring new detail."""
    text = store.normalize_text(answer)
    topic = store.normalize_text(prompt)
    matches = [(text.find(key), key) for key in keys]
    positions = sorted(pos for pos, key in matches if pos >= 0 and key not in topic)
    if not positions:
        # A topic appearing only inside the document is itself a useful anchor.
        positions = sorted(pos for pos, _ in matches if pos >= cfg.VIEW_LIMITS[0])
        if not positions:
            return None
    radius = cfg.VIEW_LIMITS[0] // 2

    def density(pos):
        left = bisect_left(positions, pos - radius)
        right = bisect_left(positions, pos + radius)
        return right - left

    return max(positions, key=density)


def _excerpt(text, focus, limit):
    if len(text) <= limit:
        return text
    if focus is None:
        # Only topic words matched. Preserve both the opening and conclusion.
        head = limit // 2
        return text[:head] + '…' + text[-(limit - head):]
    start = max(0, min(focus - limit // 3, len(text) - limit))
    end = start + limit
    return ('…' if start else '') + text[start:end] + ('…' if end < len(text) else '')


def _fallback_focus(answer, query):
    """Use answer-type cues across the full text when lexical anchoring fails."""
    patterns = [pattern for intent, pattern in cfg.EVIDENCE_CUES if re.search(intent, query)]
    if not patterns:
        return None
    matches = {}
    for sentence in re.finditer(r'[^。！？；\n]+', answer):
        content = sentence.group().strip()
        cues = [hit for pattern in patterns if (hit := re.search(pattern, sentence.group()))]
        if cues:
            if content in matches:
                matches[content] = None  # Repeated boilerplate provides weak evidence.
            else:
                matches[content] = (len(cues), sentence.start() + cues[0].start())
    candidates = [match for match in matches.values() if match is not None]
    if not candidates:
        return None
    candidates.sort(reverse=True)
    if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
        return None  # Competing spans still require the original.
    return candidates[0][1]


def _answer_part(answer, focus, limit, keys, summary):
    detail = _excerpt(answer, focus, limit)
    if summary and len(answer) > limit:
        preview = _excerpt(store.redact(summary), 0, limit)
        normalized = store.normalize_text(preview)
        evidence = store.normalize_text(detail)
        if all(key in normalized for key in keys if key in evidence):
            return ['派生摘要', preview]
    return ['AI 回复摘录', detail]


def _file_evidence(answer, query):
    """Rank verbatim paths using path terms and nearby context in the same line."""
    explicit = bool(_PATH_QUERY.search(query))
    if not explicit and not _VERIFY_QUERY.search(query):
        return []
    normalized_query = store.normalize_text(query)
    query_terms = set(store.extract_terms(query, drop_stop=True))
    scores = {}
    for match in _FILE_PATH.finditer(answer):
        path = match.group()
        if len(path) > cfg.VIEW_LIMITS[1]:
            continue
        before = answer[max(0, match.start() - 48):match.start()].rsplit('\n', 1)[-1]
        after = answer[match.end():match.end() + 24].split('\n', 1)[0]
        path_terms = set(store.extract_terms(path, drop_stop=True))
        nearby = set(store.extract_terms(before + ' ' + after, drop_stop=True))
        score = (3 * len(query_terms & path_terms) + len(query_terms & nearby)
                 + 6 * (store.normalize_text(re.split(r'[/\\]', path)[-1]) in normalized_query))
        scores[path] = max(score, scores.get(path, 0))
    if len(scores) > 1 or not explicit:
        scores = {path: score for path, score in scores.items()
                  if score >= (1 if explicit else 4)}
    return sorted(scores, key=scores.get, reverse=True)[:cfg.PATH_EVIDENCE_LIMIT]


def _answer_parts(answer, focus, limit, keys, summary, paths):
    original = _answer_part(answer, focus, limit, keys, summary)
    if len(answer) <= limit or not paths or all(path in original[1] for path in paths):
        return [original]

    # Keep the prose excerpt and spend up to half of its allowance on whole paths.
    picked = []
    allowance = limit // 2
    for path in paths:
        if len(path) + bool(picked) <= allowance:
            picked.append(path)
            allowance -= len(path) + (len(picked) > 1)
    if not picked:
        return [original]
    evidence = '\n'.join(picked)
    detail = _answer_part(answer, focus, limit - len(evidence), keys, summary)
    if all(path in detail[1] for path in picked):
        return [original]
    return [detail, ['文件路径摘录', evidence]]


def add_passage_evidence(entry, row, keys, query, remaining):
    """Spend spare budget on model evidence while retaining the rule view verbatim."""
    title, parts = entry
    label = '语义证据摘录'
    overhead = len(json.dumps([label, ''], ensure_ascii=False)) + 2
    limit = min(cfg.PASSAGE_SUPPLEMENT_CHARS, remaining - overhead - 2)
    answer = row['answer_clean']
    if (limit < cfg.PASSAGE_SUPPLEMENT_MIN_CHARS or len(answer) <= cfg.PASSAGE_MIN_CHARS
            or not any(name == '原件定位（已截取核心段）' for name, _ in parts)
            or not any(name in ('AI 回复摘录', '派生摘要') for name, _ in parts)
            or _focus(answer, row['prompt_clean'], keys) is not None
            or _fallback_focus(answer, query) is not None):
        return entry, 0
    focus = semantic.passage_focus(answer, query)
    if focus is None:
        return entry, 0
    excerpt = _excerpt(answer, focus, limit)
    if any(excerpt.strip('…') in text for _, text in parts):
        return entry, 0
    field = [label, excerpt]
    cost = len(json.dumps(field, ensure_ascii=False)) + 2
    if cost > remaining:
        return entry, 0
    return (title, [*parts[:-1], field, parts[-1]]), cost


def build_views(row, origin, keys, target, files, previous, query, prefer_summary):
    uid = row['turn_uid']
    prompt = row['prompt_clean']
    answer = row['answer_clean']
    paths = _file_evidence(answer, query) if len(answer) > cfg.VIEW_LIMITS[0] else []
    focus = _focus(answer, prompt, keys)
    if focus is None and len(answer) > cfg.VIEW_LIMITS[1]:
        focus = _fallback_focus(answer, query)
        if focus is not None:
            prefer_summary = False
    label = origin + '记忆' if origin in ('热', '温') else origin
    title = f"{label} · {row['created_at'][:10]} · {row['source']} · {row['window_tag']}"
    views = []
    for level, limit in enumerate(cfg.VIEW_LIMITS[:target + 1]):
        if level == 0:
            parts = [['索引', store._best_excerpt(prompt or answer, keys, limit)]]
        else:
            parts = []
            prompt_cap = min(len(prompt), limit // 3 if answer else limit)
            if prompt_cap:
                parts.append(['我的提问', store._best_excerpt(prompt, keys, prompt_cap)])
            if answer:
                summary = row['summary'] if prefer_summary and level == 2 else ''
                parts.extend(_answer_parts(answer, focus, limit - prompt_cap, keys, summary, paths))
            if level >= 2:
                if previous and previous['prompt_clean'] != query:
                    parts.append(['上一轮提问', previous['prompt_clean'][:cfg.ADJACENT_PROMPT]])
                    parts.append(['上一轮 AI 回复', previous['answer_clean'][:cfg.PREVIOUS_ANSWER]])
                followup = row['next_user_clean']
                if followup and followup != query and not store.is_opt_out(followup):
                    parts.append(['后续用户原话', followup[:cfg.ADJACENT_PROMPT]])
            parts.extend(['改动文件', path] for path in files)
        if views and parts == views[-1].entry[1][:-1]:
            continue
        content = store.normalize_text(' '.join(value for _, value in parts))
        coverage = {key for key in keys if key in content}
        complete = (level > 0 and (not prompt or ['我的提问', prompt] in parts)
                    and (not answer or ['AI 回复摘录', answer] in parts))
        parts.append(['原件定位' if complete else '原件定位（已截取核心段）', uid])
        entry = (f'{title} · V{level}', parts)
        # Each item accounts for one comma and space, or the outer brackets.
        views.append(View(level, entry, len(json.dumps(entry, ensure_ascii=False)) + 2, coverage))
    return views
