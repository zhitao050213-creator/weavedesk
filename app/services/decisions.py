from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
import decisions
import links
import paths
from app.services.shared import (
    DECISION_STATUS_LABELS,
    _raw_dir_for_project,
    _safe_read_json,
    _write_json_atomic,
)


class DecisionsMixin:
    def _active_global_rules(self, state: dict | None = None) -> list[dict]:
        st = state if state is not None else self._load_state()
        rules = st.get('global_rules') if isinstance(st.get('global_rules'), list) else []
        return [dict(r) for r in rules if r.get('enabled', True)]

    def create_global_rule(self, payload: dict) -> dict:
        title = (payload.get('title') or '').strip()
        content = (payload.get('content') or '').strip()
        if not title:
            raise ValueError('规定标题不能为空')
        if len(content) < 4:
            raise ValueError('规定内容至少需要 4 个字符')
        state = self._load_state()
        rules = state.setdefault('global_rules', [])
        existing = {r.get('id') for r in rules}
        idx = 1
        while f'GR-{idx:02d}' in existing:
            idx += 1
        now_iso = dt.datetime.now().isoformat(timespec='seconds')
        rule = {
            'id': f'GR-{idx:02d}',
            'title': title,
            'content': content,
            'enabled': bool(payload.get('enabled', True)),
            'created_at': now_iso,
            'updated_at': now_iso,
        }
        rules.insert(0, rule)
        self._save_state(state)
        return rule

    def update_global_rule(self, rule_id: str, payload: dict) -> dict:
        state = self._load_state()
        rules = state.setdefault('global_rules', [])
        target = next((r for r in rules if r.get('id') == rule_id), None)
        if target is None:
            raise KeyError(f'找不到全局规定：{rule_id}')
        if 'title' in payload:
            t = str(payload['title'] or '').strip()
            if not t:
                raise ValueError('规定标题不能为空')
            target['title'] = t
        if 'content' in payload:
            c = str(payload['content'] or '').strip()
            if len(c) < 4:
                raise ValueError('规定内容至少需要 4 个字符')
            target['content'] = c
        if 'enabled' in payload:
            target['enabled'] = bool(payload['enabled'])
        target['updated_at'] = dt.datetime.now().isoformat(timespec='seconds')
        self._save_state(state)
        return dict(target)

    def delete_global_rule(self, rule_id: str) -> dict:
        state = self._load_state()
        rules = state.setdefault('global_rules', [])
        before = len(rules)
        state['global_rules'] = [r for r in rules if r.get('id') != rule_id]
        if len(state['global_rules']) == before:
            raise KeyError(f'找不到全局规定：{rule_id}')
        self._save_state(state)
        return {'deleted': rule_id}

    def _project_decisions(self, project: dict) -> list[dict]:
        raw_dir = _raw_dir_for_project(project)
        if not raw_dir.is_dir() and not paths.db_path_for(raw_dir).is_file():
            return []
        try:
            items = decisions.compute_states(raw_dir)
        except Exception:
            return []
        out = []
        for item in items:
            row = dict(item)
            row['project_id'] = project['id']
            row['project_name'] = project['name']
            row['status_label'] = DECISION_STATUS_LABELS.get(row.get('status', ''), row.get('status', ''))
            out.append(row)
        return out

    def _append_ui_user_evidence(self, raw_dir: Path, text: str) -> tuple[str, str]:
        """Append verbatim user decision statement to raw/ui-user-decisions.json for V0.5 hard audit."""
        raw_dir.mkdir(parents=True, exist_ok=True)
        ev_file = raw_dir / 'ui-user-decisions.json'
        rows = _safe_read_json(ev_file, {})
        if not isinstance(rows, dict):
            rows = {}
        now_utc = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        seq = len(rows) + 1
        msg_id = f"u_{dt.datetime.now().strftime('%Y%m%d%H%M%S')}_{seq}"
        while msg_id in rows:
            seq += 1
            msg_id = f"u_{dt.datetime.now().strftime('%Y%m%d%H%M%S')}_{seq}"
        rows[msg_id] = [now_utc, '用户', text]
        _write_json_atomic(ev_file, rows)
        links.build(ev_file, rows)
        return 'raw/ui-user-decisions.json', msg_id

    def _next_decision_id(self, raw_dir: Path, prefix: str = 'DEC') -> str:
        today = dt.datetime.now().strftime('%Y%m%d')
        existing = {d['event_id'] for d in decisions.compute_states(raw_dir)}
        idx = 1
        while True:
            cand = f'{prefix}-{today}-{idx:02d}'
            if cand not in existing:
                return cand
            idx += 1

    def _bind_decision_deps(self, raw_dir: Path, decision_id: str, dep_refs_raw: str) -> None:
        if not dep_refs_raw:
            return
        parts = [p.strip() for p in re.split(r'[,，\n;；]+', dep_refs_raw) if p.strip()]
        for ref in parts:
            decisions.add_dependency(raw_dir, decision_id, 'draft', ref, 'WeaveDesk-UI-User')

    def create_user_decision(self, payload: dict) -> dict:
        project_id = (payload.get('project_id') or '').strip()
        _, project = self._find_project(project_id)
        topic = (payload.get('topic') or '').strip()
        summary = (payload.get('summary') or '').strip()
        quote = (payload.get('quote') or summary).strip()
        dep_refs = (payload.get('dep_refs') or '').strip()

        if not topic:
            raise ValueError('决策主题不能为空')
        if len(summary) < 4:
            raise ValueError('决策内容至少需要 4 个字符')
        if len(quote) < 4:
            quote = summary

        raw_dir = _raw_dir_for_project(project)
        raw_dir.mkdir(parents=True, exist_ok=True)
        ev_text = f'【用户在 WeaveDesk 界面确认决策】主题：{topic}｜内容：{quote}'
        source_file, msg_id = self._append_ui_user_evidence(raw_dir, ev_text)
        event_id = self._next_decision_id(raw_dir, 'DEC')

        res = decisions.record_decision(
            raw_dir,
            event_id=event_id,
            topic=topic,
            actor='user',
            kind='confirmed',
            summary=summary,
            source_file=source_file,
            message_id=msg_id,
            quote=quote,
            recorded_by='WeaveDesk-UI-User',
        )
        self._bind_decision_deps(raw_dir, event_id, dep_refs)
        out = next((d for d in self._project_decisions(project) if d['event_id'] == event_id), res.get('decision', {}))
        return out

    def modify_user_decision(self, event_id: str, payload: dict) -> dict:
        project_id = (payload.get('project_id') or '').strip()
        _, project = self._find_project(project_id)
        raw_dir = _raw_dir_for_project(project)
        all_decs = decisions.compute_states(raw_dir)
        target = next((d for d in all_decs if d['event_id'] == event_id), None)
        if target is None:
            raise KeyError(f'找不到决策：{event_id}')

        action = (payload.get('action') or 'edit').strip().lower()
        dep_refs = (payload.get('dep_refs') or '').strip()

        if action == 'bind_dep':
            if target.get('kind') != 'confirmed' or target.get('actor') != 'user':
                raise ValueError('只能给已确认的用户决定绑定稿件依赖')
            if not dep_refs:
                raise ValueError('请填写要绑定的项目相对路径')
            self._bind_decision_deps(raw_dir, event_id, dep_refs)
            return next(d for d in self._project_decisions(project) if d['event_id'] == event_id)

        if action == 'retract':
            if target.get('status') != 'active' or target.get('kind') != 'confirmed':
                raise ValueError('仅支持撤回当前处于「现行」状态的用户决定')
            reason = (payload.get('summary') or f"撤回决定 {event_id}（{target['topic']}）").strip()
            if len(reason) < 4:
                reason = f"撤回决定 {event_id}"
            ev_text = f"【用户在 WeaveDesk 界面撤回决策】撤回 {event_id}（{target['topic']}）：{reason}"
            source_file, msg_id = self._append_ui_user_evidence(raw_dir, ev_text)
            new_id = self._next_decision_id(raw_dir, 'RET')
            decisions.record_decision(
                raw_dir,
                event_id=new_id,
                topic=target['topic'],
                actor='user',
                kind='retracted',
                replaces=event_id,
                summary=reason,
                source_file=source_file,
                message_id=msg_id,
                quote=reason,
                recorded_by='WeaveDesk-UI-User',
            )
            return next(d for d in self._project_decisions(project) if d['event_id'] == new_id)

        # Default action: 'edit' (supersede active decision OR confirm/refine pending proposal)
        new_summary = (payload.get('summary') or '').strip()
        if len(new_summary) < 4:
            raise ValueError('修改后的决策内容至少需要 4 个字符')
        new_quote = (payload.get('quote') or new_summary).strip()
        if len(new_quote) < 4:
            new_quote = new_summary

        if target.get('kind') == 'confirmed' and target.get('status') == 'active':
            # Same-topic superseding revision keeps full V0.5 audit trail & auto-marks old bound drafts stale
            topic = target['topic']
            replaces = event_id
            ev_text = f'【用户在 WeaveDesk 界面修订决策】替代 {event_id}（{topic}）：{new_quote}'
        elif target.get('kind') in ('proposal', 'fact_unverified'):
            # Confirming an AI proposal creates a new active confirmed user decision
            topic = (payload.get('topic') or target['topic']).strip() or target['topic']
            replaces = ''
            ev_text = f'【用户在 WeaveDesk 界面拍板确认】基于 {event_id}（{topic}）：{new_quote}'
        else:
            raise ValueError(f"当前决策状态为「{DECISION_STATUS_LABELS.get(target.get('status', ''), target.get('status', ''))}」，不可直接修订，请基于最新现行决定修改或新建决定")

        source_file, msg_id = self._append_ui_user_evidence(raw_dir, ev_text)
        new_id = self._next_decision_id(raw_dir, 'DEC')
        decisions.record_decision(
            raw_dir,
            event_id=new_id,
            topic=topic,
            actor='user',
            kind='confirmed',
            replaces=replaces,
            summary=new_summary,
            source_file=source_file,
            message_id=msg_id,
            quote=new_quote,
            recorded_by='WeaveDesk-UI-User',
        )
        self._bind_decision_deps(raw_dir, new_id, dep_refs)
        return next(d for d in self._project_decisions(project) if d['event_id'] == new_id)
