from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import threading
import paths
import store
from harness import RunRequest, RunResult, UsageStats
from contextlib import contextmanager
from app.services.shared import _raw_dir_for_project, _safe_read_json


class ConversationsMixin:
    def _recent_session_history(self, project: dict, session_id: str, limit: int = 4) -> list[dict]:
        if not session_id:
            return []
        try:
            self._assert_session_owner(project, session_id)
        except ValueError:
            return []
        clause, params = self._project_window_scope(self._load_state(), project)
        scope = f' AND {clause}' if clause else ''
        _, conn = self._open_memory(project)
        if conn is None:
            return []
        try:
            rows = conn.execute(
                f"""
                SELECT prompt_clean, answer_clean
                FROM turns
                WHERE session_id = ? AND category = 'normal'{scope}
                ORDER BY turn_seq DESC
                LIMIT ?
                """,
                (session_id, *params, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        finally:
            conn.close()

        history: list[dict] = []
        for r in reversed(rows):
            q = (r['prompt_clean'] or '').strip()
            a = (r['answer_clean'] or '').strip()
            if q:
                history.append({'role': 'user', 'content': q[:1200]})
            if a:
                history.append({'role': 'assistant', 'content': a[:1800]})
        return history

    def _claim_cli_session(self, project, req, persist, use_memory):
        """Consume a binding once. Only a completed archive can publish it again."""
        if not persist or not use_memory or req.agent not in ('Codex', 'DSH', 'Antigravity'):
            return None
        raw = _raw_dir_for_project(project)
        scope = [
            req.project_id,
            req.workspace_root,
            req.agent,
            req.model,
            req.reasoning_effort,
            req.system_prompt,
            req.global_rules,
            req.pinned_decisions,
            req.resources,
        ]
        key = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
        if not re.fullmatch(r'wd-[a-zA-Z0-9._-]{3,80}', req.session_id):
            return key
        transcript = raw / f'{req.session_id}.json'
        binding = raw.parent / 'cli_sessions' / transcript.name
        if not binding.is_file() or not transcript.is_file():
            return key
        with paths.file_lock(raw.parent / '.bridge.lock'):
            saved = _safe_read_json(binding, {})
            binding.unlink(missing_ok=True)
            if isinstance(saved, dict) and saved.get('scope') == key and (
                saved.get('mtime') == transcript.stat().st_mtime_ns
            ):
                native_id = saved.get('id')
                if isinstance(native_id, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{1,127}', native_id):
                    req.native_session_id = native_id
        return key

    @contextmanager
    def _guard_chat_run(self, project, run_id):
        """Serialize matching retries across workers without locking unrelated conversations."""
        if not run_id:
            yield
            return
        digest = hashlib.sha256(json.dumps([project['id'], run_id]).encode()).hexdigest()
        lock = _raw_dir_for_project(project).parent / 'runtime' / 'locks' / (digest + '.lock')
        with paths.file_lock(lock):
            yield

    def _prepare_chat(self, payload):
        project_id = (payload.get('project_id') or 'weavedesk').strip()
        _, project = self._find_project(project_id)

        prompt = str(payload.get('prompt') or payload.get('query') or '').strip()
        if not prompt:
            raise ValueError('提问内容不能为空')

        agent = str(payload.get('agent') or project.get('active_agent') or 'Ollama').strip()
        model = str(payload.get('model') or project.get('active_model') or '').strip()
        effort = (
            str(payload.get('reasoning_effort') or '').strip().lower()
            if 'reasoning_effort' in payload
            else str(project.get('reasoning_effort') or '').strip().lower()
        )
        session_id = str(payload.get('session_id') or '').strip()
        use_memory = bool(payload.get('use_memory', True))
        persist = bool(payload.get('persist', True))
        memory_mode = str(payload.get('memory_mode') or '')
        budget_preset = str(payload.get('budget_preset') or '')
        task_intent = str(payload.get('task_intent') or '')
        view_overrides = payload.get('view_overrides')
        readback_enabled = self._prepare_memory_reader(payload, agent, prompt, use_memory)

        recall = self.explain_recall(
            project_id,
            prompt,
            current_session_id=session_id,
            use_memory=use_memory,
            memory_mode='dynamic' if readback_enabled else memory_mode,
            budget_preset='compact' if readback_enabled else budget_preset,
            task_intent=task_intent,
            view_overrides=view_overrides,
        )
        recalled_memories: list[dict] = []
        if use_memory:
            for item in recall.get('hot') or []:
                recalled_memories.append(dict(item, tier='热记忆'))
            for item in recall.get('warm') or []:
                recalled_memories.append(dict(item, tier='温记忆'))

        resources = self._collect_checked_resources(project_id, project)
        history = self._recent_session_history(project, session_id, limit=4)

        req = RunRequest(
            prompt=prompt,
            agent=agent,
            model=model,
            project_id=project_id,
            session_id=session_id,
            workspace_root=str(project.get('root') or ''),
            reasoning_effort=effort,
            history=history,
            global_rules=recall.get('pinned_global_rules') or [],
            pinned_decisions=recall.get('pinned_decisions') or [],
            recalled_memories=recalled_memories,
            resources=resources,
            temperature=payload.get('temperature'),
            max_tokens=payload.get('max_tokens'),
            timeout=payload.get('timeout'),
            thinking=payload.get('thinking') if isinstance(payload.get('thinking'), bool) else None,
        )
        self._attach_memory_reader(req, project, readback_enabled)
        return project, req, recall, persist, use_memory

    def run_chat_turn(self, payload: dict) -> dict:
        for event in self._chat_events(payload, streaming=False):
            if event['type'] == 'done':
                event.pop('type')
                return event
        raise RuntimeError('模型没有返回完整结果')

    def _format_chat_turn_response(
        self,
        *,
        project: dict,
        prompt: str,
        result,
        recall: dict,
        resources: list[dict],
        saved_session_id: str,
        turn_uid: str,
        persist: bool,
    ) -> dict:
        usage_dict = result.usage.to_dict()
        turn_entry = {
            'turn_uid': turn_uid,
            'session_id': saved_session_id,
            'created_at': dt.datetime.now().isoformat(timespec='seconds'),
            'source': f'{result.agent} / {result.model}',
            'window_tag': project.get('window_tag') or '实时对话',
            'prompt': store.redact(prompt),
            'answer': store.redact(result.answer),
            'reasoning': store.redact(result.reasoning) if result.reasoning else '',
            'files': list(result.changed_files),
            'est_tokens': usage_dict['total_tokens'],
            'token_exact': bool(usage_dict['exact']),
            'usage': usage_dict,
            'latency_ms': result.latency_ms,
            'persisted': persist,
        }
        return {
            'turn': turn_entry,
            'result': result.to_dict(),
            'recall': recall,
            'session_id': saved_session_id,
            'changed_files': list(result.changed_files),
            'resources_used': [r['path'] for r in resources],
            'token_counter': {
                'turn_tokens': usage_dict['total_tokens'],
                'input_tokens': usage_dict['input_tokens'],
                'output_tokens': usage_dict['output_tokens'],
                'exact': usage_dict['exact'],
                'injected_memory_tokens': recall.get('budget', {}).get('used_tokens', 0),
                'cache_read_tokens': int(result.raw_meta.get('cache_read_tokens') or 0),
                'resumed': bool(result.raw_meta.get('resumed')),
            },
        }

    def run_chat_turn_stream(self, payload: dict, cancel_event: threading.Event | None = None):
        yield from self._chat_events(payload, streaming=True, cancel_event=cancel_event)

    def _chat_events(self, payload, *, streaming, cancel_event=None):
        if cancel_event is not None and cancel_event.is_set():
            yield {'type': 'cancelled', 'partial': ''}
            return
        project, req, recall, persist, use_memory = self._prepare_chat(payload)
        run_id = str(payload.get('run_id') or '').strip() if persist else ''
        if run_id and not re.fullmatch(r'[a-zA-Z0-9._-]{1,128}', run_id):
            raise ValueError('无效的 run_id')
        if streaming:
            yield {
                'type': 'meta', 'recall': recall, 'run_id': run_id,
                'resources_used': [r['path'] for r in req.resources],
                'agent': req.agent, 'model': req.model,
            }
        with self._guard_chat_run(project, run_id):
            if cancel_event is not None and cancel_event.is_set():
                yield {'type': 'cancelled', 'partial': ''}
                return
            previous = self._lookup_archive_run(project, run_id) if run_id else None
            cli_scope = None
            if previous is not None:
                result = self._replay_chat_result(req, previous)
            else:
                cli_scope = self._claim_cli_session(project, req, persist, use_memory)
                if streaming:
                    result = yield from self._stream_result(req, cancel_event)
                    if result is None:
                        return
                else:
                    result = self.harness.run(req)

            sid = req.session_id
            turn_uid = f'live-{int(dt.datetime.now().timestamp() * 1000)}'
            if persist:
                archived = self._archive_chat_turn(
                    project, session_id=sid, prompt=req.prompt, answer=result.answer,
                    agent=result.agent, model=result.model, changed_files=result.changed_files,
                    cli_scope=cli_scope, native_id=result.raw_meta.get('native_session_id'),
                    cancel_event=cancel_event, run_id=run_id, usage_dict=result.usage.to_dict(),
                )
                if archived is None:
                    yield {'type': 'cancelled', 'partial': result.answer}
                    return
                sid, turn_uid = archived
                if use_memory and recall.get('memory_mode') == 'dynamic':
                    self._record_session_seen_levels(project, sid, recall)

            response = self._format_chat_turn_response(
                project=project, prompt=req.prompt, result=result, recall=recall,
                resources=req.resources, saved_session_id=sid, turn_uid=turn_uid, persist=persist,
            )
        yield dict(response, type='done', run_id=run_id, replayed=previous is not None)

    @staticmethod
    def _replay_chat_result(req, previous):
        allowed_sessions = {previous['session_id'], previous.get('archive_session_id') or ''}
        if previous['prompt'] != store.redact(req.prompt) or (
            req.session_id and req.session_id not in allowed_sessions
        ):
            raise ValueError('run_id 已用于其他会话或提问')
        return RunResult(
            answer=previous['answer'], agent=previous['agent'], model=previous['model'],
            provider='archive', usage=UsageStats(**(previous.get('usage_dict') or {})),
            changed_files=previous.get('changed_files') or [],
        )

    def _stream_result(self, req, cancel_event):
        for ev in self.harness.run_stream(req, cancel_event=cancel_event):
            ev_type = ev.get('type')
            if ev_type == 'cancelled':
                yield ev
                return
            if cancel_event is not None and cancel_event.is_set():
                yield {'type': 'cancelled', 'partial': ''}
                return
            if ev_type in ('delta', 'reasoning', 'status', 'permission_auto', 'permission_request', 'permission_resolved'):
                yield ev
            elif ev_type == 'done':
                return ev['result']

    def resolve_chat_permission(self, request_id: str, option_id: str) -> dict:
        return self.harness.resolve_permission(request_id, option_id)
