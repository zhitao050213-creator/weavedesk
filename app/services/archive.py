from __future__ import annotations

from contextlib import closing
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import threading
import uuid

import links
import paths
import store
from app.services.shared import _raw_dir_for_project, _write_json_atomic


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('归档 JSON 存在重复键，已停止写入')
        result[key] = value
    return result


def _read_object(path: Path) -> dict | None:
    # Only a missing path permits creation. A failed read must never erase history.
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    if path.is_symlink():
        raise ValueError(f'归档文件不能是符号链接：{path.name}')
    data = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique_keys)
    if not isinstance(data, dict):
        raise ValueError(f'归档文件结构无效：{path.name}')
    return data


def _read_transcript(path: Path) -> dict:
    rows = _read_object(path)
    if rows is None:
        return {}
    for key, row in rows.items():
        if (not key or not isinstance(row, list) or len(row) != 3
                or not all(isinstance(value, str) for value in row)
                or not row[0].strip() or row[1] not in ('用户', '助手', '进度')):
            raise ValueError(f'会话消息结构无效：{path.name}')
    return rows


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode('utf-8')).hexdigest()


def _receipt_path(project: dict, run_id: str) -> Path:
    key = _digest([project['id'], run_id.strip()])
    return _raw_dir_for_project(project).parent / 'runtime' / 'archive' / f'{key}.json'


def _original_pair(saved: dict, rows: dict) -> tuple[list, bool]:
    u_key, a_key = saved['prompt_key'], saved['answer_key']
    append = u_key not in rows and a_key not in rows
    if append:
        if 'pending' not in saved or saved.get('base_hash') != _digest(rows):
            raise ValueError('归档原件已改变或缺失，已暂停补写')
        pair = saved['pending']
    else:
        pair = [rows.get(u_key), rows.get(a_key)]
    if _digest(pair) != saved['pair_hash']:
        raise ValueError('归档轮次与原件冲突，已暂停补写')
    return pair, append


def _index_turn(raw_file: Path, rows: dict, prompt_key: str, answer_key: str, files: list[str]) -> str:
    # Existing links may still describe an older transcript after an interrupted append.
    links.build(raw_file, rows)
    store.sync_index(raw_file.parent)
    uid = f'{raw_file.stem}#{prompt_key}'
    with closing(store.connect(raw_file.parent)) as conn:
        indexed = conn.execute(
            'SELECT prompt_key, answer_key, prompt_raw, answer_raw FROM turns WHERE turn_uid = ?',
            (uid,),
        ).fetchone()
        expected = (prompt_key, answer_key, rows[prompt_key][2].strip(), rows[answer_key][2].strip())
        if indexed is None or tuple(indexed) != expected:
            raise ValueError('归档索引与原件不一致，请补写当前轮次')
        if files:
            conn.executemany(
                'INSERT OR IGNORE INTO turn_files(turn_uid, path) VALUES (?, ?)',
                ((uid, rel) for rel in files),
            )
            conn.commit()
    return uid


class ArchiveMixin:
    def _read_archive_receipt(self, receipt: Path) -> dict | None:
        saved = _read_object(receipt)
        if saved is None:
            return None
        sid = saved.get('session_id')
        if (not isinstance(sid, str) or not self._is_wd_session(sid)
                or sid != sid.strip() or saved.get('key') != receipt.stem):
            raise ValueError('归档凭据无效')
        return saved

    def _lookup_archive_run(self, project: dict, run_id: str) -> dict | None:
        """Return the original redacted inputs without running the model or repairing files."""
        if not run_id.strip():
            return None
        receipt = _receipt_path(project, run_id)
        raw_dir = _raw_dir_for_project(project)
        with paths.file_lock(raw_dir.parent / '.bridge.lock'):
            saved = self._read_archive_receipt(receipt)
            if saved is None:
                return None
            sid = saved['session_id']
            self._assert_session_owner(project, sid)
            pair, _ = _original_pair(saved, _read_transcript(raw_dir / f'{sid}.json'))
            return {
                # External sessions are redirected to a wd-* transcript on the first
                # append. A retry still arrives with the original external session ID.
                'session_id': saved['source_session'] or sid,
                'archive_session_id': sid,
                'prompt': pair[0][2].removeprefix(saved['prefix']),
                'answer': pair[1][2],
                'agent': saved['agent'],
                'model': saved['model'],
                'usage_dict': saved['usage'],
                'changed_files': saved['files'],
            }

    def _archive_chat_turn(
        self,
        project: dict,
        *,
        session_id: str,
        prompt: str,
        answer: str,
        agent: str,
        model: str,
        changed_files: list[str] | None = None,
        cli_scope: str | None = None,
        native_id: str = '',
        cancel_event: threading.Event | None = None,
        run_id: str = '',
        usage_dict: dict | None = None,
    ) -> tuple[str, str] | None:
        """Append once per project/run, repairing derived data on a repeated call."""
        raw_dir = _raw_dir_for_project(project)
        base = raw_dir.parent
        source_sid = (session_id or '').strip()
        project_id = project.get('id') or 'project'
        receipt = _receipt_path(project, run_id) if run_id.strip() else None
        safe_prompt = store.redact(prompt)

        with paths.file_lock(base / '.bridge.lock'):
            if cancel_event is not None and cancel_event.is_set():
                return None
            saved = self._read_archive_receipt(receipt) if receipt else None
            clean_sid = source_sid
            if saved is not None:
                clean_sid = saved['session_id']
                if (source_sid not in (saved['source_session'], clean_sid)
                        or saved['prompt_hash'] != _digest(safe_prompt)):
                    raise ValueError('run_id 与原归档请求不一致')
            elif not self._is_wd_session(clean_sid):
                slug = re.sub(r'[^a-zA-Z0-9_-]+', '-', project_id).strip('-')[:24] or 'project'
                clean_sid = f'wd-{slug}-{uuid.uuid4().hex}'

            self._assert_session_owner(project, clean_sid)
            raw_file = raw_dir / f'{clean_sid}.json'
            rows = _read_transcript(raw_file)
            if saved is None:
                next_idx = max((int(k) for k in rows if k.isdigit()), default=len(rows) - 1) + 1
                now = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
                tag = (project.get('window_tag') or '').strip()
                prefix = f'[{tag}] ' if tag and not safe_prompt.startswith(f'[{tag}]') else ''
                pair = [[now, '用户', prefix + safe_prompt], [now, '助手', store.redact(answer)]]
                files = [str(f).replace('\\', '/').strip().lstrip('/') for f in (changed_files or [])]
                saved = {
                    'session_id': clean_sid, 'source_session': source_sid,
                    'prompt_key': str(next_idx), 'answer_key': str(next_idx + 1),
                    'files': [f for f in files if f and '..' not in f.split('/')],
                    'agent': agent, 'model': model,
                    'usage': usage_dict or {}, 'prefix': prefix,
                }
                if cancel_event is not None and cancel_event.is_set():
                    return None
                if receipt:
                    # Persist the original result before raw, then discard duplicated text.
                    saved.update(key=receipt.stem, prompt_hash=_digest(safe_prompt),
                                 pair_hash=_digest(pair), pending=pair, base_hash=_digest(rows))
                    _write_json_atomic(receipt, saved)
                append = True
            else:
                pair, append = _original_pair(saved, rows)

            u_key, a_key = saved['prompt_key'], saved['answer_key']
            if append:
                rows[u_key], rows[a_key] = pair
                _write_json_atomic(raw_file, rows)
            if receipt and 'pending' in saved:
                del saved['pending']
                del saved['base_hash']
                _write_json_atomic(receipt, saved)

            uid = _index_turn(raw_file, rows, u_key, a_key, saved['files'])
            if saved['usage'].get('exact'):
                self._record_measured_usage(uid, saved['usage'], saved['agent'], saved['model'])

            # Replay must never revive a consumed native session or replace a newer binding.
            if append:
                binding = base / 'cli_sessions' / raw_file.name
                if cli_scope and native_id:
                    _write_json_atomic(binding, {
                        'scope': cli_scope, 'id': native_id, 'mtime': raw_file.stat().st_mtime_ns,
                    })
                else:
                    binding.unlink(missing_ok=True)
            return clean_sid, uid

    def _measured_usage_map(self, state: dict | None = None) -> dict[str, dict]:
        st = state if state is not None else self._load_state()
        raw = st.get('measured_usage')
        return raw if isinstance(raw, dict) else {}

    def _record_measured_usage(self, turn_uid: str, usage_dict: dict, agent: str, model: str) -> None:
        if not turn_uid or not usage_dict.get('exact'):
            return
        measured = {
            'input_tokens': int(usage_dict.get('input_tokens') or 0),
            'output_tokens': int(usage_dict.get('output_tokens') or 0),
            'total_tokens': int(usage_dict.get('total_tokens') or 0),
            'exact': True,
            'agent': agent,
            'model': model,
        }
        # Different project directories can share one application state file.
        with paths.file_lock(self.state_file.with_suffix('.usage.lock')):
            state = _read_object(self.state_file)
            if state is None or not isinstance(state.get('projects'), list):
                raise ValueError('应用状态不可用，实测用量待补写')
            usage_map = state.setdefault('measured_usage', {})
            if not isinstance(usage_map, dict):
                raise ValueError('实测用量记录格式无效')
            previous = usage_map.get(turn_uid)
            if isinstance(previous, dict) and all(previous.get(k) == v for k, v in measured.items()):
                return
            measured['recorded_at'] = dt.datetime.now().isoformat(timespec='seconds')
            usage_map[turn_uid] = measured
            self._save_state(state)
