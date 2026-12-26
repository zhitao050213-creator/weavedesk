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
_NUMBER = r'(?<![\d.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_VALUE_PATTERNS = (
    (re.compile(r'耗时|延迟|用时|时长|响应时间|毫秒|P95|P99', re.I),
     re.compile(_NUMBER + r'\s*(?:毫秒|微秒|纳秒|分钟|小时|秒|ms\b|us\b|µs\b|ns\b|s\b)', re.I)),
    (re.compile(r'数量|预算|字数|多少(?:个|条|项|轮|字|次)|上限|字符数|token|样本(?:量|数|规模)|几(?:个|条|项|轮|次)', re.I),
     re.compile(_NUMBER + r'\s*(?:个|条|项|轮|字(?:符)?|次|份|组|处|tokens?\b)', re.I)),
    (re.compile(r'版本|发布版|\bv\d+\.\d+', re.I),
     re.compile(r'\bv\d+(?:\.\d+){1,3}(?:[-+][a-z0-9.-]+)?\b', re.I)),
)
_EXTRA_VALUE_RE = re.compile(
    _NUMBER + r'\s*(?:Hz\b|kHz\b|MHz\b|GHz\b|KB\b|MB\b|GB\b|TB\b|pt\b|px\b|%|％)',
    re.I,
)


@dataclass
class View:
    level: int
    entry: tuple
    cost: int
    coverage: set
    complete: bool = False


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


def _value_evidence(answer, query):
    """Rank labeled measurements and versions in the original answer."""
    intents = [pattern for cue, pattern in _VALUE_PATTERNS if cue.search(query)]
    if not intents:
        return []
    query_terms = set(store.extract_terms(query, drop_stop=True))
    radius = cfg.VALUE_EVIDENCE_CONTEXT
    ranked_types = []
    for kind, pattern in enumerate(intents):
        candidates = {}
        for match in pattern.finditer(answer):
            value = match.group()
            left = answer[max(0, match.start() - radius):match.start()]
            right = answer[match.end():match.end() + radius]
            left = re.split(r'[。！？；\n]', left)[-1]
            right = re.split(r'[。！？；\n]', right)[0]
            span = (left + value + right).strip()
            context_terms = set(store.extract_terms(span, drop_stop=True))
            score = len(query_terms & context_terms)
            if value not in candidates or score > candidates[value][0]:
                candidates[value] = (score, value, span)
        ranked = sorted(candidates.values(), key=lambda candidate: candidate[0], reverse=True)
        ranked_types.append([(kind, value, span) for _, value, span in ranked[:cfg.VALUE_EVIDENCE_CANDIDATES]])
    # Give each requested type one slot before adding a second candidate of any type.
    return [ranked[index] for index in range(cfg.VALUE_EVIDENCE_CANDIDATES)
            for ranked in ranked_types if index < len(ranked)]


def _with_values(parts, answer, focus, limit, keys, summary, values):
    if len(answer) <= limit or not values:
        return parts
    other_chars = sum(len(text) for _, text in parts[1:])
    allowance = (limit - other_chars) // 3
    spans = []
    used = 0
    counts = {}
    for kind, value, span in values:
        if counts.get(kind, 0) >= cfg.VALUE_EVIDENCE_PER_TYPE:
            continue
        if any(value in text for _, text in parts) or any(value in text for text in spans):
            continue
        available = allowance - used - bool(spans)
        if available < len(value) + 8:
            continue
        if len(span) > available:
            offset = span.index(value)
            before = min(offset, (available - len(value)) * 2 // 3)
            span = span[offset - before:offset - before + available]
        spans.append(span)
        used += len(span) + (len(spans) > 1)
        counts[kind] = counts.get(kind, 0) + 1
    if not spans:
        return parts
    detail = _answer_part(answer, focus, limit - other_chars - used, keys, summary)
    evidence = '\n'.join(spans)
    if any(value in parts[0][1] and value not in detail[1] and value not in evidence
           for _, value, _ in values):
        return parts
    return [detail, *parts[1:], ['数值与版本摘录', evidence]]


def focused_read(answer, prompt, query, limit):
    """Use the recall engine's lexical anchor and typed verbatim evidence for a deep read."""
    keys = list(store.extract_terms(query, drop_stop=True))
    focus = _focus(answer, prompt, keys)
    if focus is None:
        focus = _fallback_focus(answer, query)
    parts = _answer_parts(answer, focus, limit, keys, '', _file_evidence(answer, query))
    return _with_values(parts, answer, focus, limit, keys, '', _value_evidence(answer, query))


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


def supplement_path_value_evidence(entry, row, query, remaining):
    """Spend spare budget on path/value evidence for top selected candidates."""
    if remaining <= 0 or row is None:
        return entry, 0
    title, parts = entry
    answer = row['answer_clean'] or ''
    if (len(answer) <= cfg.VIEW_LIMITS[0]
            or not parts
            or parts[-1][0] != '原件定位（已截取核心段）'):
        return entry, 0

    updated = list(parts[:-1])
    tail = parts[-1]
    added_cost = 0

    existing_labels = {label for label, _ in updated}
    existing_texts = [text for _, text in updated]

    if '文件路径摘录' not in existing_labels:
        paths = [p for p in _file_evidence(answer, query) if not any(p in t for t in existing_texts)]
        if paths:
            picked = []
            for path in paths:
                candidate_text = '\n'.join(picked + [path])
                field = ['文件路径摘录', candidate_text]
                cost = len(json.dumps(field, ensure_ascii=False)) + 2
                if cost <= remaining:
                    picked.append(path)
                else:
                    break
            if picked:
                field = ['文件路径摘录', '\n'.join(picked)]
                cost = len(json.dumps(field, ensure_ascii=False)) + 2
                updated.append(field)
                existing_texts.append(field[1])
                remaining -= cost
                added_cost += cost

    if '数值与版本摘录' not in existing_labels and remaining > 0:
        values = _value_evidence(answer, query)
        if values:
            spans = []
            counts = {}
            for kind, value, span in values:
                if counts.get(kind, 0) >= cfg.VALUE_EVIDENCE_PER_TYPE:
                    continue
                if any(value in t for t in existing_texts) or any(value in s for s in spans):
                    continue
                candidate_text = '\n'.join(spans + [span])
                field = ['数值与版本摘录', candidate_text]
                cost = len(json.dumps(field, ensure_ascii=False)) + 2
                if cost <= remaining:
                    spans.append(span)
                    counts[kind] = counts.get(kind, 0) + 1
            if spans:
                field = ['数值与版本摘录', '\n'.join(spans)]
                cost = len(json.dumps(field, ensure_ascii=False)) + 2
                updated.append(field)
                remaining -= cost
                added_cost += cost

    if not added_cost:
        return entry, 0
    return (title, [*updated, tail]), added_cost


def extract_evidence_badges(row, entry_parts, query, files=None, limit=cfg.EVIDENCE_BADGE_LIMIT):
    """Extract deduplicated path/value badges for UI highlighting (at most `limit`)."""
    if row is None or limit <= 0:
        return []
    answer = row['answer_clean'] or ''
    query_terms = set(store.extract_terms(query or '', drop_stop=True))

    path_items = []
    seen_paths = set()

    def add_path(raw_path):
        p = str(raw_path or '').strip()
        if p and len(p) <= cfg.VIEW_LIMITS[1] and p not in seen_paths:
            seen_paths.add(p)
            path_items.append(p)

    for label, text in (entry_parts or ()):
        if label == '文件路径摘录':
            for line in str(text).splitlines():
                add_path(line)
        elif label == '改动文件':
            add_path(text)
    for p in _file_evidence(answer, query or ''):
        add_path(p)
    for p in (files or ()):
        add_path(p)
    if len(path_items) < limit:
        scored_paths = []
        for match in _FILE_PATH.finditer(answer):
            p = match.group().strip()
            if not p or len(p) > cfg.VIEW_LIMITS[1] or p in seen_paths:
                continue
            p_terms = set(store.extract_terms(p, drop_stop=True))
            scored_paths.append((len(query_terms & p_terms), p))
        scored_paths.sort(key=lambda item: item[0], reverse=True)
        for _, p in scored_paths:
            add_path(p)
            if len(path_items) >= limit:
                break

    value_items = []
    seen_values = set()

    def add_value(raw_val):
        v = re.sub(r'\s+', ' ', str(raw_val or '').strip())
        if v and v not in seen_values:
            seen_values.add(v)
            value_items.append(v)

    for _, val, _ in _value_evidence(answer, query or ''):
        add_value(val)
    if len(value_items) < limit:
        for _, pattern in _VALUE_PATTERNS:
            for match in pattern.finditer(answer):
                add_value(match.group())
                if len(value_items) >= limit:
                    break
            if len(value_items) >= limit:
                break
    if len(value_items) < limit:
        for match in _EXTRA_VALUE_RE.finditer(answer):
            add_value(match.group())
            if len(value_items) >= limit:
                break

    # Balance path and value badges when both are present, up to `limit`.
    badges = []
    seen_text = set()
    pi = 0
    vi = 0
    while len(badges) < limit and (pi < len(path_items) or vi < len(value_items)):
        if pi < len(path_items):
            txt = path_items[pi]
            pi += 1
            if txt not in seen_text:
                seen_text.add(txt)
                badges.append({'kind': 'path', 'text': txt})
                if len(badges) >= limit:
                    break
        if vi < len(value_items):
            txt = value_items[vi]
            vi += 1
            if txt not in seen_text:
                seen_text.add(txt)
                badges.append({'kind': 'value', 'text': txt})
    return badges


def build_views(row, origin, keys, target, files, previous, query, prefer_summary):
    uid = row['turn_uid']
    prompt = row['prompt_clean']
    answer = row['answer_clean']
    paths = _file_evidence(answer, query) if len(answer) > cfg.VIEW_LIMITS[0] else []
    values = _value_evidence(answer, query) if len(answer) > cfg.VIEW_LIMITS[0] else []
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
                available = limit - prompt_cap
                answer_parts = _answer_parts(answer, focus, available, keys, summary, paths)
                parts.extend(_with_values(answer_parts, answer, focus, available, keys, summary, values))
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
        views.append(View(level, entry, len(json.dumps(entry, ensure_ascii=False)) + 2, coverage, complete))
    return views
