import collections
from pathlib import Path
import config as cfg
from memory_text import normalize_text, extract_terms, _quote_fts_term
from memory_index import _has_fts5, connect, sync_index
from memory_ranking import _idf
from memory_retrieval import _best_excerpt


def build_chunks(docs):
    """Prepare overlapping message spans, retaining offsets for Tk highlighting."""
    chunks = []
    df = collections.Counter()
    for i, (_, body, _) in enumerate(docs):
        for start in range(0, len(body), cfg.CHUNK_STEP):
            part = body[start : start + cfg.CHUNK_SIZE]
            if not part.strip():
                continue
            ts = extract_terms(part, drop_stop=False)
            df.update(ts.keys())
            chunks.append((i, start, part, ts))
    return chunks, {t: _idf(len(chunks), n) for t, n in df.items()}


def _rank_chunks(q: str, db, limit: int):
    chunks, w = db
    keys = extract_terms(q, drop_stop=False)
    norm_q = normalize_text(q)
    candidates = []
    for i, start, s, t in chunks:
        score = sum(
            w[k] * t[k] * cfg.TF_SCALE / (t[k] + cfg.K1 * (cfg.LENGTH_BASE + cfg.LENGTH_WEIGHT * len(s) / cfg.CHUNK_NORMALIZER))
            for k in keys
            if k in t
        )
        if norm_q and norm_q in normalize_text(s):
            score += cfg.UI_MATCH_BONUS
        if score:
            candidates.append((score, i, start, s))
    candidates.sort(reverse=True)
    out = []
    seen = set()
    for _, i, j, s in candidates:
        if i in seen:
            continue
        seen.add(i)
        out.append(('热' if len(out) < cfg.UI_HOT else '温', i, j, s))
        if len(out) == limit:
            break
    return out


def search_for_ui(
    q: str,
    raw_dir: Path,
    only_user: bool = False,
    include_non_normal: bool = False,
    limit: int = cfg.UI_LIMIT,
    *,
    chunk_index=None,
) -> list:
    """Return message spans for a GUI snapshot, or turn dictionaries for CLI lookup."""
    if chunk_index is not None:
        return _rank_chunks(q, chunk_index, limit)
    q_stripped = (q or '').strip()
    if not q_stripped:
        return []
    sync_index(raw_dir)
    keys = [k for k in extract_terms(q_stripped, drop_stop=True).keys() if len(k) >= cfg.MIN_TERM]
    if not keys:
        keys = [k for k in extract_terms(q_stripped, drop_stop=False).keys() if len(k) >= 1]
    if not keys:
        return []

    conn = connect(raw_dir)
    try:
        if not include_non_normal and _has_fts5(conn) and any(len(k) >= cfg.MIN_TERM for k in keys):
            fts_keys = [k for k in keys if len(k) >= cfg.MIN_TERM][:cfg.MATCH_TERMS]
            match_expr = ' OR '.join(_quote_fts_term(k) for k in fts_keys)
            rows = conn.execute(
                """
                SELECT t.*
                FROM turns_fts
                JOIN turns t ON t.turn_uid = turns_fts.turn_uid
                WHERE turns_fts MATCH ?
                  AND t.category = 'normal'
                ORDER BY bm25(turns_fts, ?, ?, ?, ?, ?) ASC
                LIMIT ?
                """,
                (match_expr, *cfg.UI_WEIGHTS, cfg.COARSE_LIMIT),
            ).fetchall()
        else:
            where = '' if include_non_normal else "WHERE category = 'normal'"
            rows = conn.execute(
                f'SELECT * FROM turns {where} ORDER BY ts ASC, turn_seq ASC'
            ).fetchall()
    finally:
        conn.close()
    if not rows:
        return []

    doc_terms = []
    df = collections.Counter()
    texts = []
    for r in rows:
        base_text = r['prompt_clean'] if only_user else (r['prompt_clean'] + '\n' + r['answer_clean'])
        search_text = ' '.join(p for p in (r['clue'], r['summary'], base_text) if p)
        texts.append(base_text)
        tc = extract_terms(search_text, drop_stop=False)
        doc_terms.append(tc)
        df.update(tc.keys())

    n_docs = len(rows)
    idf = {t: _idf(n_docs, c) for t, c in df.items()}
    norm_q = normalize_text(q_stripped)

    scored = []
    for idx, r in enumerate(rows):
        tc = doc_terms[idx]
        score = sum(
            idf.get(k, 1.0) * min(cfg.TF_CAP, tc[k]) * cfg.TF_SCALE / (min(cfg.TF_CAP, tc[k]) + cfg.K1)
            for k in keys
            if k in tc
        )
        if len(norm_q) >= cfg.MIN_TERM and norm_q in normalize_text(texts[idx] + ' ' + r['clue']):
            score += cfg.UI_MATCH_BONUS
        if score > 0:
            scored.append((score, idx))
    scored.sort(reverse=True)

    results = []
    for rank_i, (score, idx) in enumerate(scored[:limit]):
        r = rows[idx]
        level = '热' if rank_i < cfg.UI_HOT else '温'
        excerpt = _best_excerpt(texts[idx], keys, max_len=cfg.EXCERPT)
        results.append(dict(level=level, score=score, row=dict(r), excerpt=excerpt))
    return results
