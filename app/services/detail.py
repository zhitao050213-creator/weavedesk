from __future__ import annotations

from pathlib import Path
import associations
import paths
import store
from harness import estimate_tokens
from app.services.agent_defaults import DEFAULT_AGENT_MODELS
from app.services.shared import STATUS_LABELS, _raw_dir_for_project


class DetailMixin:
    def get_project_detail(
        self,
        project_id: str,
        session_id: str = '',
        turn_uid: str = '',
        query: str = '',
        *,
        memory_mode: str = '',
        budget_preset: str = '',
        task_intent: str = '',
        view_overrides: dict | str | None = None,
        project_history: bool = False,
    ) -> dict:
        state, project = self._find_project(project_id)
        raw_dir, conn = self._open_memory(project)
        decs = self._project_decisions(project)
        deliverables = self._project_deliverables(project, conn, decs)

        sessions_out = []
        messages_out = []
        active_sid = (session_id or '').strip()
        project_total_tokens = 0
        focus_turn_uid = (turn_uid or '').strip()
        wt_clause, wt_params = self._project_window_scope(state, project)

        if conn is not None:
            try:
                if focus_turn_uid and not active_sid:
                    row = conn.execute('SELECT session_id FROM turns WHERE turn_uid = ?', (focus_turn_uid,)).fetchone()
                    if row:
                        active_sid = row['session_id']

                if active_sid:
                    self._assert_session_owner(project, active_sid)

                sess_where = "category = 'normal' AND session_id != 'ui-user-decisions'"
                if wt_clause:
                    sess_where += f' AND {wt_clause}'
                sess_rows = conn.execute(
                    f"""
                    SELECT session_id, source, window_tag,
                           COUNT(*) AS turn_count,
                           MAX(created_at) AS last_at,
                           MAX(ts) AS last_ts
                    FROM turns
                    WHERE {sess_where}
                    GROUP BY session_id
                    ORDER BY last_ts DESC
                    LIMIT 24
                    """,
                    wt_params,
                ).fetchall()

                for sr in sess_rows:
                    first_p = conn.execute(
                        "SELECT prompt_clean FROM turns WHERE session_id = ? AND category = 'normal' ORDER BY turn_seq DESC LIMIT 1",
                        (sr['session_id'],),
                    ).fetchone()
                    title = ((first_p['prompt_clean'] if first_p else '') or sr['session_id']).strip().replace('\n', ' ')[:48]
                    sessions_out.append(
                        {
                            'session_id': sr['session_id'],
                            'title': title or sr['session_id'][-8:],
                            'source': sr['source'] or 'Unknown',
                            'window_tag': sr['window_tag'] or '通用',
                            'turn_count': sr['turn_count'],
                            'updated_at': (sr['last_at'] or '')[:19],
                        }
                    )

                if not active_sid and sessions_out:
                    active_sid = sessions_out[0]['session_id']

                measured_map = self._measured_usage_map(state)
                if active_sid or project_history:
                    if project_history:
                        scope = "session_id != 'ui-user-decisions'"
                        params = ()
                        if wt_clause:
                            scope += f' AND {wt_clause}'
                            params = wt_params
                        order = 'ts, session_id, turn_seq'
                    else:
                        scope = 'session_id = ?'
                        params = (active_sid,)
                        if wt_clause:
                            scope += f' AND {wt_clause}'
                            params += wt_params
                        order = 'turn_seq'
                    t_rows = conn.execute(
                        f"""
                        SELECT turn_uid, session_id, turn_seq, created_at, source, window_tag,
                               prompt_clean, answer_clean, clue, summary
                        FROM turns
                        WHERE category = 'normal' AND {scope}
                        ORDER BY {order}
                        """,
                        params,
                    ).fetchall()
                    for tr in t_rows:
                        m_use = measured_map.get(tr['turn_uid'])
                        if m_use and m_use.get('exact') and isinstance(m_use.get('total_tokens'), int):
                            p_tok = int(m_use.get('input_tokens') or 0)
                            a_tok = int(m_use.get('output_tokens') or 0)
                            tot_tok = int(m_use['total_tokens'])
                            tok_exact = True
                        else:
                            p_tok = estimate_tokens(tr['prompt_clean'] or '')
                            a_tok = estimate_tokens(tr['answer_clean'] or '')
                            tot_tok = p_tok + a_tok
                            tok_exact = False
                        files = associations.files(conn, tr['turn_uid'])
                        messages_out.append(
                            {
                                'turn_uid': tr['turn_uid'],
                                'session_id': tr['session_id'],
                                'turn_seq': tr['turn_seq'],
                                'created_at': (tr['created_at'] or '')[:19],
                                'source': tr['source'] or 'Unknown',
                                'window_tag': tr['window_tag'] or '通用',
                                'prompt': tr['prompt_clean'] or '',
                                'answer': tr['answer_clean'] or '',
                                'clue': tr['clue'] or '',
                                'summary': tr['summary'] or '',
                                'prompt_tokens': p_tok,
                                'answer_tokens': a_tok,
                                'est_tokens': tot_tok,
                                'token_exact': tok_exact,
                                'files': files,
                            }
                        )

                db_file = paths.db_path_for(raw_dir)
                try:
                    db_mtime = db_file.stat().st_mtime_ns
                except OSError:
                    db_mtime = 0
                tok_cache_key = f'{db_file}|{wt_clause}|{",".join(wt_params)}'
                cached_tok = self._project_tokens_cache.get(tok_cache_key)
                if cached_tok and cached_tok[0] == db_mtime and cached_tok[1] == len(measured_map):
                    project_total_tokens = cached_tok[2]
                else:
                    tok_where = "category = 'normal' AND session_id != 'ui-user-decisions'"
                    if wt_clause:
                        tok_where += f' AND {wt_clause}'
                    project_rows = conn.execute(
                        f'SELECT turn_uid, prompt_clean, answer_clean FROM turns WHERE {tok_where}',
                        wt_params,
                    )
                    project_total_tokens = 0
                    for row in project_rows:
                        m_use = measured_map.get(row['turn_uid'])
                        if m_use and m_use.get('exact') and isinstance(m_use.get('total_tokens'), int):
                            project_total_tokens += int(m_use['total_tokens'])
                        else:
                            project_total_tokens += estimate_tokens(row['prompt_clean']) + estimate_tokens(row['answer_clean'])
                    self._project_tokens_cache[tok_cache_key] = (db_mtime, len(measured_map), project_total_tokens)
            finally:
                conn.close()

        # Resolve resources with live existence check
        root = Path(project['root'])
        resources_out = []
        for res in project.get('resources') or []:
            rel = (res.get('path') or '').replace('\\', '/').strip()
            if not rel:
                continue
            fp = root / rel
            resources_out.append(
                {
                    'path': rel,
                    'label': res.get('label') or Path(rel).name,
                    'checked': bool(res.get('checked', True)),
                    'exists': fp.is_file(),
                    'size': fp.stat().st_size if fp.is_file() else 0,
                }
            )

        # Determine initial query for right-column explainable recall
        eval_query = (query or '').strip()
        selected_turn = None
        if focus_turn_uid:
            selected_turn = next((m for m in messages_out if m['turn_uid'] == focus_turn_uid), None)
        if selected_turn is None and messages_out:
            selected_turn = messages_out[-1]
        if not eval_query and selected_turn:
            eval_query = selected_turn['prompt']

        recall = self.explain_recall(
            project['id'],
            eval_query,
            current_session_id=active_sid,
            use_memory=True,
            memory_mode=memory_mode,
            budget_preset=budget_preset,
            task_intent=task_intent,
            view_overrides=view_overrides,
        )

        stale_alerts = []
        for d in decs:
            if d.get('status') == 'conflict':
                stale_alerts.append(f"决策冲突：{d.get('topic')}（{d.get('event_id')}）待裁定")
            for dep in d.get('dependencies') or []:
                if dep.get('status') in ('stale', 'conflict'):
                    stale_alerts.append(f"稿件「{dep.get('target_ref')}」前提已变更（关联 {d.get('event_id')}）")

        base_status = project.get('status', 'active')
        effective_status = 'attention' if stale_alerts else base_status
        session_tokens = sum(m['est_tokens'] for m in messages_out if m['session_id'] == active_sid)
        turn_tokens = selected_turn['est_tokens'] if selected_turn else 0

        # Build Main <-> Sub-project hierarchy for 1-click switching inside Workspace
        parent_id = project.get('parent_id') or ''
        main_id = parent_id or project['id']
        main_obj = next((p for p in state['projects'] if p['id'] == main_id), project)
        sub_objs = [p for p in state['projects'] if p.get('parent_id') == main_id]
        sub_objs.sort(key=lambda s: (s.get('code') or '99', s.get('name') or ''))
        hierarchy = {
            'is_subproject': bool(parent_id),
            'main_project': {
                'id': main_obj['id'],
                'name': main_obj['name'],
                'code': main_obj.get('code') or '00',
            },
            'subprojects': [
                {
                    'id': s['id'],
                    'name': s['name'],
                    'code': s.get('code') or '',
                    'window_tag': s.get('window_tag') or '',
                    'status': s.get('status') or 'active',
                }
                for s in sub_objs
            ],
        }

        return {
            'project': {
                'id': project['id'],
                'parent_id': parent_id,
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
                'stale_alerts': stale_alerts,
                'resources': resources_out,
            },
            'hierarchy': hierarchy,
            'agent_catalog': self._build_agent_catalog(),
            'sessions': sessions_out,
            'active_session_id': active_sid,
            'focus_turn_uid': selected_turn['turn_uid'] if selected_turn else '',
            'messages': messages_out,
            'token_counter': {
                'turn_tokens': turn_tokens,
                'session_tokens': session_tokens,
                'injected_memory_tokens': recall['budget']['used_tokens'],
                'project_total_tokens': project_total_tokens,
                'mode': '估算 Token',
            },
            'global_rules': self._active_global_rules(state),
            'decisions': decs,
            'recall': recall,
            'deliverables': deliverables,
        }

    def get_turn_detail(self, project_id: str, turn_uid: str) -> dict:
        _, project = self._find_project(project_id)
        raw_dir = _raw_dir_for_project(project)
        entry = store.get_entry(turn_uid, raw_dir)
        timeline = store.get_timeline(turn_uid, raw_dir, before=2, after=2) if 'error' not in entry else []
        return {'entry': entry, 'timeline': timeline}
