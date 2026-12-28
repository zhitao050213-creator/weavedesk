"""Unit tests for Antigravity ACP bidirectional bridge, permission broker, and per-model effort mapping."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.adapters.acp import (  # noqa: E402
    ACPPermissionBroker,
    AntigravityACPClient,
    _ACPWorker,
    evaluate_permission_policy,
)
from harness.adapters.cli import (  # noqa: E402
    AiderCLIAdapter,
    ClaudeCodeCLIAdapter,
    CustomCLIAdapter,
    GeminiCLIAdapter,
    OpenCodeCLIAdapter,
    antigravity_catalog_details,
    codex_catalog_details,
)
from harness.config import HarnessConfigStore  # noqa: E402
from harness.protocol import HarnessError, RunRequest  # noqa: E402


MOCK_ACP_SERVER = r"""
import json, sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    rid = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1}}) + "\n")
        sys.stdout.flush()
    elif method == "session/new":
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {"sessionId": "acp-test-sess-1", "models": {"currentModelId": "gemini-4-neon-high"}},
        }) + "\n")
        sys.stdout.flush()
    elif method == "session/set_model":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {}}) + "\n")
        sys.stdout.flush()
    elif method == "session/prompt":
        sid = params.get("sessionId")
        # 1. Request a workspace read-only permission first (should auto-approve under auto_read).
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0",
            "id": "srv-read-1",
            "method": "session/request_permission",
            "params": {
                "sessionId": sid,
                "toolCall": {
                    "toolCallId": "call_read_1",
                    "name": "read_file",
                    "kind": "read",
                    "title": "notes.md",
                    "args": {"Path": "notes.md"},
                },
                "options": [
                    {"optionId": "allow_once", "name": "Allow Once", "kind": "allow_once"},
                    {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
                ],
            },
        }) + "\n")
        sys.stdout.flush()
        read_resp = json.loads(sys.stdin.readline())
        read_opt = ((read_resp.get("result") or {}).get("outcome") or {}).get("optionId") or ""

        # 2. Request a local file edit permission (must always require human approval under auto_read).
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0",
            "id": "srv-1",
            "method": "session/request_permission",
            "params": {
                "sessionId": sid,
                "toolCall": {
                    "toolCallId": "call_1",
                    "name": "edit_file",
                    "kind": "edit",
                    "title": "notes.md",
                    "args": {"Path": "notes.md"},
                },
                "options": [
                    {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
                ],
            },
        }) + "\n")
        sys.stdout.flush()
        # Wait for host permission response
        resp_line = sys.stdin.readline()
        resp = json.loads(resp_line)
        outcome = (resp.get("result") or {}).get("outcome") or {}
        opt = outcome.get("optionId") or outcome.get("outcome") or "unknown"
        if read_opt == "allow_once" and opt == "allow":
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "tool_call",
                        "name": "edit_file",
                        "kind": "edit",
                        "status": "completed",
                        "title": "notes.md",
                        "args": {"Path": "notes.md"},
                    },
                },
            }) + "\n")
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Approved and edited."}},
                },
            }) + "\n")
        else:
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Denied:{opt}"}},
                },
            }) + "\n")
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "stopReason": "end_turn",
                "usage": {"inputTokens": 120, "outputTokens": 18, "cachedReadTokens": 40, "totalTokens": 138},
            },
        }) + "\n")
        sys.stdout.flush()
"""


class ACPAndCatalogTest(unittest.TestCase):
    def test_antigravity_per_model_effort_alignment(self):
        raw = [
            {'id': 'gemini-4-neon-high', 'name': 'Gemini Neon (High)'},
            {'id': 'gemini-4-neon-xhigh', 'name': 'Gemini Neon (XHigh)'},
            {'id': 'gemini-4-neon-low', 'name': 'Gemini Neon (Low)'},
            {'id': 'gemini-4-neon-medium', 'name': 'Gemini Neon (Medium)'},
            {'id': 'gemini-pro-orchestrator-neon', 'name': 'Orchestrator (Neon)'},
            {'id': 'claude-sonnet-5-5-low', 'name': 'Claude Sonnet 5.5 (Low)'},
            {'id': 'claude-sonnet-5-5-high', 'name': 'Claude Sonnet 5.5 (High)'},
        ]
        details = antigravity_catalog_details(raw)
        self.assertEqual(details['models'], ['gemini-4-neon', 'gemini-pro-orchestrator-neon', 'claude-sonnet-5-5'])
        self.assertEqual(details['model_efforts']['gemini-4-neon'], ['low', 'medium', 'high', 'xhigh'])
        self.assertEqual(details['model_efforts']['gemini-pro-orchestrator-neon'], [])
        self.assertEqual(details['model_efforts']['claude-sonnet-5-5'], ['low', 'high'])
        self.assertEqual(details['model_labels']['gemini-4-neon'], 'Gemini Neon')
        self.assertEqual(details['model_labels']['gemini-pro-orchestrator-neon'], 'Orchestrator (Neon)')
        self.assertEqual(details['default_efforts']['gemini-pro-orchestrator-neon'], '')

    def test_codex_per_model_effort_alignment(self):
        raw = [
            {'id': 'gpt-x', 'name': 'GPT X', 'visibility': 'list', 'efforts': ['high', 'low', 'medium'], 'default_effort': 'medium'},
            {'id': 'gpt-hidden', 'name': 'Hidden', 'visibility': 'hide', 'efforts': ['low'], 'default_effort': 'low'},
        ]
        details = codex_catalog_details(raw)
        self.assertEqual(details['models'], ['gpt-x'])
        self.assertEqual(details['model_efforts']['gpt-x'], ['low', 'medium', 'high'])
        self.assertEqual(details['default_efforts']['gpt-x'], 'medium')

    def test_permission_broker_resolve_and_validation(self):
        broker = ACPPermissionBroker()
        rid = broker.create([
            {'option_id': 'allow', 'name': '允许', 'kind': 'allow_once'},
            {'option_id': 'deny', 'name': '拒绝', 'kind': 'reject_once'},
        ])
        with self.assertRaises(ValueError):
            broker.resolve(rid, 'invalid_option')

        def _approve():
            broker.resolve(rid, 'allow')

        t = threading.Timer(0.05, _approve)
        t.start()
        chosen, opt = broker.wait_decision(rid, timeout=3.0)
        t.join()
        self.assertEqual(chosen, 'allow')
        self.assertEqual(opt['name'], '允许')
        with self.assertRaises(KeyError):
            broker.resolve(rid, 'allow')

    def test_acp_worker_bidirectional_permission_and_usage(self):
        broker = ACPPermissionBroker()
        with tempfile.TemporaryDirectory() as td:
            mock_script = Path(td) / 'mock_acp.py'
            mock_script.write_text(MOCK_ACP_SERVER, encoding='utf-8')
            worker = _ACPWorker(sys.executable, td, sandbox=False)
            # Patch start() args to run our Python mock server script instead of `agy acp`.
            orig_wrap = __import__('harness.adapters.acp', fromlist=['_wrap_command_for_os'])._wrap_command_for_os
            import harness.adapters.acp as acp_mod

            acp_mod._wrap_command_for_os = lambda exe, args: [sys.executable, '-u', str(mock_script)]
            try:
                worker.start()
                sid, resumed = worker.ensure_session('')
                self.assertFalse(resumed)
                self.assertEqual(sid, 'acp-test-sess-1')
                events = []

                def _auto_approve_later(perm_id: str):
                    threading.Timer(0.05, lambda: broker.resolve(perm_id, 'allow')).start()

                for ev in worker.stream_turn(sid=sid, prompt_text='Edit notes.md', broker=broker, timeout=15.0):
                    events.append(ev)
                    if ev.get('type') == 'permission_request':
                        _auto_approve_later(ev['request_id'])

                types = [e['type'] for e in events]
                self.assertIn('permission_auto', types)
                self.assertIn('permission_request', types)
                self.assertIn('permission_resolved', types)
                self.assertIn('delta', types)
                self.assertIn('_acp_complete', types)
                # Only the edit_file call should trigger manual permission_request; read_file auto-approved.
                perm_reqs = [e for e in events if e['type'] == 'permission_request']
                self.assertEqual(len(perm_reqs), 1)
                self.assertEqual(perm_reqs[0]['tool_name'], 'edit_file')
                self.assertTrue(perm_reqs[0].get('reason'))
                auto_evs = [e for e in events if e['type'] == 'permission_auto']
                self.assertEqual(len(auto_evs), 1)
                self.assertEqual(auto_evs[0]['tool_name'], 'read_file')
                self.assertEqual(auto_evs[0]['count'], 1)
                comp = next(e for e in events if e['type'] == '_acp_complete')
                self.assertEqual(comp['answer'], 'Approved and edited.')
                self.assertIn('notes.md', comp['changed_files'])
                self.assertEqual(comp['usage']['inputTokens'], 120)
                self.assertEqual(comp['usage']['cachedReadTokens'], 40)
            finally:
                acp_mod._wrap_command_for_os = orig_wrap
                worker.close()

    def test_acp_requires_workspace_before_probe_and_start(self):
        client = AntigravityACPClient(ACPPermissionBroker())
        with tempfile.TemporaryDirectory() as td, patch(
            'harness.adapters.acp.discover_antigravity_models'
        ) as catalog, patch('harness.adapters.acp.subprocess.Popen') as launch:
            req = RunRequest(agent='Antigravity', prompt='虚构任务', model='fiction')
            for root in ('', '   ', str(Path(td) / 'missing'), __file__):
                with self.subTest(root=root):
                    req.workspace_root = root
                    with self.assertRaises(HarnessError) as error:
                        list(client.run_stream(sys.executable, req))
                    self.assertEqual(error.exception.code, 'invalid_config')
            catalog.assert_not_called()
            project = Path(td) / '临时 项目'
            project.mkdir()
            req.model = ''
            req.workspace_root = str(project)
            stream = client.run_stream(sys.executable, req)
            self.assertEqual(next(stream)['type'], 'status')
            project.rmdir()
            with self.assertRaisesRegex(HarnessError, '工作目录'):
                list(stream)
            launch.assert_not_called()

    def test_acp_rebuilds_context_on_resume_failure_and_reports_reuse(self):
        with tempfile.TemporaryDirectory() as td:
            client = AntigravityACPClient(ACPPermissionBroker())
            worker = client._get_worker(sys.executable, td)
            req = RunRequest(
                agent='Antigravity', workspace_root=td, native_session_id='expired',
                prompt='当前问题', system_prompt='角色说明',
                global_rules=[{'content': '虚构规定'}],
                pinned_decisions=[{'summary': '虚构决定'}],
                resources=[{'path': 'notes.md', 'content': '资料全文'}],
                history=[{'role': 'user', 'content': '上一轮提问'}],
                recalled_memories=[{'answer': '跨会话记忆'}],
            )
            responses = [HarnessError('会话过期'), {'sessionId': 'fresh'}, {}]
            completed = [{'type': '_acp_complete', 'answer': '虚构回复'}]
            with patch.object(worker, 'start'), patch.object(
                worker, '_call_sync', side_effect=responses
            ) as rpc, patch.object(worker, 'stream_turn', return_value=completed) as turn:
                result = list(client.run_stream(sys.executable, req))[-1]['result']
                self.assertEqual(req.native_session_id, 'expired')
                self.assertEqual(result.raw_meta['native_session_id'], 'fresh')
                self.assertFalse(result.raw_meta['resumed'])
                self.assertEqual(turn.call_args.kwargs['sid'], 'fresh')
                brief = turn.call_args.kwargs['prompt_text']
                static = ('角色说明', '虚构规定', '虚构决定', '资料全文', '上一轮提问')
                for text in (*static, '跨会话记忆', '当前问题'):
                    self.assertIn(text, brief)

                for sid in ('fresh', 'restored'):
                    req.native_session_id = sid
                    result = list(client.run_stream(sys.executable, req))[-1]['result']
                    self.assertTrue(result.raw_meta['resumed'])
                    self.assertEqual(result.raw_meta['native_session_id'], sid)
                    brief = turn.call_args.kwargs['prompt_text']
                    self.assertIn('跨会话记忆', brief)
                    self.assertIn('当前问题', brief)
                    for text in static:
                        self.assertNotIn(text, brief)
                self.assertEqual([call.args[0] for call in rpc.call_args_list],
                                 ['session/resume', 'session/new', 'session/resume'])

    def test_evaluate_permission_policy_auto_read_boundaries(self):
        with tempfile.TemporaryDirectory() as td:
            ws = str(Path(td).resolve())
            inside = str(Path(ws) / 'app' / 'workspace.py')
            outside = str(Path(ws).parent / 'outside_secret.txt')

            # Workspace read/search/web tools auto-approve
            ok, _ = evaluate_permission_policy({'name': 'read_file', 'kind': 'read', 'args': {'Path': inside}}, cwd=ws)
            self.assertTrue(ok)
            ok, _ = evaluate_permission_policy({'name': 'grep_search', 'kind': 'search', 'args': {'SearchPath': 'app'}}, cwd=ws)
            self.assertTrue(ok)
            ok, _ = evaluate_permission_policy({'name': 'search_web', 'kind': 'fetch', 'args': {'query': 'acp'}}, cwd=ws)
            self.assertTrue(ok)

            # Outside-workspace reads require manual approval
            ok, reason = evaluate_permission_policy({'name': 'read_file', 'kind': 'read', 'args': {'Path': outside}}, cwd=ws)
            self.assertFalse(ok)
            self.assertIn('工作区外', reason)

            # Any file edit/write/delete always requires manual approval
            for tc in (
                {'name': 'edit_file', 'kind': 'edit', 'args': {'Path': inside}},
                {'name': 'write_file', 'kind': 'write', 'args': {'Path': inside}},
                {'name': 'delete_file', 'kind': 'delete', 'args': {'Path': inside}},
                {'name': 'custom_patcher', 'kind': 'edit', 'args': {'Path': inside}},
            ):
                ok, _ = evaluate_permission_policy(tc, cwd=ws)
                self.assertFalse(ok, f'Expected manual review for {tc}')

            # Strictly read-only shell commands auto-approve
            for cmd in (
                'git status -s',
                'git diff --stat',
                'rg "window_tag" app/workspace.py',
                'Get-Content app/workspace.py | Select-Object -First 10',
                'python memory/src/store.py search "方案"',
            ):
                ok, _ = evaluate_permission_policy(
                    {'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': cmd}},
                    cwd=ws,
                )
                self.assertTrue(ok, f'Expected read-only auto-approval for: {cmd}')

            # Mutating / redirecting / sandbox-bypassing / arbitrary python commands require manual approval
            for tc in (
                {'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': 'echo hi > out.txt'}},
                {'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': 'rm -rf temp_dir'}},
                {'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': 'git commit -m "wip"'}},
                {'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': 'python -c "open(\'x\',\'w\').write(\'1\')"'}},
                {'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': 'git status', 'BypassSandbox': True}},
                {'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': f'cat "{outside}"'}},
                {'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': 'cat "/private/var/tmp/outside_secret.txt"'}},
                {'name': 'run_command', 'kind': 'execute', 'args': {'CommandLine': 'cat ~/.ssh/id_rsa'}},
                {'name': 'unknown_custom_tool', 'kind': 'other', 'args': {}},
            ):
                ok, _ = evaluate_permission_policy(tc, cwd=ws)
                self.assertFalse(ok, f'Expected manual review for: {tc}')

            # Manual & auto_all overrides
            ok, _ = evaluate_permission_policy({'name': 'read_file', 'kind': 'read'}, cwd=ws, policy='manual')
            self.assertFalse(ok)
            ok, _ = evaluate_permission_policy({'name': 'edit_file', 'kind': 'edit'}, cwd=ws, policy='auto_all')
            self.assertTrue(ok)

    def test_harness_config_persists_antigravity_approval_policy(self):
        with tempfile.TemporaryDirectory() as td:
            store = HarnessConfigStore(Path(td))
            cfg = store.load()
            self.assertEqual(cfg['cli']['antigravity']['approval_policy'], 'auto_read')
            updated = store.update({'cli': {'antigravity': {'approval_policy': 'manual'}}})
            self.assertEqual(updated['cli']['antigravity']['approval_policy'], 'manual')
            # Invalid policy falls back safely to auto_read
            repaired = store.update({'cli': {'antigravity': {'approval_policy': 'bogus'}}})
            self.assertEqual(repaired['cli']['antigravity']['approval_policy'], 'auto_read')

    def test_universal_cli_adapters_parse_outputs_and_invocations(self):
        with tempfile.TemporaryDirectory() as td:
            out_file = Path(td) / 'out.txt'
            req = RunRequest(agent='Claude-Code', model='sonnet', prompt='hello', workspace_root=td, native_session_id='sess-9')

            claude = ClaudeCodeCLIAdapter(command='claude')
            plan = claude._build_default_invocation('claude', req, 'hello', out_file)
            self.assertIn('--resume', plan.argv)
            self.assertIn('sess-9', plan.argv)
            ans, usage, meta = claude._parse_output(
                json.dumps({'result': 'Claude ok', 'session_id': 's-2', 'usage': {'input_tokens': 50, 'output_tokens': 12, 'cache_read_input_tokens': 30}}),
                '',
                out_file,
                plan,
            )
            self.assertEqual(ans, 'Claude ok')
            self.assertIsNotNone(usage)
            self.assertEqual(usage.total_tokens, 62)
            self.assertEqual(meta['session_id'], 's-2')
            self.assertEqual(meta['cache_read_tokens'], 30)

            gemini = GeminiCLIAdapter(command='gemini')
            g_plan = gemini._build_default_invocation('gemini', RunRequest(agent='Gemini-CLI', model='gemini-2.5-pro', prompt='hi', workspace_root=td), 'hi', out_file)
            self.assertIn('-m', g_plan.argv)
            g_ans, g_usage, _ = gemini._parse_output(
                json.dumps({'response': 'Gemini ok', 'usage': {'inputTokens': 20, 'outputTokens': 10, 'totalTokens': 30}}),
                '',
                out_file,
                g_plan,
            )
            self.assertEqual(g_ans, 'Gemini ok')
            self.assertEqual(g_usage.total_tokens, 30)

            oc = OpenCodeCLIAdapter(command='opencode')
            o_plan = oc._build_default_invocation('opencode', RunRequest(agent='OpenCode', model='default', prompt='hi', workspace_root=td), 'hi', out_file)
            o_ans, _, o_meta = oc._parse_output(
                json.dumps({'type': 'text', 'sessionID': 'oc-1', 'part': {'text': 'OpenCode ok'}}) + '\n',
                '',
                out_file,
                o_plan,
            )
            self.assertEqual(o_ans, 'OpenCode ok')
            self.assertEqual(o_meta['session_id'], 'oc-1')

            aider = AiderCLIAdapter(command='aider')
            a_plan = aider._build_default_invocation('aider', RunRequest(agent='Aider', model='deepseek/deepseek-chat', prompt='fix', workspace_root=td), 'fix', out_file)
            self.assertIn('--message-file', a_plan.argv)
            self.assertTrue((Path(td) / 'aider_prompt.txt').is_file())

            custom = CustomCLIAdapter(command='qwen', args=['-p', '{prompt}'])
            rendered, embedded = custom._render_custom_args(RunRequest(agent='Custom-CLI', prompt='hi', workspace_root=td), 'hi')
            self.assertTrue(embedded)
            self.assertEqual(rendered, ['-p', 'hi'])


if __name__ == '__main__':
    unittest.main()
