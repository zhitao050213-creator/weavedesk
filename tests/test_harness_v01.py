"""Automated regression tests for WeaveDesk Harness V0.1 (Ollama + OpenAI-compatible API).

Uses fictional inputs and local loopback mock HTTP servers (zero external network calls).
Run from repository root:
    python3 -B tests/test_harness_v01.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / 'app'))

from harness import HarnessConfigStore, HarnessError, RunRequest, build_messages, validate_http_url  # noqa: E402
from harness.adapters.ollama import OllamaAdapter  # noqa: E402
from harness.adapters.openai_compat import OpenAICompatAdapter  # noqa: E402
from harness.protocol import RunResult, UsageStats  # noqa: E402
from harness.registry import HarnessManager  # noqa: E402
from server import AppWorkspace, create_server  # noqa: E402


def _http_json(url: str, method: str = 'GET', payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    headers = {'Content-Type': 'application/json'} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode('utf-8', errors='replace')
            code = exc.code
        finally:
            exc.close()
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {'error': body}
        return code, parsed


class _MockProviderServer:
    """Loopback HTTP server mimicking both Ollama and OpenAI-compatible endpoints."""

    def __init__(self, expected_api_key: str = 'sk-mock-secret-9876543210'):
        self.expected_api_key = expected_api_key
        self.stream_end = 'normal'
        self.recorded_requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _send(self, code: int, obj: dict):
                raw = json.dumps(obj, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path == '/api/tags':
                    self._send(
                        200,
                        {
                            'models': [
                                {'name': 'qwen2.5:1.5b'},
                                {'name': 'bge-m3:latest'},
                                {'name': 'llama3.2:3b'},
                            ]
                        },
                    )
                    return
                if self.path == '/v1/models':
                    auth = self.headers.get('Authorization', '')
                    if auth != f'Bearer {outer.expected_api_key}':
                        self._send(401, {'error': {'message': f'invalid api key {auth}'}})
                        return
                    self._send(200, {'data': [{'id': 'deepseek-chat'}, {'id': 'deepseek-reasoner'}]})
                    return
                self._send(404, {'error': 'not found'})

            def do_POST(self):
                length = int(self.headers.get('Content-Length') or '0')
                body = json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
                outer.recorded_requests.append(
                    {
                        'path': self.path,
                        'auth': self.headers.get('Authorization', ''),
                        'body': body,
                    }
                )
                if self.path == '/api/chat':
                    msgs = body.get('messages') or []
                    user_text = msgs[-1]['content'] if msgs else ''
                    if body.get('stream'):
                        self.send_response(200)
                        self.send_header('Content-Type', 'application/x-ndjson; charset=utf-8')
                        self.end_headers()
                        chunks = [
                            {'model': body.get('model') or 'qwen2.5:1.5b', 'message': {'role': 'assistant', 'content': '流式本地'}, 'done': False},
                            {'model': body.get('model') or 'qwen2.5:1.5b', 'message': {'role': 'assistant', 'content': f'回复：{user_text}'}, 'done': False},
                            {'model': body.get('model') or 'qwen2.5:1.5b', 'message': {'role': 'assistant', 'content': ''}, 'done': True, 'done_reason': 'stop', 'prompt_eval_count': 71, 'eval_count': 29},
                        ]
                        for ch in chunks:
                            if ch['done'] and outer.stream_end == 'eof':
                                return
                            self.wfile.write((json.dumps(ch, ensure_ascii=False) + '\n').encode('utf-8'))
                            self.wfile.flush()
                        return
                    self._send(
                        200,
                        {
                            'model': body.get('model') or 'qwen2.5:1.5b',
                            'message': {
                                'role': 'assistant',
                                'content': f'本地模拟回复：已收到「{user_text}」，并泄露测试凭据 sk-testleak1234567890abcdef 以检验脱敏。',
                            },
                            'done': True,
                            'done_reason': 'stop',
                            'prompt_eval_count': 42,
                            'eval_count': 18,
                        },
                    )
                    return

                if self.path == '/v1/chat/completions':
                    auth = self.headers.get('Authorization', '')
                    if auth != f'Bearer {outer.expected_api_key}':
                        self._send(
                            401,
                            {'error': {'message': f'Authentication failed for token {auth}'}},
                        )
                        return
                    msgs = body.get('messages') or []
                    sys_text = msgs[0]['content'] if msgs else ''
                    has_rule = '全局规定' in sys_text
                    has_res = 'notes/plan.md' in sys_text
                    if body.get('stream'):
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                        self.end_headers()
                        events = [
                            {'model': body.get('model') or 'deepseek-chat', 'choices': [{'index': 0, 'delta': {'content': '云端流式：'}}]},
                            {'model': body.get('model') or 'deepseek-chat', 'choices': [{'index': 0, 'delta': {'content': f'规则={has_rule}'}, 'finish_reason': 'stop'}]},
                            {'model': body.get('model') or 'deepseek-chat', 'choices': [], 'usage': {'prompt_tokens': 210, 'completion_tokens': 45, 'total_tokens': 255}},
                        ]
                        if outer.stream_end in ('eof', 'sentinel_only'):
                            events[1]['choices'][0].pop('finish_reason')
                        for ev in events:
                            self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode('utf-8'))
                            self.wfile.flush()
                        if outer.stream_end in ('eof', 'reason_only'):
                            return
                        self.wfile.write(b'data: [DONE]\n\n')
                        self.wfile.flush()
                        return
                    self._send(
                        200,
                        {
                            'model': body.get('model') or 'deepseek-chat',
                            'choices': [
                                {
                                    'index': 0,
                                    'finish_reason': 'stop',
                                    'message': {
                                        'role': 'assistant',
                                        'content': f'云端模拟回复：规则={has_rule}，资料={has_res}，执行完成。',
                                    },
                                }
                            ],
                            'usage': {
                                'prompt_tokens': 120,
                                'completion_tokens': 35,
                                'total_tokens': 155,
                            },
                        },
                    )
                    return

                self._send(404, {'error': 'unknown endpoint'})

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.server.server_address[1]
        self.base_url = f'http://127.0.0.1:{self.port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


class HarnessV01Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'fictional-project'
        (self.root / 'notes').mkdir(parents=True, exist_ok=True)
        (self.root / 'notes' / 'plan.md').write_text('虚构实验方案：采用双盲对照组，采样 64 组。', encoding='utf-8')
        self.data_dir = self.root / '.local-memory'
        (self.data_dir / 'raw').mkdir(parents=True, exist_ok=True)
        # Seed one external Antigravity raw session to verify we never mutate external CLI logs
        ext_raw = self.data_dir / 'raw' / 'agy-ext-session.json'
        ext_raw.write_text(
            json.dumps(
                {
                    '0': ['2026-12-25T10:00:00Z', '用户', '请确认虚构方案采样组数'],
                    '1': ['2026-12-25T10:00:05Z', '助手', '当前虚构方案采用双盲对照组，采样 64 组。'],
                },
                ensure_ascii=False,
            ),
            encoding='utf-8',
        )
        self.ext_raw_before = ext_raw.read_text(encoding='utf-8')

        self.mock = _MockProviderServer()
        self.app_server = create_server(
            '127.0.0.1',
            0,
            repo_root=self.root,
            data_dir=self.data_dir,
            state_file=self.data_dir / 'app_state.json',
        )
        self.app_port = self.app_server.server_address[1]
        self.app_url = f'http://127.0.0.1:{self.app_port}'
        self.app_thread = threading.Thread(target=self.app_server.serve_forever, daemon=True)
        self.app_thread.start()

    def tearDown(self):
        self.app_server.shutdown()
        self.app_server.server_close()
        self.app_thread.join(timeout=3)
        self.mock.close()
        self.tmp.cleanup()

    def test_protocol_message_assembly_and_url_validation(self):
        req = RunRequest(
            prompt='请总结当前计划',
            agent='Ollama',
            model='qwen2.5:1.5b',
            global_rules=[{'title': '禁止编造', 'content': '先核对原文'}],
            pinned_decisions=[{'event_id': 'DEC-1', 'topic': '采样', 'status_label': '现行', 'summary': '采样 64 组'}],
            recalled_memories=[{'tier': '热记忆', 'source': 'Codex', 'created_at': '2026-12-25', 'prompt_preview': '采样数', 'answer_preview': '64组'}],
            resources=[{'path': 'notes/plan.md', 'content': '双盲对照组'}],
            history=[{'role': 'user', 'content': '上一句'}, {'role': 'assistant', 'content': '上一答'}],
        )
        msgs = build_messages(req)
        self.assertEqual(msgs[0]['role'], 'system')
        self.assertIn('禁止编造', msgs[0]['content'])
        self.assertIn('DEC-1', msgs[0]['content'])
        self.assertIn('热记忆', msgs[0]['content'])
        self.assertIn('notes/plan.md', msgs[0]['content'])
        self.assertEqual(msgs[1]['role'], 'user')
        self.assertEqual(msgs[2]['role'], 'assistant')
        self.assertEqual(msgs[-1], {'role': 'user', 'content': '请总结当前计划'})

        with self.assertRaises(HarnessError):
            validate_http_url('file:///etc/passwd')
        with self.assertRaises(HarnessError):
            validate_http_url('http://user:pass@127.0.0.1:11434')

    def test_config_masks_api_key_and_preserves_on_empty_update(self):
        secret = 'sk-mock-secret-9876543210'
        code, res = _http_json(
            f'{self.app_url}/api/harness/config',
            method='POST',
            payload={
                'ollama': {'base_url': self.mock.base_url, 'default_model': 'qwen2.5:1.5b'},
                'openai_compat': {
                    'preset': 'custom',
                    'base_url': f'{self.mock.base_url}/v1',
                    'default_model': 'deepseek-chat',
                    'api_key': secret,
                },
            },
        )
        self.assertEqual(code, 200)
        oa = res['harness']['openai_compat']
        self.assertTrue(oa['has_api_key'])
        self.assertEqual(oa['api_key_source'], 'config')
        self.assertNotIn(secret, json.dumps(res))
        self.assertIn('***', oa['api_key_preview'])

        # Updating model with empty api_key keeps existing key intact
        code2, res2 = _http_json(
            f'{self.app_url}/api/harness/config',
            method='POST',
            payload={'openai_compat': {'default_model': 'deepseek-reasoner', 'api_key': ''}},
        )
        self.assertEqual(code2, 200)
        self.assertTrue(res2['harness']['openai_compat']['has_api_key'])
        self.assertEqual(res2['harness']['openai_compat']['default_model'], 'deepseek-reasoner')

        # Explicit clear removes stored key
        code3, res3 = _http_json(
            f'{self.app_url}/api/harness/config',
            method='POST',
            payload={'openai_compat': {'clear_api_key': True}},
        )
        self.assertEqual(code3, 200)
        # Unless host env sets a key, config source should no longer be 'config'
        self.assertNotEqual(res3['harness']['openai_compat']['api_key_source'], 'config')

    def test_ollama_end_to_end_chat_redaction_and_safe_archival(self):
        # Point Ollama adapter to loopback mock
        code, _ = _http_json(
            f'{self.app_url}/api/harness/config',
            method='POST',
            payload={'ollama': {'base_url': self.mock.base_url, 'default_model': 'qwen2.5:1.5b'}},
        )
        self.assertEqual(code, 200)

        # Connectivity probe filters embedding models
        t_code, t_res = _http_json(f'{self.app_url}/api/harness/test', method='POST', payload={'provider': 'ollama'})
        self.assertEqual(t_code, 200)
        self.assertTrue(t_res['ok'])
        self.assertIn('qwen2.5:1.5b', t_res['models'])
        self.assertNotIn('bge-m3:latest', t_res['models'])

        # Execute chat turn while viewing an external Antigravity session
        r_code, r_res = _http_json(
            f'{self.app_url}/api/chat/run',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'session_id': 'agy-ext-session',
                'prompt': '虚构方案采样组数是多少？',
                'agent': 'Ollama',
                'model': 'qwen2.5:1.5b',
                'use_memory': True,
                'persist': True,
            },
        )
        self.assertEqual(r_code, 200)
        self.assertTrue(r_res['session_id'].startswith('wd-'))
        self.assertEqual(r_res['token_counter']['turn_tokens'], 60)
        self.assertTrue(r_res['token_counter']['exact'])
        self.assertIn('[已脱敏', r_res['turn']['answer'])
        self.assertNotIn('sk-testleak1234567890abcdef', r_res['turn']['answer'])

        # External Antigravity raw file MUST remain untouched
        ext_after = (self.data_dir / 'raw' / 'agy-ext-session.json').read_text(encoding='utf-8')
        self.assertEqual(ext_after, self.ext_raw_before)

        # Archived wd-* raw file exists, is redacted, and shows up in project detail
        wd_raw = self.data_dir / 'raw' / f"{r_res['session_id']}.json"
        self.assertTrue(wd_raw.is_file())
        self.assertNotIn('sk-testleak1234567890abcdef', wd_raw.read_text(encoding='utf-8'))

        p_code, p_res = _http_json(
            f"{self.app_url}/api/projects/weavedesk?session_id={r_res['session_id']}"
        )
        self.assertEqual(p_code, 200)
        self.assertEqual(len(p_res['messages']), 1)
        self.assertEqual(p_res['messages'][0]['prompt'], '虚构方案采样组数是多少？')
        self.assertEqual(p_res['messages'][0]['source'], 'WeaveDesk')
        self.assertIn('本地模拟回复', p_res['messages'][0]['answer'])
        # Recalled hot memory excerpt from seeded agy-ext-session must reach the model system prompt
        last_sys = self.mock.recorded_requests[-1]['body']['messages'][0]['content']
        self.assertIn('64 组', last_sys)

    def test_openai_compat_execution_auth_error_and_cli_fallback_isolation(self):
        # Attach notes/plan.md as a checked project resource
        p_code, _ = _http_json(
            f'{self.app_url}/api/projects/weavedesk',
            method='PATCH',
            payload={'resources': [{'path': 'notes/plan.md', 'label': '实验计划', 'checked': True}]},
        )
        self.assertEqual(p_code, 200)

        # Configure OpenAI-compatible adapter with valid mock key
        _http_json(
            f'{self.app_url}/api/harness/config',
            method='POST',
            payload={
                'openai_compat': {
                    'preset': 'deepseek',
                    'base_url': f'{self.mock.base_url}/v1',
                    'default_model': 'deepseek-chat',
                    'api_key': self.mock.expected_api_key,
                }
            },
        )

        t_code, t_res = _http_json(
            f'{self.app_url}/api/harness/test',
            method='POST',
            payload={'provider': 'openai_compat'},
        )
        self.assertEqual(t_code, 200)
        self.assertTrue(t_res['ok'])

        # Run real turn via OpenAI-compatible API
        r_code, r_res = _http_json(
            f'{self.app_url}/api/chat/run',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'prompt': '检查我的实验计划和全局规定',
                'agent': 'OpenAI-API',
                'model': 'deepseek-chat',
                'use_memory': True,
            },
        )
        self.assertEqual(r_code, 200)
        self.assertIn('规则=True', r_res['turn']['answer'])
        self.assertIn('资料=True', r_res['turn']['answer'])
        self.assertEqual(r_res['token_counter']['turn_tokens'], 155)
        self.assertIn('notes/plan.md', r_res['resources_used'])

        # Bad API key returns 401 and NEVER echoes the secret back
        bad_key = 'sk-wrong-secret-0000001111'
        _http_json(
            f'{self.app_url}/api/harness/config',
            method='POST',
            payload={'openai_compat': {'api_key': bad_key}},
        )
        e_code, e_res = _http_json(
            f'{self.app_url}/api/chat/run',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'prompt': '测试错误鉴权',
                'agent': 'OpenAI-API',
                'model': 'deepseek-chat',
            },
        )
        self.assertEqual(e_code, 401)
        self.assertEqual(e_res.get('code'), 'auth_error')
        self.assertNotIn(bad_key, json.dumps(e_res))

        # Pointing Codex CLI to a missing binary returns clear 400 guidance without breaking recall preview
        _http_json(
            f'{self.app_url}/api/harness/config',
            method='POST',
            payload={'cli': {'codex': {'command': str(self.root / 'nonexistent-codex-bin')}}},
        )
        c_code, c_res = _http_json(
            f'{self.app_url}/api/chat/run',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'prompt': '测试缺失 CLI',
                'agent': 'Codex',
                'model': 'gpt-5.4',
            },
        )
        self.assertEqual(c_code, 400)
        self.assertEqual(c_res.get('code'), 'cli_not_found')

        # Existing recall preview and home endpoints remain completely healthy
        rec_code, rec_res = _http_json(
            f'{self.app_url}/api/recall',
            method='POST',
            payload={'project_id': 'weavedesk', 'query': '采样组数', 'use_memory': True},
        )
        self.assertEqual(rec_code, 200)
        self.assertIn('pinned_global_rules', rec_res)
        h_code, h_res = _http_json(f'{self.app_url}/api/home')
        self.assertEqual(h_code, 200)
        self.assertIn('harness', h_res['system'])

    def test_cli_adapters_execute_capture_changed_files_and_record_turn_files(self):
        # Create a fictional portable mock CLI script executed via current Python
        mock_cli = Path(self.tmp.name) / 'mock_agent_cli.py'
        mock_cli.write_text(
            '\n'.join(
                [
                    'import os, sys, time',
                    'from pathlib import Path',
                    'if "--sleep" in sys.argv:',
                    '    time.sleep(3)',
                    'brief = sys.stdin.read()',
                    'has_rule = "全局规定" in brief',
                    'out_file = Path.cwd() / "docs" / "generated_draft.md"',
                    'out_file.parent.mkdir(parents=True, exist_ok=True)',
                    'out_file.write_text("虚构 CLI 交付草稿：已完成方案整理。\\n", encoding="utf-8")',
                    'print(f"CLI 模拟执行完成：收到全局规定={has_rule}，已写入 docs/generated_draft.md")',
                ]
            ),
            encoding='utf-8',
        )

        cfg_code, _ = _http_json(
            f'{self.app_url}/api/harness/config',
            method='POST',
            payload={
                'cli': {
                    'codex': {
                        'command': sys.executable,
                        'args': [str(mock_cli)],
                        'timeout': 15,
                        'pass_prompt_via_stdin': True,
                    },
                    'dsh': {
                        'command': sys.executable,
                        'args': [str(mock_cli), '--sleep'],
                        'timeout': 5,
                        'profile': 'desktop',
                    },
                    'antigravity': {
                        'command': sys.executable,
                        'args': [str(mock_cli)],
                        'timeout': 15,
                    },
                }
            },
        )
        self.assertEqual(cfg_code, 200)

        # Health checks succeed for all three CLI adapters
        for prov in ('codex', 'dsh', 'antigravity'):
            hc_code, hc_res = _http_json(
                f'{self.app_url}/api/harness/test',
                method='POST',
                payload={'provider': prov},
            )
            self.assertEqual(hc_code, 200)
            self.assertTrue(hc_res['ok'], f'{prov} health check should pass')

        # Execute via Codex CLI adapter and verify changed_files -> turn_files -> deliverables
        run_code, run_res = _http_json(
            f'{self.app_url}/api/chat/run',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'prompt': '请帮我生成一份虚构交付草稿',
                'agent': 'Codex',
                'model': 'gpt-5.4',
                'reasoning_effort': 'high',
                'use_memory': True,
                'persist': True,
            },
        )
        self.assertEqual(run_code, 200)
        self.assertIn('收到全局规定=True', run_res['turn']['answer'])
        self.assertIn('docs/generated_draft.md', run_res['changed_files'])
        self.assertIn('docs/generated_draft.md', run_res['turn']['files'])

        # Project detail deliverables must surface the verified turn_files entry linked to this turn
        p_code, p_res = _http_json(
            f"{self.app_url}/api/projects/weavedesk?session_id={run_res['session_id']}"
        )
        self.assertEqual(p_code, 200)
        deliv = next((d for d in p_res['deliverables'] if d['path'] == 'docs/generated_draft.md'), None)
        self.assertIsNotNone(deliv)
        self.assertEqual(deliv['source'], 'turn_files')
        self.assertEqual(deliv['linked_turn_uid'], run_res['turn']['turn_uid'])

        # Timeout protection returns 504 without crashing server
        to_code, to_res = _http_json(
            f'{self.app_url}/api/chat/run',
            method='POST',
            payload={
                'project_id': 'weavedesk',
                'prompt': '触发超时测试',
                'agent': 'DSH',
                'model': 'deepseek-chat',
                'timeout': 0.4,
            },
        )
        self.assertEqual(to_code, 504)
        self.assertEqual(to_res.get('code'), 'timeout')

    def test_sse_disconnect_cancels_silent_provider_and_discards_late_done(self):
        observed = threading.Event()
        finished = threading.Event()

        def provider(req, cancel_event):
            try:
                yield {'type': 'delta', 'text': '半段'}
                if cancel_event.wait(5):
                    observed.set()
                result = RunResult('迟到的回答', req.agent, req.model, 'mock',
                                   usage=UsageStats(total_tokens=42, exact=True))
                yield {'type': 'done', 'result': result}
            finally:
                finished.set()

        request = urllib.request.Request(
            self.app_url + '/api/chat/stream',
            data=json.dumps({'prompt': '虚构断连', 'persist': True}).encode(),
            headers={'Content-Type': 'application/json'},
        )
        with patch.object(HarnessManager, 'run_stream', side_effect=provider), \
                patch.object(AppWorkspace, '_archive_chat_turn') as archive, \
                patch.object(AppWorkspace, '_record_measured_usage') as usage:
            with urllib.request.urlopen(request, timeout=5) as response:
                self.assertEqual(response.readline(), b'event: meta\n')
                response.readline()
                response.readline()
                self.assertEqual(response.readline(), b'event: delta\n')
                response.readline()
                response.readline()
            self.assertTrue(observed.wait(3))
            self.assertTrue(finished.wait(3))
            archive.assert_not_called()
            usage.assert_not_called()
        self.assertEqual(list((self.data_dir / 'raw').glob('*.json')),
                         [self.data_dir / 'raw' / 'agy-ext-session.json'])

    def test_stream_cancelled_is_terminal(self):
        ws = AppWorkspace(repo_root=self.root, data_dir=self.data_dir,
                          state_file=self.data_dir / 'app_state.json')
        payload = {'prompt': '虚构取消'}
        cancel = threading.Event()
        with patch.object(ws.harness, 'run_stream') as run:
            stream = ws.run_chat_turn_stream(payload, cancel_event=cancel)
            self.assertEqual(next(stream)['type'], 'meta')
            cancel.set()
            self.assertEqual(list(stream), [{'type': 'cancelled', 'partial': ''}])
            run.assert_not_called()

            cancelled = {'type': 'cancelled', 'partial': '部分回答'}
            run.return_value = iter([cancelled, {'type': 'done'}])
            events = list(ws.run_chat_turn_stream(payload))
            self.assertEqual(events[1:], [cancelled])

    def test_cancel_during_archive_lock_wait_skips_turn_and_usage(self):
        ws = AppWorkspace(repo_root=self.root, data_dir=self.data_dir,
                          state_file=self.data_dir / 'app_state.json')
        cancel = threading.Event()
        stream = ws.run_chat_turn_stream({'prompt': '虚构锁等待'}, cancel_event=cancel)
        self.assertEqual(next(stream)['type'], 'meta')

        @contextmanager
        def delayed_lock(path):
            cancel.set()
            yield

        result = RunResult('模拟回答', 'Ollama', 'mock', 'mock',
                           usage=UsageStats(total_tokens=42, exact=True))
        with patch.object(ws.harness, 'run_stream', return_value=[{'type': 'done', 'result': result}]), \
                patch('workspace.paths.file_lock', delayed_lock):
            self.assertEqual([ev['type'] for ev in stream], ['cancelled'])
        self.assertFalse(list((self.data_dir / 'raw').glob('wd-*.json')))
        self.assertFalse(ws._measured_usage_map())

    def test_cancel_at_provider_eof_preserves_partial(self):
        for adapter, data in (
            (OllamaAdapter(self.mock.base_url), b'{"message":{"content":"part"},"done":false}\n'),
            (OpenAICompatAdapter(self.mock.base_url, self.mock.expected_api_key),
             b'data: {"choices":[{"delta":{"content":"part"}}]}\n'),
        ):
            with self.subTest(provider=adapter.provider_id), patch('urllib.request.urlopen', return_value=BytesIO(data)):
                cancel = threading.Event()
                stream = adapter.run_stream(RunRequest(prompt='虚构取消', agent=adapter.provider_id), cancel)
                self.assertEqual(next(stream), {'type': 'delta', 'text': 'part'})
                cancel.set()
                self.assertEqual(list(stream), [{'type': 'cancelled', 'partial': 'part'}])

    def test_sse_streaming_and_measured_token_persistence(self):
        # Configure both Ollama and OpenAI-compatible mock endpoints
        _http_json(
            f'{self.app_url}/api/harness/config',
            method='POST',
            payload={
                'ollama': {'base_url': self.mock.base_url, 'default_model': 'qwen2.5:1.5b'},
                'openai_compat': {
                    'preset': 'deepseek',
                    'base_url': f'{self.mock.base_url}/v1',
                    'default_model': 'deepseek-chat',
                    'api_key': self.mock.expected_api_key,
                },
            },
        )

        def _post_sse(payload: dict) -> list[tuple[str, dict]]:
            data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            req = urllib.request.Request(
                f'{self.app_url}/api/chat/stream',
                data=data,
                headers={'Content-Type': 'application/json'},
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode('utf-8')
            parsed = []
            for block in raw.split('\n\n'):
                if not block.strip():
                    continue
                ev_name = 'message'
                data_lines = []
                for ln in block.splitlines():
                    if ln.startswith('event:'):
                        ev_name = ln[6:].strip()
                    elif ln.startswith('data:'):
                        data_lines.append(ln[5:].strip())
                if data_lines:
                    parsed.append((ev_name, json.loads('\n'.join(data_lines))))
            return parsed

        self.mock.stream_end = 'eof'
        for agent in ('Ollama', 'OpenAI-API'):
            with self.subTest(agent=agent, end='eof'):
                events = _post_sse({'agent': agent, 'prompt': '虚构中断', 'persist': True})
                names = [name for name, _ in events]
                self.assertIn('delta', names)
                self.assertNotIn('done', names)
                self.assertEqual(names[-1], 'error')
                self.assertEqual(events[-1][1]['code'], 'incomplete_stream')
                self.assertFalse(list((self.data_dir / 'raw').glob('wd-*.json')))
                state = json.loads((self.data_dir / 'app_state.json').read_text(encoding='utf-8'))
                self.assertFalse(state.get('measured_usage'))

        for end in ('reason_only', 'sentinel_only'):
            with self.subTest(end=end):
                self.mock.stream_end = end
                events = _post_sse({'agent': 'OpenAI-API', 'prompt': '虚构完整回复', 'persist': False})
                self.assertEqual(events[-1][0], 'done')
                self.assertEqual(events[-1][1]['token_counter']['turn_tokens'], 255)
                self.assertTrue(events[-1][1]['token_counter']['exact'])

        self.mock.stream_end = 'normal'
        # 1. Ollama SSE streaming + persisted exact measured tokens (71 + 29 = 100)
        ol_events = _post_sse(
            {
                'project_id': 'weavedesk',
                'prompt': '虚构流式测试',
                'agent': 'Ollama',
                'model': 'qwen2.5:1.5b',
                'use_memory': True,
                'persist': True,
            }
        )
        ol_names = [e[0] for e in ol_events]
        self.assertIn('meta', ol_names)
        self.assertIn('delta', ol_names)
        self.assertIn('done', ol_names)
        ol_done = next(p for n, p in ol_events if n == 'done')
        self.assertEqual(ol_done['token_counter']['turn_tokens'], 100)
        self.assertTrue(ol_done['token_counter']['exact'])

        # Reloading project detail must retain persisted exact measured tokens (100, token_exact=True)
        p_code, p_res = _http_json(
            f"{self.app_url}/api/projects/weavedesk?session_id={ol_done['session_id']}"
        )
        self.assertEqual(p_code, 200)
        self.assertEqual(p_res['messages'][0]['est_tokens'], 100)
        self.assertTrue(p_res['messages'][0]['token_exact'])

        # 2. OpenAI-compatible SSE streaming + exact usage (255)
        oa_events = _post_sse(
            {
                'project_id': 'weavedesk',
                'session_id': ol_done['session_id'],
                'prompt': '检查云端流式',
                'agent': 'OpenAI-API',
                'model': 'deepseek-chat',
                'use_memory': True,
                'persist': True,
            }
        )
        oa_deltas = ''.join(p.get('text', '') for n, p in oa_events if n == 'delta')
        self.assertIn('云端流式：规则=True', oa_deltas)
        oa_done = next(p for n, p in oa_events if n == 'done')
        self.assertEqual(oa_done['token_counter']['turn_tokens'], 255)
        self.assertTrue(oa_done['token_counter']['exact'])

    def test_one_click_install_antigravity_cli_endpoint(self):
        fake_bin = Path(self.tmp.name) / 'fake_agy.cmd'
        fake_bin.write_text('@echo off\necho ok\n', encoding='utf-8')

        # Simulate: first discover -> missing, download + run installer -> succeeds, subsequent discover -> fake_bin
        calls = {'n': 0}

        def _fake_discover(candidates, configured=''):
            if configured:
                return configured
            calls['n'] += 1
            return '' if calls['n'] == 1 else str(fake_bin)

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'# fictional installer\n'

        orig_urlopen = urllib.request.urlopen

        def _fake_urlopen(req_or_url, *args, **kwargs):
            url_str = req_or_url.full_url if hasattr(req_or_url, 'full_url') else str(req_or_url)
            if 'antigravity.google' in url_str:
                return _FakeResp()
            return orig_urlopen(req_or_url, *args, **kwargs)

        fake_proc = MagicMock(returncode=0, stdout='installed ok', stderr='')
        with patch('harness.adapters.cli.discover_cli_binary', side_effect=_fake_discover), patch(
            'urllib.request.urlopen', side_effect=_fake_urlopen
        ), patch('subprocess.run', return_value=fake_proc):
            code, res = _http_json(
                f'{self.app_url}/api/harness/install-cli',
                method='POST',
                payload={'agent': 'antigravity', 'open_login': False},
            )
        self.assertEqual(code, 200)
        self.assertTrue(res['ok'])
        self.assertEqual(res['executable'], str(fake_bin))
        self.assertTrue(res['needs_login'])
        self.assertEqual(res['config']['cli']['antigravity']['command'], str(fake_bin))

        # Unsupported agent returns 400
        bad_code, _ = _http_json(
            f'{self.app_url}/api/harness/install-cli',
            method='POST',
            payload={'agent': 'unknown-cli'},
        )
        self.assertEqual(bad_code, 400)


if __name__ == '__main__':
    unittest.main(verbosity=2)
