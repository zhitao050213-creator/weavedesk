import collections
import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
import config as cfg
import associations
import semantic
import os
from memory_text import (
    MARK,
    WEAK_GENERIC_TERMS,
    is_opt_out,
    is_internal_payload,
    redact,
    normalize_text,
    extract_terms,
    _quote_fts_term,
)
from memory_time import RECENT_CUE_RE, REVERSE_CUE_RE, detect_task_intent
from memory_index import _has_fts5, connect, sync_index
from memory_ranking import _idf, _document, _score_and_stratify


def _best_excerpt(text: str, keys: list, max_len: int = cfg.EXCERPT) -> str:
    if not text or len(text) <= max_len:
        return text
    low = normalize_text(text)
    pos = -1
    for k in keys:
        idx = low.find(k)
        if idx != -1 and (pos == -1 or idx < pos):
            pos = idx
    if pos == -1:
        return text[:max_len].rstrip() + '…'
    start = max(0, min(pos - max_len // 3, len(text) - max_len))
    prefix = '…' if start > 0 else ''
    suffix = '…' if start + max_len < len(text) else ''
    return prefix + text[start : start + max_len].strip() + suffix


def _format_turn_context(
    row: sqlite3.Row,
    level: str,
    keys: list,
    q_stripped: str,
    prev_row: sqlite3.Row = None,
    is_primary_hot: bool = False,
) -> tuple:
    short_sid = row['session_id'][-8:]
    title = f"{level}记忆 · {row['created_at'][:19]} · {row['source']} · {row['window_tag']} · {short_sid}"
    parts = []
    if row['clue']:
        parts.append(['检索线索', row['clue']])

    if level == '热':
        p_cap = cfg.PRIMARY_PROMPT if is_primary_hot else cfg.HOT_PROMPT
        a_cap = cfg.PRIMARY_ANSWER if is_primary_hot else cfg.HOT_ANSWER
        if prev_row and REVERSE_CUE_RE.search(row['prompt_clean']):
            if prev_row['prompt_clean'] and prev_row['prompt_clean'].strip() != q_stripped:
                parts.append(['上一轮提问', prev_row['prompt_clean'][:cfg.ADJACENT_PROMPT]])
            if prev_row['answer_clean']:
                parts.append(['上一轮 AI 回复', prev_row['answer_clean'][:cfg.PREVIOUS_ANSWER]])
        if row['prompt_clean'] and row['prompt_clean'].strip() != q_stripped:
            parts.append(['我的提问', row['prompt_clean'][:p_cap]])
        if row['answer_clean']:
            ans = row['answer_clean']
            parts.append(['AI 回复', _best_excerpt(ans, keys, max_len=a_cap)])
            if len(ans) > a_cap:
                parts.append(
                    [
                        '原件定位',
                        f"raw/{row['filename']} #{row['answer_key']}（已截取核心段，原长 {len(ans)} 字，需全文可按需读取）",
                    ]
                )
        if row['next_user_clean'] and row['next_user_clean'].strip() != q_stripped:
            parts.append(['下一轮用户原话（可能是反馈，也可能是新任务）', row['next_user_clean'][:cfg.ADJACENT_PROMPT]])
    else:
        if row['prompt_clean'] and row['prompt_clean'].strip() != q_stripped:
            parts.append(['我的提问', row['prompt_clean'][:cfg.WARM_PROMPT]])
        if row['summary']:
            parts.append(['温记忆摘要', row['summary'][:cfg.WARM_SUMMARY]])
        elif row['answer_clean']:
            parts.append(['温记忆摘录', _best_excerpt(row['answer_clean'], keys, max_len=cfg.WARM_SUMMARY)])
        if row['next_user_clean'] and row['next_user_clean'].strip() != q_stripped:
            parts.append(['后续用户原话', row['next_user_clean'][:cfg.WARM_FOLLOWUP]])

    return title, parts


def _detect_current_window(conn: sqlite3.Connection, current_session_id: str) -> str:
    if not current_session_id:
        return ''
    for candidate in (current_session_id, 'agy-' + current_session_id):
        row = conn.execute(
            'SELECT window_tag FROM sessions WHERE session_id = ?',
            (candidate,),
        ).fetchone()
        if row and row['window_tag'] and row['window_tag'] != '通用':
            return row['window_tag']
    return ''


def _make_add_turn(picks, q_stripped, max_chars, previous):
    """Share deduplication and budget across recent and ranked hits per query."""
    seen_uids = set()
    if max_chars is None:
        # Defer rendering and character accounting until after candidate fusion.
        def collect(row, level, active_keys, score=None):
            uid = row['turn_uid']
            if uid in seen_uids or is_opt_out(row['prompt_raw']):
                return False
            seen_uids.add(uid)
            picks.append((row, level, score))
            return True
        return collect

    used_chars = 0
    hot_turn_count = 0

    def try_add(row: sqlite3.Row, level: str, active_keys: list) -> bool:
        nonlocal used_chars, hot_turn_count
        if row['turn_uid'] in seen_uids:
            return False
        prev_row = previous(row)
        is_primary_hot = level == '热' and hot_turn_count == 0
        title, parts = _format_turn_context(
            row, level, active_keys, q_stripped, prev_row, is_primary_hot=is_primary_hot
        )
        if not parts:
            return False
        size = len(title) + sum(len(a) + len(b) for a, b in parts)
        if hot_turn_count > 0 and used_chars + size > max_chars:
            return False
        seen_uids.add(row['turn_uid'])
        picks.append((row, level, (title, parts)))
        used_chars += size
        if level == '热':
            hot_turn_count += 1
        return True

    return try_add


def _query_terms(q_stripped, trace):
    is_recent = bool(RECENT_CUE_RE.search(q_stripped))
    q_terms = extract_terms(q_stripped, drop_stop=True)
    keys = [k for k in q_terms.keys() if len(k) >= cfg.MIN_TERM]
    specific_keys = [k for k in keys if k not in WEAK_GENERIC_TERMS]
    if trace is not None:
        trace.keys = keys
        trace.specific_keys = specific_keys
    return is_recent, keys, specific_keys


def _query_memory_fts5(
    conn: sqlite3.Connection,
    q_stripped: str,
    raw_dir: Path,
    current_session_id: str,
    max_chars: int,
    picks: list,
    coarse_limit: int = cfg.COARSE_LIMIT,
    trace=None,
    task_intent: str = '',
    manual_task_override: bool = False,
) -> list:
    """Two-stage FTS5 funnel:
    Stage 1: SQLite FTS5 bm25() coarse retrieval + fts5vocab exact global DF + sibling period completion.
    Stage 2: Exact V0.4 fine scoring, period Hot/Warm/Cold stratification, and shared character budget.
    """
    current_window = _detect_current_window(conn, current_session_id)
    is_recent, keys, specific_keys = _query_terms(q_stripped, trace)

    prev_cache = {}

    def get_prev(uid: str):
        if not uid:
            return None
        if uid not in prev_cache:
            prev_cache[uid] = conn.execute('SELECT * FROM turns WHERE turn_uid = ?', (uid,)).fetchone()
        return prev_cache[uid]

    def previous(row):
        if row['prev_turn_uid'] and REVERSE_CUE_RE.search(row['prompt_clean']):
            return get_prev(row['prev_turn_uid'])
        return None

    try_add = _make_add_turn(picks, q_stripped, max_chars, previous)

    if is_recent:
        chosen = None
        if current_window:
            for r in conn.execute(
                "SELECT * FROM turns WHERE category = 'normal' AND window_tag = ? AND answer_clean != '' "
                f"ORDER BY ts DESC, turn_seq DESC LIMIT {cfg.RECENT_LIMIT}",
                (current_window,),
            ):
                if r['prompt_raw'].strip() != q_stripped and MARK not in r['prompt_raw'] and MARK not in r['answer_raw']:
                    chosen = r
                    break
        if chosen is None:
            for r in conn.execute(
                "SELECT * FROM turns WHERE category = 'normal' AND answer_clean != '' "
                f"ORDER BY ts DESC, turn_seq DESC LIMIT {cfg.RECENT_LIMIT}"
            ):
                if r['prompt_raw'].strip() != q_stripped and MARK not in r['prompt_raw'] and MARK not in r['answer_raw']:
                    chosen = r
                    break
        if chosen is not None:
            try_add(chosen, '热', keys)
            if trace is not None:
                trace.recent_uid = chosen['turn_uid']

    if not keys or not specific_keys:
        return picks

    meta = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('n_docs', 'avg_len')").fetchall())
    n_docs = int(meta.get('n_docs', '0'))
    if n_docs == 0:
        return picks
    avg_len = max(float(cfg.MIN_DOC), float(meta.get('avg_len', cfg.DEFAULT_AVG)))

    placeholders = ','.join('?' for _ in keys)
    df_map = {
        r['term']: r['doc']
        for r in conn.execute(f'SELECT term, doc FROM turns_fts_vocab WHERE term IN ({placeholders})', keys)
    }
    idf_floor = cfg.IDF_FLOOR if n_docs < cfg.SMALL_CORPUS else 0.0
    idf = {
        t: max(idf_floor, _idf(n_docs, df_map.get(t, 0)))
        for t in keys
    }

    ranked_specific = sorted(specific_keys, key=lambda k: idf.get(k, 0.0), reverse=True)
    match_expr = ' OR '.join(_quote_fts_term(k) for k in ranked_specific[:cfg.MATCH_TERMS])

    cand_rows = list(conn.execute(
        """
        SELECT t.*
        FROM turns_fts
        JOIN turns t ON t.turn_uid = turns_fts.turn_uid
        WHERE turns_fts MATCH ?
          AND t.category = 'normal'
        ORDER BY bm25(turns_fts, ?, ?, ?, ?, ?) ASC
        LIMIT ?
        """,
        (match_expr, *cfg.RECALL_WEIGHTS, coarse_limit),
    ).fetchall())
    seen_cands = {r['turn_uid'] for r in cand_rows}
    recent_seeds = []
    if cfg.TIME_DECAY_ENABLED and cfg.RECENT_MATCH_LIMIT > 0:
        for r in conn.execute(
            """
            SELECT t.*
            FROM turns_fts
            JOIN turns t ON t.turn_uid = turns_fts.turn_uid
            WHERE turns_fts MATCH ?
              AND t.category = 'normal'
            ORDER BY t.ts DESC, t.turn_seq DESC
            LIMIT ?
            """,
            (match_expr, cfg.RECENT_MATCH_LIMIT),
        ):
            recent_seeds.append(r)
            if r['turn_uid'] not in seen_cands:
                seen_cands.add(r['turn_uid'])
                cand_rows.append(r)

    top_pids = []
    seen_p = set()
    for r in list(cand_rows[:cfg.SIBLING_SEEDS]) + recent_seeds:
        pid = r['period_id']
        if pid not in seen_p:
            seen_p.add(pid)
            top_pids.append(pid)

    by_uid = {r['turn_uid']: r for r in cand_rows}
    if top_pids:
        pp = ','.join('?' for _ in top_pids)
        for r in conn.execute(
            f"SELECT * FROM turns WHERE category = 'normal' AND period_id IN ({pp})",
            top_pids,
        ):
            by_uid[r['turn_uid']] = r

    valid_rows = [
        r
        for r in by_uid.values()
        if r['prompt_raw'].strip() != q_stripped
        and MARK not in r['prompt_raw']
        and MARK not in r['answer_raw']
        and (r['prompt_clean'] or r['answer_clean'])
    ]
    if not valid_rows:
        return picks

    cand_pids = list({r['period_id'] for r in valid_rows})
    p_placeholders = ','.join('?' for _ in cand_pids)
    period_sizes = {
        r['period_id']: max(1, r['turn_count'])
        for r in conn.execute(
            f'SELECT period_id, turn_count FROM periods WHERE period_id IN ({p_placeholders})',
            cand_pids,
        )
    }

    anchor_row = conn.execute("SELECT COALESCE(MAX(ts), 0.0) FROM turns WHERE category = 'normal'").fetchone()
    anchor_ts = float(anchor_row[0] or 0.0) if anchor_row else 0.0

    return _score_and_stratify(
        valid_rows, map(_document, valid_rows),
        q_stripped=q_stripped, current_window=current_window, keys=keys,
        specific_keys=specific_keys, avg_len=avg_len, idf=idf,
        period_sizes=period_sizes, picks=picks, try_add=try_add, defer=max_chars is None, trace=trace,
        anchor_ts=anchor_ts, task_intent=task_intent, manual_task_override=manual_task_override,
    )


@dataclass
class RecallTrace:
    """Optional per-query diagnostics. Only final selections count against the budget."""
    selected: list = field(default_factory=list)
    scores: dict = field(default_factory=dict)
    rejected: dict = field(default_factory=dict)
    used_chars: int = 0
    total: int = 0
    recent_uid: str = ''
    keys: list = field(default_factory=list)
    specific_keys: list = field(default_factory=list)
    dynamic: bool = False
    task_intent: str = '通用'
    detected_task_intent: str = '通用'
    skipped_seen_count: int = 0
    entry_meta: dict = field(default_factory=dict)
    time_alpha: float = 0.0
    time_half_life_hours: float = 0.0
    time_weights: dict = field(default_factory=dict)


def explain_recall(
    q,
    raw_dir,
    current_session_id='',
    *,
    max_chars=cfg.CONTEXT_LIMIT,
    dynamic=None,
    task_override=None,
    view_overrides=None,
    seen_turn_levels=None,
    now_ts=None,
):
    trace = RecallTrace()
    # A desktop project may contain only an index. Never sync against missing raw files.
    _query_memory(
        q,
        raw_dir,
        current_session_id,
        False,
        max_chars,
        dynamic,
        trace,
        task_override=task_override,
        view_overrides=view_overrides,
        seen_turn_levels=seen_turn_levels,
        now_ts=now_ts,
    )
    return trace


def query_memory(
    q: str,
    raw_dir: Path,
    current_session_id: str = '',
    include_non_normal: bool = False,
    max_chars: int = cfg.CONTEXT_LIMIT,
    *,
    dynamic=None,
    task_override=None,
    view_overrides=None,
    seen_turn_levels=None,
    now_ts=None,
) -> list:
    """Query SQLite turns with top-pinned decisions, FTS5 two-stage funnel, and Hot/Warm/Cold stratification."""
    return _query_memory(
        q,
        raw_dir,
        current_session_id,
        include_non_normal,
        max_chars,
        dynamic,
        task_override=task_override,
        view_overrides=view_overrides,
        seen_turn_levels=seen_turn_levels,
        now_ts=now_ts,
    )


def _auto_recent_rows(
    conn,
    *,
    q_stripped: str,
    current_session_id: str,
    existing_uids: set[str],
    effective_task: str,
    now_ts: float | None = None,
) -> list:
    """Select up to AUTO_RECENT_COUNT fresh cross-session turns as minimal V0 catalog entries."""
    if not cfg.AUTO_RECENT_ENABLED or cfg.AUTO_RECENT_COUNT <= 0:
        return []
    if effective_task in cfg.AUTO_RECENT_SKIP_TASKS:
        return []
    ref_now = time.time() if now_ts is None else float(now_ts)
    cutoff = ref_now - float(cfg.AUTO_RECENT_WINDOW_HOURS) * 3600.0
    rows = conn.execute(
        """
        SELECT *
        FROM turns
        WHERE category = 'normal'
          AND answer_clean != ''
          AND ts >= ?
        ORDER BY ts DESC, turn_seq DESC
        LIMIT ?
        """,
        (cutoff, max(30, cfg.AUTO_RECENT_COUNT * 8)),
    ).fetchall()
    selected = []
    seen_identities: set[tuple[str, str]] = set()
    cur_sid = (current_session_id or '').strip()
    cur_sids = {cur_sid} if cur_sid else set()
    if cur_sid:
        if cur_sid.startswith('agy-'):
            cur_sids.add(cur_sid[4:])
        else:
            cur_sids.add(f'agy-{cur_sid}')
    for row in rows:
        uid = row['turn_uid']
        if uid in existing_uids:
            continue
        if cur_sids and row['session_id'] in cur_sids:
            continue
        if row['prompt_raw'].strip() == q_stripped:
            continue
        if is_opt_out(row['prompt_raw']) or MARK in row['prompt_raw'] or MARK in row['answer_raw']:
            continue
        ident = (row['prompt_clean'], row['answer_clean'])
        if ident in seen_identities:
            continue
        seen_identities.add(ident)
        selected.append(row)
        if len(selected) >= cfg.AUTO_RECENT_COUNT:
            break
    return selected


def _query_memory(
    q,
    raw_dir,
    current_session_id,
    include_non_normal,
    max_chars,
    dynamic,
    trace=None,
    *,
    task_override=None,
    view_overrides=None,
    seen_turn_levels=None,
    now_ts=None,
):
    q_stripped = (q or '').strip()
    if not q_stripped or is_opt_out(q_stripped) or is_internal_payload(q_stripped) or MARK in q_stripped:
        return []

    if trace is None or raw_dir.is_dir():
        sync_index(raw_dir)
    if trace is not None:
        with closing(connect(raw_dir)) as db:
            trace.total = db.execute("SELECT COUNT(*) FROM turns WHERE category='normal'").fetchone()[0]

    import decisions
    pinned = decisions.relevant_decisions(raw_dir, q_stripped)
    if dynamic is None:
        dynamic = cfg.DYNAMIC_CONTEXT_ENABLED
    else:
        dynamic = bool(dynamic)
    detected = detect_task_intent(q_stripped)
    override_task = str(task_override or '').strip()
    manual_override = bool(override_task and override_task in cfg.TASK_VIEWS)
    effective_task = override_task if manual_override else detected
    if trace is not None:
        trace.dynamic = dynamic
        trace.detected_task_intent = detected
        trace.task_intent = effective_task
    if associations.GENERIC.fullmatch(q_stripped):
        return pinned
    defer = dynamic and not include_non_normal
    if defer and max_chars <= 0:
        return pinned
    hits = _lexical(
        q_stripped, raw_dir, current_session_id, include_non_normal,
        None if defer else max_chars, trace,
        task_intent=effective_task, manual_task_override=manual_override,
    )
    if include_non_normal:
        return pinned + [entry for _, _, entry in hits]
    hits = [hit for hit in hits if not is_opt_out(hit[0]['prompt_raw'])]

    conn = connect(raw_dir)
    try:
        query = redact(q_stripped)
        candidates = _collect_candidates(conn, query, hits)
        existing_uids = {row['turn_uid'] for row, _, _ in candidates}
        for recent_row in _auto_recent_rows(
            conn,
            q_stripped=q_stripped,
            current_session_id=current_session_id,
            existing_uids=existing_uids,
            effective_task=effective_task,
            now_ts=now_ts,
        ):
            candidates.append((recent_row, cfg.AUTO_RECENT_ORIGIN, None))
            existing_uids.add(recent_row['turn_uid'])
        if defer:
            import scheduler
            plan = scheduler.plan_context(
                conn,
                candidates,
                query,
                max_chars,
                task_override=task_override,
                view_overrides=view_overrides,
                seen_turn_levels=seen_turn_levels,
            )
            if trace is not None:
                trace.used_chars = plan.used_chars
                trace.task_intent = plan.task
                trace.detected_task_intent = plan.detected_task or plan.task
                trace.skipped_seen_count = plan.skipped_seen_count
                trace.entry_meta = dict(plan.entry_meta)
                by_uid = {row['turn_uid']: (row, level) for row, level, _ in candidates}
                trace.rejected.update(plan.reasons)
                for entry in plan.entries:
                    # Dynamic views end with the original turn locator.
                    uid = entry[1][-1][1]
                    row, level = by_uid[uid]
                    size = len(json.dumps(entry, ensure_ascii=False)) + 2
                    trace.selected.append((row, level, entry, size, trace.rejected.pop(uid)))
            return pinned + plan.entries
        return pinned + _expand(conn, query, hits, max_chars, candidates, trace)
    finally:
        conn.close()


def _collect_candidates(conn, query, hits):
    """Only weak matches can trigger BGE. Explicit entities take precedence."""
    entries = {hit[0]['turn_uid']: hit for hit in hits}
    order = list(entries)
    labels = set(associations.labels(query))
    if labels:
        # Tokenizing Chinese bigrams alone loses the difference between A and B.
        order = [
            row['turn_uid'] for row, _, _ in hits
            if labels.intersection(associations.labels(row['prompt_clean'] + '\n' + row['answer_clean']))
        ]
        for row in associations.related(conn, query):
            uid = row['turn_uid']
            if is_opt_out(row['prompt_raw']) or MARK in row['prompt_raw'] or MARK in row['answer_raw']:
                continue
            if uid not in order:
                entries[uid] = (row, '一跳关联', None)
                order.append(uid)
    elif (os.getenv(cfg.BGE_DIR_ENV) and not RECENT_CUE_RE.search(query)
          and not any(level == '热' for _, level, _ in hits)
          and set(extract_terms(query, drop_stop=True)) - WEAK_GENERIC_TERMS):
        candidates = {row['turn_uid']: row for row, _, _ in hits}
        for row in conn.execute(
            "SELECT * FROM turns WHERE category='normal' ORDER BY ts DESC,turn_uid LIMIT ?",
            (cfg.BGE_CANDIDATES,)
        ):
            if (row['prompt_raw'].strip() != query and not is_opt_out(row['prompt_raw'])
                    and MARK not in row['prompt_raw'] and MARK not in row['answer_raw']):
                candidates[row['turn_uid']] = row
        ranked = semantic.rank(query, {
            uid: row['prompt_clean'] + ' ' + row['answer_clean'] for uid, row in candidates.items()
        })
        if ranked:
            order = semantic.fuse(ranked, order)
            for uid in ranked:
                if uid not in entries:
                    entries[uid] = (candidates[uid], '语义候选', None)
    return [entries[uid] for uid in order]


def _expand(conn, query, hits, budget, candidates, trace=None):
    result = []
    recent_budget = cfg.AUTO_RECENT_BUDGET_CHARS
    for row, level, entry in candidates:
        uid = row['turn_uid']
        is_auto_recent = level == cfg.AUTO_RECENT_ORIGIN
        if entry is None:
            if is_auto_recent:
                import granularity

                view = granularity.build_views(
                    row,
                    cfg.AUTO_RECENT_ORIGIN,
                    [],
                    cfg.AUTO_RECENT_MAX_VIEW,
                    [],
                    None,
                    query,
                    True,
                )[0]
                title, parts = view.entry
            else:
                keys = list(set(associations.labels(query))) if level == '一跳关联' else []
                title, parts = _format_turn_context(row, '温', keys, query)
                title = level + ' · ' + title
                parts.append(['证据', uid])
        else:
            title, parts = entry
        size = len(title) + sum(len(a) + len(b) for a, b in parts)
        if is_auto_recent:
            if size > recent_budget:
                if trace is not None:
                    trace.rejected[uid] = '近期目录预算不足'
                continue
            recent_budget -= size
            result.append((title, parts))
            if trace is not None:
                trace.used_chars += size
                trace.selected.append((row, level, (title, parts), size, ''))
            continue
        if size > budget and (result or not hits or uid != hits[0][0]['turn_uid']):
            if trace is not None:
                trace.rejected[uid] = '剩余字符预算不足'
            continue
        before = budget
        budget -= size
        for path in associations.files(conn, uid)[:cfg.EDGE_LIMIT]:
            field = ['改动文件', redact(path)]
            if sum(map(len, field)) <= budget:
                parts.append(field)
                budget -= sum(map(len, field))
        result.append((title, parts))
        if trace is not None:
            trace.used_chars += before - budget
            trace.selected.append((row, level, (title, parts), before - budget, ''))
    return result


def _lexical(
    q_stripped,
    raw_dir,
    current_session_id,
    include_non_normal,
    max_chars,
    trace=None,
    *,
    task_intent='',
    manual_task_override=False,
):
    picks = []
    conn = connect(raw_dir)
    try:
        if not include_non_normal and _has_fts5(conn):
            return _query_memory_fts5(
                conn,
                q_stripped,
                raw_dir,
                current_session_id=current_session_id,
                max_chars=max_chars,
                picks=picks,
                trace=trace,
                task_intent=task_intent,
                manual_task_override=manual_task_override,
            )

        where = '' if include_non_normal else "WHERE category = 'normal'"
        rows = conn.execute(
            f'SELECT * FROM turns {where} ORDER BY ts ASC, turn_seq ASC'
        ).fetchall()
        current_window = _detect_current_window(conn, current_session_id)
    finally:
        conn.close()

    if not rows:
        return picks

    by_uid = {r['turn_uid']: r for r in rows}
    valid_rows = [
        r
        for r in rows
        if r['prompt_raw'].strip() != q_stripped
        and MARK not in r['prompt_raw']
        and MARK not in r['answer_raw']
        and (r['prompt_clean'] or r['answer_clean'])
    ]
    if not valid_rows:
        return picks

    is_recent, keys, specific_keys = _query_terms(q_stripped, trace)

    def previous(row):
        return by_uid.get(row['prev_turn_uid']) if row['prev_turn_uid'] else None

    try_add = _make_add_turn(picks, q_stripped, max_chars, previous)

    if is_recent:
        recent_candidates = sorted(valid_rows, key=lambda r: (r['ts'], r['turn_seq']), reverse=True)
        chosen = None
        if current_window:
            for r in recent_candidates:
                if r['window_tag'] == current_window and r['answer_clean']:
                    chosen = r
                    break
        if chosen is None:
            for r in recent_candidates:
                if r['answer_clean']:
                    chosen = r
                    break
        if chosen is not None:
            try_add(chosen, '热', keys)
            if trace is not None:
                trace.recent_uid = chosen['turn_uid']

    if not keys or not specific_keys:
        return picks

    documents = [_document(row) for row in valid_rows]
    df = collections.Counter()
    for terms, _ in documents:
        df.update(terms.keys())

    n_docs = len(valid_rows)
    avg_len = sum(length for _, length in documents) / max(1, n_docs)
    idf_floor = cfg.IDF_FLOOR if n_docs < cfg.SMALL_CORPUS else 0.0
    idf = {t: max(idf_floor, _idf(n_docs, c)) for t, c in df.items()}

    anchor_ts = max((float(r['ts'] or 0.0) for r in rows if r['category'] == 'normal'), default=0.0)

    return _score_and_stratify(
        valid_rows, documents,
        q_stripped=q_stripped, current_window=current_window, keys=keys,
        specific_keys=specific_keys, avg_len=avg_len, idf=idf,
        period_sizes={}, picks=picks, try_add=try_add, defer=max_chars is None, trace=trace,
        anchor_ts=anchor_ts, task_intent=task_intent, manual_task_override=manual_task_override,
    )
