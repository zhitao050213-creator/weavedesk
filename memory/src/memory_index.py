import datetime as dt
import hashlib
import json
import sqlite3
from pathlib import Path
import config as cfg
import links
import associations
import paths
from memory_text import (
    INTERNAL_WRAPPER_RE,
    TEST_MARKERS,
    BOOTSTRAP_MARKERS,
    EXPLICIT_WINDOW_TAG_RE,
    NORM_PAIRS,
    STOP_TERMS,
    STOP_PARTICLE_CHARS,
    is_opt_out,
    is_internal_payload,
    redact,
    infer_window_tag,
    classify_turn,
    parse_timestamp,
    to_fts_tokens,
)


def _classify_version() -> str:
    payload = json.dumps(
        [INTERNAL_WRAPPER_RE.pattern, TEST_MARKERS, BOOTSTRAP_MARKERS, EXPLICIT_WINDOW_TAG_RE.pattern],
        ensure_ascii=False,
    )
    return hashlib.sha1(payload.encode('utf-8')).hexdigest()[:12]


def _fts_dict_version() -> str:
    payload = json.dumps([NORM_PAIRS, sorted(STOP_TERMS), sorted(STOP_PARTICLE_CHARS)], ensure_ascii=False)
    return hashlib.sha1(payload.encode('utf-8')).hexdigest()[:12]


def _has_fts5(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='turns_fts'"
        ).fetchone()
        return row is not None
    except sqlite3.Error:
        return False


def _ensure_fts5(conn: sqlite3.Connection) -> bool:
    try:
        conn.executescript(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(
                turn_uid UNINDEXED,
                clue_tok,
                summary_tok,
                prompt_tok,
                answer_tok,
                tokenize = 'unicode61'
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts_vocab USING fts5vocab(turns_fts, row);
            """
        )
        return True
    except sqlite3.OperationalError:
        return False


def refresh_corpus_meta(conn: sqlite3.Connection) -> None:
    """Cache normal turn count & average searchable length in meta table for O(1) query lookup."""
    row = conn.execute(
        f"SELECT COUNT(*) AS n, AVG(MAX({cfg.MIN_DOC}, LENGTH(clue) + LENGTH(summary) + LENGTH(prompt_clean) + LENGTH(answer_clean))) AS avg_len "
        "FROM turns WHERE category = 'normal'"
    ).fetchone()
    n_docs = int(row['n'] or 0)
    avg_len = float(row['avg_len'] or cfg.DEFAULT_AVG)
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('n_docs', ?)", (str(n_docs),))
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('avg_len', ?)", (f'{avg_len:.4f}',))


def upsert_fts_turn(conn: sqlite3.Connection, turn_uid: str) -> None:
    """Refresh a single turn's FTS5 row (e.g. after offline small-model enrichment)."""
    if not _has_fts5(conn):
        return
    conn.execute('DELETE FROM turns_fts WHERE turn_uid = ?', (turn_uid,))
    r = conn.execute(
        "SELECT turn_uid, category, clue, summary, prompt_clean, answer_clean FROM turns WHERE turn_uid = ?",
        (turn_uid,),
    ).fetchone()
    if r and r['category'] == 'normal':
        conn.execute(
            'INSERT INTO turns_fts(turn_uid, clue_tok, summary_tok, prompt_tok, answer_tok) VALUES (?, ?, ?, ?, ?)',
            (
                r['turn_uid'],
                to_fts_tokens(r['clue']),
                to_fts_tokens(r['summary']),
                to_fts_tokens(r['prompt_clean']),
                to_fts_tokens(r['answer_clean']),
            ),
        )


def rebuild_fts(conn: sqlite3.Connection) -> int:
    """Rebuild entire turns_fts from normal turns (triggered on first upgrade or NORM_PAIRS/STOP_TERMS change)."""
    if not _ensure_fts5(conn):
        return 0
    conn.execute('DELETE FROM turns_fts')
    rows = conn.execute(
        "SELECT turn_uid, clue, summary, prompt_clean, answer_clean FROM turns WHERE category = 'normal'"
    ).fetchall()
    batch = [
        (
            r['turn_uid'],
            to_fts_tokens(r['clue']),
            to_fts_tokens(r['summary']),
            to_fts_tokens(r['prompt_clean']),
            to_fts_tokens(r['answer_clean']),
        )
        for r in rows
    ]
    if batch:
        conn.executemany(
            'INSERT INTO turns_fts(turn_uid, clue_tok, summary_tok, prompt_tok, answer_tok) VALUES (?, ?, ?, ?, ?)',
            batch,
        )
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('fts_dict_ver', ?)",
        (_fts_dict_version(),),
    )
    refresh_corpus_meta(conn)
    return len(batch)


def db_path_for(raw_dir: Path) -> Path:
    return paths.db_path_for(raw_dir)


def connect(raw_dir: Path) -> sqlite3.Connection:
    path = db_path_for(raw_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            source TEXT NOT NULL,
            window_tag TEXT NOT NULL,
            file_mtime_ns INTEGER NOT NULL,
            file_size INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS turns (
            turn_uid TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            source TEXT NOT NULL,
            window_tag TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            turn_seq INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            ts REAL NOT NULL,
            period_id TEXT NOT NULL,
            category TEXT NOT NULL,
            prompt_key TEXT NOT NULL,
            answer_key TEXT NOT NULL,
            prompt_raw TEXT NOT NULL,
            answer_raw TEXT NOT NULL,
            prompt_clean TEXT NOT NULL,
            answer_clean TEXT NOT NULL,
            next_user_clean TEXT NOT NULL,
            prev_turn_uid TEXT NOT NULL,
            clue TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            content_hash TEXT NOT NULL,
            enriched_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS periods (
            period_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            source TEXT NOT NULL,
            window_tag TEXT NOT NULL,
            category TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            end_ts REAL NOT NULL,
            turn_count INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS decisions (
            event_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL DEFAULT 'default',
            topic TEXT NOT NULL,
            actor TEXT NOT NULL,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL,
            replaces TEXT NOT NULL DEFAULT '',
            source_file TEXT NOT NULL,
            message_id TEXT NOT NULL,
            quote TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS entity_edges (
            src TEXT NOT NULL, rel TEXT NOT NULL, dst TEXT NOT NULL, source_turn_uid TEXT NOT NULL,
            PRIMARY KEY(src, rel, dst)
        );
        CREATE INDEX IF NOT EXISTS edge_evidence ON entity_edges(source_turn_uid);
        CREATE TRIGGER IF NOT EXISTS clear_edges AFTER DELETE ON turns
        BEGIN DELETE FROM entity_edges WHERE source_turn_uid=OLD.turn_uid; END;
        CREATE TABLE IF NOT EXISTS decision_deps (
            decision_id TEXT NOT NULL, target_type TEXT NOT NULL, target_ref TEXT NOT NULL,
            status TEXT NOT NULL, PRIMARY KEY(decision_id, target_type, target_ref)
        );
        CREATE INDEX IF NOT EXISTS deps_ref ON decision_deps(target_ref);
        CREATE TABLE IF NOT EXISTS turn_files (
            turn_uid TEXT NOT NULL, path TEXT NOT NULL, PRIMARY KEY(turn_uid, path)
        );
        CREATE INDEX IF NOT EXISTS files_path ON turn_files(path);
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id);
        CREATE INDEX IF NOT EXISTS idx_turns_category ON turns(category);
        CREATE INDEX IF NOT EXISTS idx_turns_period ON turns(period_id);
        CREATE INDEX IF NOT EXISTS idx_turns_recent ON turns(category, window_tag, ts DESC, turn_seq DESC);
        CREATE INDEX IF NOT EXISTS idx_turns_period_cat ON turns(period_id, category);
        CREATE INDEX IF NOT EXISTS idx_periods_category ON periods(category);
        CREATE INDEX IF NOT EXISTS idx_decisions_topic ON decisions(topic);
        """
    )
    _ensure_fts5(conn)
    return conn


def sync_index(raw_dir: Path) -> dict:
    """Incrementally sync raw JSON conversation files and link chains into SQLite."""
    conn = connect(raw_dir)
    changed = set()
    stats = {'scanned': 0, 'updated': 0, 'removed': 0}
    try:
        existing = {
            row['filename']: (row['file_mtime_ns'], row['file_size'], row['session_id'])
            for row in conn.execute(
                'SELECT filename, file_mtime_ns, file_size, session_id FROM sessions'
            )
        }
        cached_enrich = {
            row['content_hash']: (row['clue'], row['summary'], row['enriched_at'])
            for row in conn.execute(
                "SELECT content_hash, clue, summary, enriched_at FROM turns WHERE clue != '' OR summary != ''"
            )
        }
        live_files = sorted(raw_dir.glob('*.json'))
        live_names = {f.name for f in live_files}

        has_fts = _has_fts5(conn)

        for fname, (_, _, sid) in existing.items():
            if fname not in live_names:
                changed.add(sid)
                if has_fts:
                    conn.execute(
                        'DELETE FROM turns_fts WHERE turn_uid IN (SELECT turn_uid FROM turns WHERE session_id = ?)',
                        (sid,),
                    )
                conn.execute('DELETE FROM turns WHERE session_id = ?', (sid,))
                conn.execute('DELETE FROM periods WHERE session_id = ?', (sid,))
                conn.execute('DELETE FROM sessions WHERE session_id = ?', (sid,))
                stats['removed'] += 1

        cur_cls_row = conn.execute("SELECT value FROM meta WHERE key = 'classify_ver'").fetchone()
        want_cls_ver = _classify_version()
        force_rescan = (cur_cls_row['value'] if cur_cls_row else '') != want_cls_ver

        now_iso = dt.datetime.now().isoformat(timespec='seconds')
        for f in live_files:
            stats['scanned'] += 1
            st = f.stat()
            prev = existing.get(f.name)
            link_file = links.location(f)
            link_mtime = link_file.stat().st_mtime_ns if link_file.exists() else 0
            combined_mtime = max(st.st_mtime_ns, link_mtime)
            if not force_rescan and prev and prev[0] == combined_mtime and prev[1] == st.st_size:
                continue

            rows = json.loads(f.read_text(encoding='utf-8'))
            if not link_file.exists():
                chain = links.build(f, rows)
            else:
                chain = json.loads(link_file.read_text(encoding='utf-8'))

            sid = f.stem
            changed.add(sid)
            if sid.startswith('agy-'):
                source = 'Antigravity'
            elif sid.startswith('dsh-md-'):
                source = 'DSH档案'
            elif sid.startswith('dsh-'):
                source = 'DSH'
            elif sid.startswith('wd-'):
                source = 'WeaveDesk'
            else:
                source = 'Codex'
            window_tag = infer_window_tag(rows, session_id=sid)

            if has_fts:
                conn.execute(
                    'DELETE FROM turns_fts WHERE turn_uid IN (SELECT turn_uid FROM turns WHERE session_id = ?)',
                    (sid,),
                )
            conn.execute('DELETE FROM turns WHERE session_id = ?', (sid,))
            conn.execute('DELETE FROM periods WHERE session_id = ?', (sid,))

            period_idx = 0
            cur_period_id = ''
            cur_period_cat = ''
            cur_period_start = ''
            cur_period_end = ''
            cur_period_end_ts = 0.0
            cur_period_count = 0
            period_rows = []
            prev_uid = ''

            def flush_period():
                nonlocal cur_period_id, cur_period_count
                if cur_period_id and cur_period_count > 0:
                    period_rows.append(
                        (
                            cur_period_id,
                            sid,
                            source,
                            window_tag,
                            cur_period_cat,
                            cur_period_start,
                            cur_period_end,
                            cur_period_end_ts,
                            cur_period_count,
                        )
                    )

            for seq, t in enumerate(chain):
                p_keys = [k for k in t.get('prompts', []) if k in rows]
                a_keys = [k for k in t.get('answers', []) if k in rows]
                n_keys = [k for k in t.get('next_user', []) if k in rows]

                p_raw = '\n'.join(rows[k][2] for k in p_keys).strip()
                a_raw = '\n'.join(rows[k][2] for k in a_keys).strip()
                n_raw = '\n'.join(rows[k][2] for k in n_keys).strip()

                ts_key = a_keys[-1] if a_keys else (p_keys[0] if p_keys else None)
                created_at = rows[ts_key][0] if ts_key else ''
                ts_val = parse_timestamp(created_at)

                cat = classify_turn(p_raw, a_raw)
                p_clean = redact(p_raw)
                a_clean = redact(a_raw)
                n_clean = '' if (is_opt_out(n_raw) or is_internal_payload(n_raw)) else redact(n_raw)

                need_new_period = (
                    not cur_period_id
                    or cat != cur_period_cat
                    or cur_period_count >= cfg.PERIOD_TURNS
                    or (
                        ts_val > 0
                        and cur_period_end_ts > 0
                        and abs(ts_val - cur_period_end_ts) > cfg.PERIOD_SECONDS
                    )
                )
                if need_new_period:
                    flush_period()
                    period_idx += 1
                    cur_period_id = f'{sid}:p{period_idx:03d}'
                    cur_period_cat = cat
                    cur_period_start = created_at
                    cur_period_end = created_at
                    cur_period_end_ts = ts_val
                    cur_period_count = 0

                cur_period_end = created_at or cur_period_end
                cur_period_end_ts = max(cur_period_end_ts, ts_val)
                cur_period_count += 1

                turn_id = str(t.get('turn', seq))
                turn_uid = f'{sid}#{turn_id}'
                chash = hashlib.sha1((p_raw + '\x00' + a_raw).encode('utf-8')).hexdigest()
                clue, summary, enriched_at = cached_enrich.get(chash, ('', '', ''))

                conn.execute(
                    """
                    INSERT OR REPLACE INTO turns (
                        turn_uid, session_id, filename, source, window_tag, turn_id, turn_seq,
                        created_at, ts, period_id, category, prompt_key, answer_key,
                        prompt_raw, answer_raw, prompt_clean, answer_clean, next_user_clean,
                        prev_turn_uid, clue, summary, content_hash, enriched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        turn_uid,
                        sid,
                        f.name,
                        source,
                        window_tag,
                        turn_id,
                        seq,
                        created_at,
                        ts_val,
                        cur_period_id,
                        cat,
                        p_keys[0] if p_keys else '',
                        a_keys[-1] if a_keys else '',
                        p_raw,
                        a_raw,
                        p_clean,
                        a_clean,
                        n_clean,
                        prev_uid,
                        clue,
                        summary,
                        chash,
                        enriched_at,
                    ),
                )
                if has_fts and cat == 'normal':
                    conn.execute(
                        'INSERT INTO turns_fts(turn_uid, clue_tok, summary_tok, prompt_tok, answer_tok) VALUES (?, ?, ?, ?, ?)',
                        (
                            turn_uid,
                            to_fts_tokens(clue),
                            to_fts_tokens(summary),
                            to_fts_tokens(p_clean),
                            to_fts_tokens(a_clean),
                        ),
                    )
                prev_uid = turn_uid

            flush_period()
            conn.executemany(
                """
                INSERT OR REPLACE INTO periods (
                    period_id, session_id, source, window_tag, category, start_at, end_at, end_ts, turn_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                period_rows,
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO sessions (
                    session_id, filename, source, window_tag, file_mtime_ns, file_size, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (sid, f.name, source, window_tag, combined_mtime, st.st_size, now_iso),
            )
            stats['updated'] += 1

        if force_rescan:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('classify_ver', ?)", (want_cls_ver,))

        associations.refresh(conn, changed)
        if has_fts:
            cur_ver_row = conn.execute("SELECT value FROM meta WHERE key = 'fts_dict_ver'").fetchone()
            cur_ver = cur_ver_row['value'] if cur_ver_row else ''
            normal_cnt = conn.execute("SELECT COUNT(*) FROM turns WHERE category = 'normal'").fetchone()[0]
            fts_cnt = conn.execute('SELECT COUNT(*) FROM turns_fts').fetchone()[0]
            if cur_ver != _fts_dict_version() or fts_cnt != normal_cnt:
                rebuild_fts(conn)
            elif stats['updated'] or stats['removed'] or not conn.execute("SELECT 1 FROM meta WHERE key = 'n_docs'").fetchone():
                refresh_corpus_meta(conn)
        elif stats['updated'] or stats['removed']:
            refresh_corpus_meta(conn)

        conn.commit()
    finally:
        conn.close()
    return stats
