from __future__ import annotations

import collections
import datetime as dt
import os
import sqlite3
from contextlib import closing
from pathlib import Path
import config as cfg
import paths
import store
from harness import estimate_tokens
from app.services.agent_defaults import DEFAULT_AGENT_MODELS
from app.services.shared import (
    STATUS_LABELS,
    DELIVERABLE_STATUS_LABELS,
    _safe_iso_date,
    _raw_dir_for_project,
    _safe_read_json,
)


class OverviewMixin:
    def _project_deliverables(self, project: dict, conn: sqlite3.Connection | None, decs: list[dict]) -> list[dict]:
        root = Path(project['root'])
        by_path: dict[str, dict] = {}

        # 1. Decision dependencies (highest signal: carry stale/conflict alerts)
        for d in decs:
            for dep in d.get('dependencies') or []:
                ref = (dep.get('target_ref') or '').replace('\\', '/').strip()
                if not ref:
                    continue
                st = dep.get('status') or 'current'
                entry = by_path.setdefault(
                    ref,
                    {
                        'path': ref,
                        'source': 'decision_dep',
                        'source_label': '决策绑定稿件',
                        'status': st,
                        'status_label': DELIVERABLE_STATUS_LABELS.get(st, st),
                        'linked_decision': d.get('event_id', ''),
                        'linked_topic': d.get('topic', ''),
                        'linked_turn_uid': '',
                        'updated_at': d.get('occurred_at', '')[:19],
                    },
                )
                if st in ('conflict', 'stale'):
                    entry['status'] = st
                    entry['status_label'] = DELIVERABLE_STATUS_LABELS.get(st, st)
                    entry['linked_decision'] = d.get('event_id', '')
                    entry['linked_topic'] = d.get('topic', '')

        # 2. V0.5 turn_files (verified file edits captured by Stop hook)
        if conn is not None:
            try:
                rows = conn.execute(
                    """
                    SELECT tf.path, tf.turn_uid, t.created_at, t.source
                    FROM turn_files tf
                    LEFT JOIN turns t ON t.turn_uid = tf.turn_uid
                    ORDER BY COALESCE(t.ts, 0) DESC, tf.path ASC
                    LIMIT 30
                    """
                ).fetchall()
                for r in rows:
                    rel = (r['path'] or '').replace('\\', '/').strip()
                    if not rel:
                        continue
                    if rel in by_path:
                        if not by_path[rel]['linked_turn_uid']:
                            by_path[rel]['linked_turn_uid'] = r['turn_uid']
                        continue
                    by_path[rel] = {
                        'path': rel,
                        'source': 'turn_files',
                        'source_label': f"AI 交付 ({r['source'] or 'Hook'})",
                        'status': 'current',
                        'status_label': '已核实改动',
                        'linked_decision': '',
                        'linked_topic': '',
                        'linked_turn_uid': r['turn_uid'] or '',
                        'updated_at': (r['created_at'] or '')[:19],
                    }
            except sqlite3.OperationalError:
                pass

        # 3. Fallback: recently modified project deliverables so new/fresh workspaces aren't empty
        if len(by_path) < 4 and root.is_dir():
            ignore_dirs = {'.git', '.local-memory', '.worktrees', '__pycache__', '.venv', 'node_modules'}
            candidates = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in ignore_dirs and not d.startswith('.')]
                for fn in filenames:
                    if fn.startswith('.') or fn.endswith(('.pyc', '.sqlite', '.sqlite-wal', '.sqlite-shm')):
                        continue
                    fp = Path(dirpath) / fn
                    try:
                        mtime = fp.stat().st_mtime
                    except OSError:
                        continue
                    rel = fp.relative_to(root).as_posix()
                    candidates.append((mtime, rel))
            candidates.sort(reverse=True)
            for mtime, rel in candidates[:6]:
                if rel in by_path:
                    continue
                by_path[rel] = {
                    'path': rel,
                    'source': 'workspace',
                    'source_label': '工作区文件',
                    'status': 'current',
                    'status_label': '工作区最新',
                    'linked_decision': '',
                    'linked_topic': '',
                    'linked_turn_uid': '',
                    'updated_at': dt.datetime.fromtimestamp(mtime).isoformat(timespec='seconds'),
                }
                if len(by_path) >= 8:
                    break

        out = []
        for rel, item in by_path.items():
            full = root / rel
            item['exists'] = full.is_file()
            if item['exists'] and not item['updated_at']:
                try:
                    item['updated_at'] = dt.datetime.fromtimestamp(full.stat().st_mtime).isoformat(timespec='seconds')
                except OSError:
                    pass
            out.append(item)

        priority = {'conflict': 0, 'stale': 1, 'current': 2}
        out.sort(key=lambda x: (priority.get(x['status'], 2), x['source'] != 'decision_dep', x['source'] != 'turn_files', -(len(x['updated_at']) > 0), x['updated_at']), reverse=False)
        # Keep urgent status first, otherwise most recently updated first
        urgent = [x for x in out if x['status'] in ('conflict', 'stale')]
        normal = sorted([x for x in out if x['status'] not in ('conflict', 'stale')], key=lambda x: x.get('updated_at') or '', reverse=True)
        return (urgent + normal)[:12]

    def _collect_project_card(
        self,
        project: dict,
        *,
        sub_window_tags: set[str] | None = None,
        shared_ctx: dict | None = None,
        measured_map: dict | None = None,
    ) -> tuple[dict, list[dict], list[dict], list[dict], list[dict]]:
        if shared_ctx is not None:
            raw_dir = shared_ctx['raw_dir']
            conn = store.connect(raw_dir) if shared_ctx['has_db'] else None
            decs = shared_ctx['decs']
            deliverables = shared_ctx['deliverables']
        else:
            raw_dir, conn = self._open_memory(project)
            decs = self._project_decisions(project)
            deliverables = self._project_deliverables(project, conn, decs)

        turn_count = 0
        est_tokens = 0
        recent_turns = []
        hot_candidates = []
        daily_rows = []
        latest_turn = None

        decision_terms = set()
        for d in decs:
            if d.get('status') in ('active', 'pending', 'conflict'):
                decision_terms.update(store.extract_terms(d.get('topic', '') + ' ' + d.get('summary', ''), drop_stop=True).keys())
        decision_terms = {t for t in decision_terms if len(t) >= cfg.MIN_TERM and t not in store.WEAK_GENERIC_TERMS}

        if conn is not None:
            try:
                wt_filter = (project.get('window_tag') or '').strip() if project.get('parent_id') else ''
                if wt_filter:
                    rows = conn.execute(
                        """
                        SELECT turn_uid, session_id, period_id, source, window_tag, created_at, ts,
                               prompt_clean, answer_clean, clue, summary
                        FROM turns
                        WHERE category = 'normal' AND session_id != 'ui-user-decisions' AND window_tag = ?
                        ORDER BY ts DESC, turn_seq DESC
                        """,
                        (wt_filter,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT turn_uid, session_id, period_id, source, window_tag, created_at, ts,
                               prompt_clean, answer_clean, clue, summary
                        FROM turns
                        WHERE category = 'normal' AND session_id != 'ui-user-decisions'
                        ORDER BY ts DESC, turn_seq DESC
                        """
                    ).fetchall()
                files_by_uid: dict[str, int] = {}
                try:
                    for fr in conn.execute('SELECT turn_uid, COUNT(*) AS cnt FROM turn_files GROUP BY turn_uid').fetchall():
                        files_by_uid[fr['turn_uid']] = int(fr['cnt'])
                except sqlite3.OperationalError:
                    pass
                period_counts: dict[str, int] = {}
                try:
                    for pr in conn.execute('SELECT period_id, turn_count FROM periods').fetchall():
                        period_counts[pr['period_id']] = int(pr['turn_count'] or 1)
                except sqlite3.OperationalError:
                    pass

                turn_count = len(rows)
                if measured_map is None:
                    measured_map = self._measured_usage_map()
                latest_ts = max((float(r['ts'] or 0.0) for r in rows), default=0.0)
                for r in rows:
                    p_clean = (r['prompt_clean'] or '').strip()
                    a_clean = (r['answer_clean'] or '').strip()
                    m_use = measured_map.get(r['turn_uid'])
                    if m_use and m_use.get('exact') and isinstance(m_use.get('total_tokens'), int):
                        t_tok = int(m_use['total_tokens'])
                        tok_exact = True
                    else:
                        p_tok = estimate_tokens(p_clean)
                        a_tok = estimate_tokens(a_clean)
                        t_tok = p_tok + a_tok
                        tok_exact = False
                    est_tokens += t_tok
                    daily_rows.append((_safe_iso_date(r['created_at']), t_tok, r['source'] or 'Unknown'))

                    item = {
                        'turn_uid': r['turn_uid'],
                        'session_id': r['session_id'],
                        'project_id': project['id'],
                        'project_name': project['name'],
                        'source': r['source'] or 'Unknown',
                        'window_tag': r['window_tag'] or '通用',
                        'created_at': (r['created_at'] or '')[:19],
                        'date': _safe_iso_date(r['created_at']),
                        'prompt_preview': p_clean.replace('\n', ' ')[:110],
                        'clue': r['clue'] or '',
                        'summary': (r['summary'] or a_clean.replace('\n', ' ')[:140]),
                        'answer_chars': len(a_clean),
                        'est_tokens': t_tok,
                        'token_exact': tok_exact,
                    }
                    if len(recent_turns) < 30 and (not sub_window_tags or item['window_tag'] not in sub_window_tags):
                        recent_turns.append(item)

                    # Compute Recent Hot Memory score for Home right-column Memory Bank
                    ts_val = float(r['ts'] or 0.0)
                    age_hours = max(0.0, (latest_ts - ts_val) / 3600.0) if latest_ts > 0 and ts_val > 0 else 999.0
                    if age_hours <= 24:
                        recency = 3.2
                        recency_tag = '近 24h'
                    elif age_hours <= 72:
                        recency = 2.2
                        recency_tag = '近 3 天'
                    elif age_hours <= 168:
                        recency = 1.2
                        recency_tag = '近 7 天'
                    else:
                        recency = 0.3
                        recency_tag = '历史'

                    substance = 0.0
                    reasons = []
                    f_cnt = files_by_uid.get(r['turn_uid'], 0)
                    if f_cnt > 0:
                        substance += 2.8
                        reasons.append(f'关联 {f_cnt} 个交付文件')
                    if r['clue'] or r['summary']:
                        substance += 1.6
                        reasons.append('已提炼线索/摘要')
                    if len(a_clean) >= 600:
                        substance += 2.0
                        reasons.append('高信息密度')
                    elif len(a_clean) >= 260:
                        substance += 1.0
                        reasons.append('实质讨论')
                    if period_counts.get(r['period_id'], 1) >= 3:
                        substance += 0.8
                        reasons.append('活跃讨论周期')
                    if decision_terms:
                        row_terms = store.extract_terms(p_clean + ' ' + a_clean[:600], drop_stop=True)
                        if len(decision_terms.intersection(row_terms.keys())) >= 2:
                            substance += 1.5
                            reasons.append('呼应重要决策')

                    chatter_penalty = -3.0 if (len(a_clean) < 220 and f_cnt == 0 and not r['clue']) else 0.0
                    hot_score = round(recency + substance + chatter_penalty, 2)
                    is_hot = hot_score >= 4.5 and substance >= 2.0
                    hot_item = dict(item)
                    hot_item['memory_tier'] = 'hot' if is_hot else 'warm'
                    hot_item['memory_tier_label'] = '最近热记忆' if is_hot else '温记忆'
                    hot_item['priority'] = cfg.TIER_PRIORITY['hot' if is_hot else 'warm']
                    hot_item['hot_score'] = hot_score
                    hot_item['hot_reason'] = ' · '.join([recency_tag] + reasons[:2]) if reasons else recency_tag
                    hot_item['_ts'] = ts_val
                    hot_candidates.append(hot_item)

                if recent_turns:
                    latest_turn = recent_turns[0]
            finally:
                conn.close()

        stale_count = sum(1 for d in decs for dep in (d.get('dependencies') or []) if dep.get('status') == 'stale')
        conflict_count = sum(1 for d in decs if d.get('status') == 'conflict') + sum(
            1 for d in decs for dep in (d.get('dependencies') or []) if dep.get('status') == 'conflict'
        )
        active_dec_count = sum(1 for d in decs if d.get('status') == 'active')
        pending_dec_count = sum(1 for d in decs if d.get('status') == 'pending')

        base_status = project.get('status', 'active')
        if base_status not in ('active', 'paused'):
            base_status = 'active'
        effective_status = 'attention' if (conflict_count > 0 or stale_count > 0) else base_status

        recent_file = deliverables[0]['path'] if deliverables else ''
        recent_summary = ''
        recent_at = project.get('updated_at') or project.get('created_at') or ''
        recent_source = ''
        if latest_turn:
            recent_summary = latest_turn['prompt_preview'] or latest_turn['summary']
            recent_at = latest_turn['created_at']
            recent_source = latest_turn['source']
        elif recent_file:
            recent_summary = f'最近更新文件：{recent_file}'
            recent_at = deliverables[0].get('updated_at') or recent_at

        card = {
            'id': project['id'],
            'parent_id': project.get('parent_id') or '',
            'code': project.get('code') or '',
            'window_tag': project.get('window_tag') or '',
            'name': project['name'],
            'root': project['root'],
            'data_dir': project['data_dir'],
            'template': project.get('template', '通用研究'),
            'status': base_status,
            'effective_status': effective_status,
            'status_label': STATUS_LABELS.get(effective_status, '进行中'),
            'active_agent': project.get('active_agent') or 'Antigravity',
            'active_model': project.get('active_model') or DEFAULT_AGENT_MODELS['Antigravity'][0],
            'reasoning_effort': project.get('reasoning_effort') or 'medium',
            'blocker': project.get('blocker', ''),
            'next_todo': project.get('next_todo', ''),
            'stats': {
                'turn_count': turn_count,
                'decision_count': len(decs),
                'active_decision_count': active_dec_count,
                'pending_decision_count': pending_dec_count,
                'stale_count': stale_count,
                'conflict_count': conflict_count,
                'deliverable_count': len(deliverables),
                'estimated_tokens': est_tokens,
            },
            'recent_activity': {
                'summary': recent_summary or '尚无对话记录，点此进入开始第一轮协作',
                'updated_at': recent_at[:19],
                'source': recent_source,
                'recent_file': recent_file,
                'latest_turn_uid': latest_turn['turn_uid'] if latest_turn else '',
                'latest_session_id': latest_turn['session_id'] if latest_turn else '',
            },
        }
        return card, recent_turns, hot_candidates, decs, daily_rows

    def _build_calendar(self, daily_rows: list[tuple[str, int, str]], days: int = 56) -> dict:
        today = dt.date.today()
        # Align to complete weeks ending on this Sunday (or today's week) so columns are clean 7-row weeks
        end_date = today
        start_date = end_date - dt.timedelta(days=days - 1)
        # Shift start back to Monday for clean vertical week columns
        start_date -= dt.timedelta(days=start_date.weekday())

        by_day = collections.defaultdict(lambda: {'tokens': 0, 'turns': 0, 'sources': collections.Counter()})
        for d_str, tok, src in daily_rows:
            if not d_str:
                continue
            by_day[d_str]['tokens'] += tok
            by_day[d_str]['turns'] += 1
            by_day[d_str]['sources'][src] += 1

        # Compute quantile thresholds on non-zero days inside window
        cells = []
        nonzero_tokens = []
        cur = start_date
        while cur <= end_date:
            key = cur.isoformat()
            info = by_day.get(key)
            tok = info['tokens'] if info else 0
            if tok > 0:
                nonzero_tokens.append(tok)
            cells.append((cur, key, tok, info['turns'] if info else 0, dict(info['sources']) if info else {}))
            cur += dt.timedelta(days=1)

        max_tok = max(nonzero_tokens) if nonzero_tokens else 0
        sorted_nz = sorted(nonzero_tokens)

        def level_for(tok: int) -> int:
            if tok <= 0 or max_tok <= 0:
                return 0
            if len(sorted_nz) >= 4:
                q1 = sorted_nz[len(sorted_nz) // 4]
                q2 = sorted_nz[len(sorted_nz) // 2]
                q3 = sorted_nz[(len(sorted_nz) * 3) // 4]
                if tok <= q1:
                    return 1
                if tok <= q2:
                    return 2
                if tok <= q3:
                    return 3
                return 4
            ratio = tok / max_tok
            if ratio <= 0.25:
                return 1
            if ratio <= 0.5:
                return 2
            if ratio <= 0.75:
                return 3
            return 4

        weeks = []
        week_buf = []
        total_window_tokens = 0
        peak_day = None
        for d_obj, key, tok, turns, srcs in cells:
            total_window_tokens += tok
            cell = {
                'date': key,
                'weekday': d_obj.weekday(),
                'tokens': tok,
                'turns': turns,
                'level': level_for(tok),
                'sources': srcs,
            }
            if tok > 0 and (peak_day is None or tok > peak_day['tokens']):
                peak_day = {'date': key, 'tokens': tok, 'turns': turns}
            week_buf.append(cell)
            if len(week_buf) == 7:
                weeks.append(week_buf)
                week_buf = []
        if week_buf:
            weeks.append(week_buf)

        return {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'total_tokens': total_window_tokens,
            'peak_day': peak_day,
            'mode': '估算 Token（按原文字符折算，接入 Harness 后自动切精确统计）',
            'weeks': weeks,
        }

    def _system_status(self, state: dict | None = None) -> dict:
        sync_meta = _safe_read_json(self.data_dir / 'sync_meta.json', {})
        last_sync = sync_meta.get('last_sync') or {}
        catalog = self._build_agent_catalog(state)
        ollama_entry = next((a for a in catalog if a['id'] == 'Ollama'), None)
        return {
            'repo_root': str(self.repo_root),
            'data_dir': str(self.data_dir),
            'sync': {
                'configured': (self.data_dir / 'sync_config.json').is_file() or bool(last_sync),
                'status': last_sync.get('status', 'not-configured'),
                'timestamp': (last_sync.get('timestamp') or '')[:19],
                'device_id': (sync_meta.get('device_id') or '')[:10],
            },
            'agents': catalog,
            'agent_catalog': catalog,
            'ollama_online': bool(ollama_entry and ollama_entry['ready']),
            'harness': self.harness.get_public_config(),
            'memory_rules': {
                'hot_min': cfg.HOT_MIN,
                'warm_min': cfg.WARM_MIN,
                'hot_hits': cfg.HOT_HITS,
                'single_hot_min': cfg.SINGLE_HOT_MIN,
                'second_hot_min': cfg.SECOND_HOT_MIN,
                'hot_periods': cfg.HOT_PERIODS,
                'warm_periods': cfg.WARM_PERIODS,
                'context_limit': cfg.CONTEXT_LIMIT,
                'primary_answer_cap': cfg.PRIMARY_ANSWER,
                'hot_answer_cap': cfg.HOT_ANSWER,
                'warm_summary_cap': cfg.WARM_SUMMARY,
                'default_memory_mode': cfg.DEFAULT_MEMORY_MODE,
                'default_budget_preset': cfg.DEFAULT_BUDGET_PRESET,
                'budget_presets': self._budget_presets_payload(),
                'available_intents': self._available_intents_payload(),
                'view_level_labels': {str(k): v for k, v in cfg.VIEW_LEVEL_LABELS.items()},
            },
        }

    def get_home(self, q: str = '', date_filter: str = '', project_filter: str = '') -> dict:
        state = self._load_state()
        q_clean = (q or '').strip()
        date_clean = (date_filter or '').strip()
        proj_clean = (project_filter or '').strip()

        main_cards = []
        sub_cards_by_parent = collections.defaultdict(list)
        all_cards_flat = []
        per_project_latest = []
        all_hot_candidates = []
        all_decisions = []
        all_daily = []
        searched_memories = []
        seen_data_dirs = set()
        measured_map = self._measured_usage_map(state)
        shared_dir_cache: dict[tuple[str, str], dict] = {}

        for proj in state['projects']:
            is_sub = bool(proj.get('parent_id'))
            sub_tags = set() if is_sub else self._subproject_window_tags(state, proj)
            norm_dd = str(Path(proj['data_dir']).resolve()).lower()
            norm_rt = str(Path(proj['root']).resolve()).lower()
            dir_key = (norm_dd, norm_rt)
            shared_ctx = shared_dir_cache.get(dir_key)
            if shared_ctx is None:
                raw_dir_p, conn_p = self._open_memory(proj)
                try:
                    decs_p = self._project_decisions(proj)
                    deliv_p = self._project_deliverables(proj, conn_p, decs_p)
                finally:
                    if conn_p is not None:
                        conn_p.close()
                shared_ctx = {
                    'raw_dir': raw_dir_p,
                    'has_db': conn_p is not None,
                    'decs': decs_p,
                    'deliverables': deliv_p,
                }
                shared_dir_cache[dir_key] = shared_ctx

            card, recent_turns, hot_cands, decs, daily_rows = self._collect_project_card(
                proj,
                sub_window_tags=sub_tags,
                shared_ctx=shared_ctx,
                measured_map=measured_map,
            )
            all_cards_flat.append(card)
            if is_sub:
                sub_cards_by_parent[proj['parent_id']].append(card)
                continue

            main_cards.append(card)
            norm_dd = str(Path(proj['data_dir']).resolve()).lower()
            is_unique_dd = norm_dd not in seen_data_dirs
            seen_data_dirs.add(norm_dd)
            if is_unique_dd:
                all_daily.extend(daily_rows)

            if not proj_clean or proj['id'] == proj_clean:
                if is_unique_dd:
                    all_hot_candidates.extend(hot_cands)
                    all_decisions.extend(decs)

                # Pick exactly ONE latest conversation turn for this Main Project
                if date_clean:
                    day_matches = [m for m in hot_cands if m.get('date') == date_clean]
                    if day_matches:
                        day_matches.sort(key=lambda x: x.get('_ts', 0.0), reverse=True)
                        chosen = dict(day_matches[0])
                        chosen.pop('_ts', None)
                        chosen['has_conversation'] = True
                        per_project_latest.append(chosen)
                else:
                    if recent_turns:
                        chosen = dict(recent_turns[0])
                        chosen['has_conversation'] = True
                        per_project_latest.append(chosen)
                    else:
                        per_project_latest.append(
                            {
                                'turn_uid': '',
                                'session_id': '',
                                'project_id': proj['id'],
                                'project_name': proj['name'],
                                'source': proj.get('active_agent') or 'Antigravity',
                                'window_tag': proj.get('template') or '新项目',
                                'created_at': (proj.get('updated_at') or proj.get('created_at') or '')[:19],
                                'date': _safe_iso_date(proj.get('updated_at') or proj.get('created_at') or ''),
                                'prompt_preview': '尚无对话记录，点此开启第一轮协作',
                                'clue': '',
                                'summary': '',
                                'answer_chars': 0,
                                'est_tokens': 0,
                                'has_conversation': False,
                            }
                        )

                if q_clean and is_unique_dd:
                    raw_dir = _raw_dir_for_project(proj)
                    if raw_dir.is_dir() or paths.db_path_for(raw_dir).is_file():
                        hits = store.search_index(q_clean, raw_dir, limit=18)
                        tokens_by_uid = {}
                        if hits:
                            turn_uids = [hit['turn_uid'] for hit in hits]
                            placeholders = ','.join('?' for _ in turn_uids)
                            with closing(store.connect(raw_dir)) as conn:
                                rows = conn.execute(
                                    f'SELECT turn_uid, prompt_clean, answer_clean FROM turns '
                                    f'WHERE turn_uid IN ({placeholders})', turn_uids,
                                )
                                tokens_by_uid = {
                                    row['turn_uid']: estimate_tokens(row['prompt_clean']) + estimate_tokens(row['answer_clean'])
                                    for row in rows
                                }
                        for idx_h, hit in enumerate(hits):
                            hit['project_id'] = proj['id']
                            hit['project_name'] = proj['name']
                            hit['date'] = _safe_iso_date(hit.get('created_at', ''))
                            hit['est_tokens'] = tokens_by_uid.get(
                                hit['turn_uid'], estimate_tokens(hit.get('prompt_preview', ''))
                            )
                            hit['memory_tier'] = 'hot' if idx_h < 3 else 'warm'
                            hit['memory_tier_label'] = '检索热命中' if idx_h < 3 else '检索温命中'
                            hit['priority'] = cfg.TIER_PRIORITY['hot' if idx_h < 3 else 'warm']
                            hit['hot_reason'] = f'关键词「{q_clean}」匹配'
                            searched_memories.append(hit)

        for mc in main_cards:
            subs = sub_cards_by_parent.get(mc['id'], [])
            subs.sort(key=lambda s: (s.get('code') or '99', s.get('name') or ''))
            mc['subprojects'] = subs
        project_cards = main_cards

        # Active projects with conversations first (newest first), then newly created projects
        per_project_latest.sort(
            key=lambda x: (1 if x.get('has_conversation') else 0, x.get('created_at') or ''),
            reverse=True,
        )
        recent_filtered = per_project_latest

        # Global rules list (applies to ALL projects & ALL conversations, searchable on Home)
        all_global_rules = list(state.get('global_rules') or [])
        if q_clean:
            q_low = q_clean.lower()
            global_rules_out = [
                r
                for r in all_global_rules
                if q_low in (r.get('title', '') + ' ' + r.get('content', '') + ' ' + r.get('id', '')).lower()
            ]
        else:
            global_rules_out = all_global_rules

        # Decisions list (kept for project-level reference / backward compatibility)
        if q_clean:
            q_low = q_clean.lower()
            decisions_out = [
                d
                for d in all_decisions
                if q_low in (d.get('topic', '') + ' ' + d.get('summary', '') + ' ' + d.get('quote', '') + ' ' + d.get('event_id', '')).lower()
            ]
        else:
            decisions_out = all_decisions

        # Memories list: prioritize most recent Hot Memories by default (not duplicating Left raw chat!)
        if q_clean:
            memories_out = searched_memories
            if date_clean:
                memories_out = [m for m in memories_out if m.get('date') == date_clean]
        else:
            pool = [m for m in all_hot_candidates if m.get('date') == date_clean] if date_clean else all_hot_candidates
            hot_only = [m for m in pool if m.get('memory_tier') == 'hot']
            warm_only = [m for m in pool if m.get('memory_tier') != 'hot']
            # Within recent hot memories, favor highest recent heat score first (recency + deliverables + decision relevance)
            hot_only.sort(key=lambda x: (x.get('hot_score', 0.0), x.get('_ts', 0.0)), reverse=True)
            warm_only.sort(key=lambda x: (x.get('hot_score', 0.0), x.get('_ts', 0.0)), reverse=True)
            memories_out = []
            for m in (hot_only + warm_only)[:18]:
                clean_m = dict(m)
                clean_m.pop('_ts', None)
                memories_out.append(clean_m)

        # Real per-Agent turn & token aggregation across all projects
        agent_usage = collections.defaultdict(lambda: {'turns': 0, 'tokens': 0})
        for _, tok, src in all_daily:
            key = src or 'Unknown'
            agent_usage[key]['turns'] += 1
            agent_usage[key]['tokens'] += tok

        total_turns_all = sum(p['stats']['turn_count'] for p in project_cards)
        total_decisions_all = len(all_decisions)
        total_deliverables_all = sum(p['stats']['deliverable_count'] for p in project_cards)
        active_projects_cnt = sum(1 for p in project_cards if p['status'] == 'active')
        attention_projects_cnt = sum(1 for p in project_cards if p['effective_status'] == 'attention')

        total_subprojects_cnt = sum(len(p.get('subprojects') or []) for p in project_cards)

        return {
            'projects': project_cards,
            'all_projects': all_cards_flat,
            'recent_conversations': recent_filtered[:12],
            'calendar': self._build_calendar(all_daily),
            'global_rules': global_rules_out,
            'decisions': decisions_out,
            'memories': memories_out,
            'overview': {
                'active_projects': active_projects_cnt,
                'attention_projects': attention_projects_cnt,
                'total_projects': len(project_cards),
                'total_subprojects': total_subprojects_cnt,
                'total_global_rules': sum(1 for r in all_global_rules if r.get('enabled', True)),
                'total_turns': total_turns_all,
                'total_decisions': total_decisions_all,
                'total_deliverables': total_deliverables_all,
                'agent_usage': dict(agent_usage),
            },
            'filters': {
                'q': q_clean,
                'date': date_clean,
                'project_id': proj_clean,
            },
            'system': self._system_status(state),
        }
