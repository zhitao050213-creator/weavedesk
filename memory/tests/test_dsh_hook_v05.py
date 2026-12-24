"""Synthetic DSH hook replay using an isolated v4 session fixture."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

MODULE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(MODULE), str(MODULE / 'src')]
import paths
import store

try:
    from compression import zstd
except ImportError:  # Python < 3.14 can still exercise the plain JSONL path.
    zstd = None

SID = 'session-12345678-1234-4abc-9def-123456789abc'
FOREIGN_SID = 'session-aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
SUBAGENT_SID = '11111111-2222-4333-8444-555555555555'


def _session_file(sessions, root, sid=SID):
    suffix = 'session.v4.jsonl.zstd' if zstd is not None else 'session.v4.jsonl'
    return Path(sessions) / root.name / sid / suffix


def _record(kind, seq, time, data):
    return dict(type=kind, seq=seq, time=time, data=data)


def _header(sid, cwd, depth=0):
    return dict(type='session', version=4, id=sid, createdAt=1798000000000,
                cwd=str(cwd), isSeeded=False, delegationDepth=depth, agentPreset='standard')


def _turn_one(root, sid=SID):
    t = 1798000000000
    return [
        _header(sid, root),
        _record('turn/start', 0, t + 1, dict(turn=1)),
        _record('user/message', 1, t + 2, dict(
            content=[dict(type='text', text='请把合成实验的样本量设为 480 并记住。')],
            role='user', id='u1', source=dict(kind='user'))),
        _record('user/message', 2, t + 3, dict(
            content=[dict(type='text', text='RUNTIME-NOISE-不能进入记忆')],
            role='user', id='ctx1', source=dict(kind='runtime-context'))),
        _record('assistant/message', 3, t + 4, dict(
            turn=1, step=1, message=dict(role='assistant', id='a0', content=[
                dict(type='reasoning', text='PRIVATE-THOUGHT-不能进入记忆'),
                dict(type='tool-call', id='tc1', name='pwsh', arguments='{}'),
            ]))),
        _record('assistant/message', 4, t + 5, dict(
            turn=1, step=2, message=dict(role='assistant', id='a1', content=[
                dict(type='reasoning', text='ANOTHER-PRIVATE-THOUGHT'),
                dict(type='text', text='已把合成实验的样本量设为 480。'),
            ]))),
        _record('turn/end', 5, t + 6, dict(turn=1, reason=dict(kind='completed'))),
    ]


def _write_records(path, records):
    text = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records)
    path.parent.mkdir(parents=True, exist_ok=True)
    if zstd is not None:
        path.write_bytes(zstd.compress(text.encode('utf-8')))
    else:
        path.write_text(text, encoding='utf-8')


def _append_records(path, extra):
    if zstd is not None:
        text = zstd.decompress(path.read_bytes()).decode('utf-8')
        text += ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in extra)
        path.write_bytes(zstd.compress(text.encode('utf-8')))
    else:
        with path.open('a', encoding='utf-8') as f:
            for r in extra:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')


def test_dsh_stop_and_prompt():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        root = home / '项目 DSH'
        root.mkdir()
        data = root / '.local-memory'
        sessions = home / '.dsh' / 'sessions'
        path = _session_file(sessions, root)
        _write_records(path, _turn_one(root))
        assert paths.dsh_session_file(SID, sessions) == path.resolve()
        assert paths.dsh_session_file(SID.removeprefix('session-'), sessions) == path.resolve()
        assert paths.dsh_session_file('../' + SID, sessions) is None

        env = dict(os.environ, MEMORY_PROJECT_ROOT=str(root), MEMORY_DATA_DIR=str(data),
                   HOME=str(home), USERPROFILE=str(home), DSH_SESSIONS_DIR=str(sessions))
        command = [sys.executable, '-I', '-B', '-X', 'utf8', str(MODULE / 'src' / 'bridge.py'),
                   '--root', str(root), '--data-dir', str(data)]

        def send(payload):
            result = subprocess.run(
                command, cwd=str(root), env=env, input=json.dumps(payload, ensure_ascii=False),
                capture_output=True, encoding='utf-8', check=True,
            )
            return json.loads(result.stdout)

        common = dict(hook_event_name='Stop', session_id=SID, transcript_path=None,
                      last_assistant_message=None, stop_hook_active=False,
                      cwd=str(root), model='deepseek-flash', permission_mode='default')
        assert send(dict(common, turn_id='1')) == {}
        live = data / 'DshStop.live'
        assert live.read_text(encoding='utf-8').endswith(' saved')

        raw_files = list((data / 'raw').glob('dsh-*.json'))
        assert len(raw_files) == 1
        rows = json.loads(raw_files[0].read_text(encoding='utf-8'))
        assert set(rows) == {'u1', 'a1'}
        text = '\n'.join(row[2] for row in rows.values())
        assert '样本量设为 480' in text and '已把合成实验的样本量设为 480' in text
        assert 'RUNTIME-NOISE' not in text and 'PRIVATE-THOUGHT' not in text
        turn = json.loads((data / 'links' / raw_files[0].name).read_text(encoding='utf-8'))
        assert turn == [dict(turn='t1', prompts=['u1'], answers=['a1'], next_user=[])]
        hits = store.search_index('合成实验 样本量', data / 'raw')
        assert any('480' in hit.get('summary', '') or '480' in str(hit) for hit in hits)

        prompt = dict(common, hook_event_name='UserPromptSubmit', turn_id='2',
                      prompt='合成实验 样本量 480 设为多少？')
        reply = send(prompt)
        assert reply['hookSpecificOutput']['hookEventName'] == 'UserPromptSubmit'
        assert '480' in reply['hookSpecificOutput']['additionalContext']
        assert (data / 'DshPrompt.live').read_text(encoding='utf-8').endswith(' injected')

        # A later turn in the same session updates the same raw file.
        t = 1798000010000
        _append_records(path, [
            _record('turn/start', 6, t + 1, dict(turn=2)),
            _record('user/message', 7, t + 2, dict(
                content=[dict(type='text', text='第二轮：请确认火源功率设为 7 MW。')],
                role='user', id='u2', source=dict(kind='user'))),
            _record('assistant/message', 8, t + 3, dict(
                turn=2, step=1, message=dict(role='assistant', id='a2', content=[
                    dict(type='text', text='确认火源功率设为 7 MW。')]))),
            _record('turn/end', 9, t + 4, dict(turn=2, reason=dict(kind='completed'))),
        ])
        assert send(dict(common, turn_id='2')) == {}
        assert len(list((data / 'raw').glob('dsh-*.json'))) == 1
        rows = json.loads(raw_files[0].read_text(encoding='utf-8'))
        assert {'u1', 'a1', 'u2', 'a2'} <= set(rows)
        assert store.search_index('火源功率 7 MW', data / 'raw')

        # Session logs for another project and subagent sessions are never imported.
        foreign_root = home / '另一个项目'
        foreign = _session_file(sessions, foreign_root, FOREIGN_SID)
        _write_records(foreign, _turn_one(foreign_root, FOREIGN_SID))
        subagent = _session_file(sessions, root, SUBAGENT_SID)
        _write_records(subagent, [
            {**_header(SUBAGENT_SID, root, depth=1)},
            _record('turn/start', 0, t + 10, dict(turn=1)),
            _record('user/message', 1, t + 11, dict(
                content=[dict(type='text', text='SUBAGENT-NOISE-不能进入记忆')],
                role='user', id='su1', source=dict(kind='user'))),
            _record('assistant/message', 2, t + 12, dict(
                turn=1, step=1, message=dict(role='assistant', id='sa1', content=[
                    dict(type='text', text='子会话回复')]))),
        ])
        assert paths.dsh_session_file(SUBAGENT_SID, sessions) == subagent.resolve()
        assert send(dict(common, session_id=FOREIGN_SID, turn_id='1')) == {}
        before_stop = (data / 'DshStop.live').read_bytes()
        before_prompt = (data / 'DshPrompt.live').read_bytes()
        assert send(dict(common, hook_event_name='UserPromptSubmit', session_id=SUBAGENT_SID,
                         turn_id='1', prompt='合成实验 样本量 480')) == {}
        assert send(dict(common, session_id=SUBAGENT_SID, turn_id='1')) == {}
        assert (data / 'DshStop.live').read_bytes() == before_stop
        assert (data / 'DshPrompt.live').read_bytes() == before_prompt
        rows = json.loads(raw_files[0].read_text(encoding='utf-8'))
        assert all('SUBAGENT-NOISE' not in v[2] for v in rows.values())
        assert len(list((data / 'raw').glob('dsh-*.json'))) == 1


if __name__ == '__main__':
    test_dsh_stop_and_prompt()
    print('V0.5 DSH hook tests passed')
