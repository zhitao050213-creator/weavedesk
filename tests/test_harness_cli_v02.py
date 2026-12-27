"""Regression tests for the real multi-CLI execution path (Codex / DSH / Antigravity).

Everything here is offline: provider catalogs are tiny fictional fixtures and
the only subprocess used is the current Python interpreter as a mock CLI.
Run from repository root:
    python3 -B tests/test_harness_cli_v02.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from harness.adapters import cli  # noqa: E402
from harness.config import HarnessConfigStore  # noqa: E402
from harness.protocol import HarnessError, RunRequest, build_cli_prompt, estimate_tokens  # noqa: E402

AG_MODELS = [
    {'id': 'gemini-4-neon-high', 'name': 'Gemini Neon (High)'},
    {'id': 'gemini-4-neon-medium', 'name': 'Gemini Neon (Medium)'},
    {'id': 'claude-sonnet-5-5-high', 'name': 'Claude Sonnet 5.5 (High)'},
    {'id': 'claude-sonnet-5-5-medium', 'name': 'Claude Sonnet 5.5 (Medium)'},
    {'id': 'claude-sonnet-5-5-low', 'name': 'Claude Sonnet 5.5 (Low)'},
    {'id': 'gemini-pro-orchestrator', 'name': 'Orchestrator (Fixed)'},
]

CODEX_MODELS = [
    {
        'id': 'gpt-6.2-sol',
        'name': 'GPT-6.2-Sol',
        'visibility': 'list',
        'efforts': ['low', 'medium', 'high', 'xhigh'],
        'default_effort': 'low',
    },
    {
        'id': 'codex-auto-review',
        'name': 'Codex Auto Review',
        'visibility': 'hide',
        'efforts': ['low', 'medium'],
        'default_effort': 'medium',
    },
]


class HarnessCliV02Test(unittest.TestCase):
    def setUp(self):
        cli.clear_cli_probe_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()
        cli.clear_cli_probe_cache()

    # ----- config / profile -------------------------------------------------
    def test_dsh_profile_defaults_to_headless_and_legacy_desktop_is_normalized(self):
        store = HarnessConfigStore(self.root / '.local-memory')
        default_cfg = store.load()
        self.assertEqual(default_cfg['cli']['dsh']['profile'], 'headless')

        store.config_file.parent.mkdir(parents=True, exist_ok=True)
        store.config_file.write_text(
            json.dumps({'version': 1, 'cli': {'dsh': {'profile': 'desktop'}}}), encoding='utf-8'
        )
        self.assertEqual(store.load()['cli']['dsh']['profile'], 'headless')

        store.update({'cli': {'dsh': {'profile': 'desktop'}}})
        self.assertEqual(store.load()['cli']['dsh']['profile'], 'headless')

        store.update({'cli': {'dsh': {'profile': 'my-headless-copy'}}})
        self.assertEqual(store.load()['cli']['dsh']['profile'], 'my-headless-copy')

    # ----- Antigravity ------------------------------------------------------
    def test_antigravity_model_resolution_family_variant_and_errors(self):
        families = cli.antigravity_model_families(AG_MODELS)
        self.assertEqual(families, ['gemini-4-neon', 'claude-sonnet-5-5'])
        self.assertNotIn('gemini-pro-orchestrator', families)

        sel = cli.resolve_antigravity_selection('claude-sonnet-5-5', 'medium', AG_MODELS)
        self.assertEqual(sel['model_arg'], 'claude-sonnet-5-5')
        self.assertEqual(sel['effort_arg'], 'medium')
        self.assertEqual(sel['actual_model'], 'claude-sonnet-5-5-medium')

        # Display names from `agy models` are accepted aliases for the real id.
        sel = cli.resolve_antigravity_selection('Claude Sonnet 5.5 (High)', '', AG_MODELS)
        self.assertEqual(sel['model_arg'], 'claude-sonnet-5-5-high')
        self.assertEqual(sel['actual_model'], 'claude-sonnet-5-5-high')
        self.assertEqual(sel['applied_effort'], 'high')

        # A variant slug plus a different --effort resolves to the requested variant.
        sel = cli.resolve_antigravity_selection('claude-sonnet-5-5-low', 'high', AG_MODELS)
        self.assertEqual(sel['actual_model'], 'claude-sonnet-5-5-high')
        self.assertEqual(sel['effort_arg'], 'high')

        with self.assertRaises(HarnessError) as ctx:
            cli.resolve_antigravity_selection('Gemini 3 Pro (High)', 'high', AG_MODELS)
        self.assertEqual(ctx.exception.code, 'unsupported_model')
        self.assertIn('claude-sonnet-5-5', str(ctx.exception))

        with self.assertRaises(HarnessError) as ctx:
            cli.resolve_antigravity_selection('claude-sonnet-5-5', 'max', AG_MODELS)
        self.assertEqual(ctx.exception.code, 'unsupported_effort')
        self.assertIn('low', str(ctx.exception))

        with self.assertRaises(HarnessError) as ctx:
            cli.resolve_antigravity_selection('gemini-pro-orchestrator', 'low', AG_MODELS)
        self.assertEqual(ctx.exception.code, 'unsupported_effort')

    def test_antigravity_invocation_uses_model_effort_json_and_scoped_read_allow(self):
        adapter = cli.AntigravityCLIAdapter(timeout=5)
        output_file = self.root / 'last_message.txt'
        req = RunRequest(
            prompt='读文件',
            agent='Antigravity',
            model='claude-sonnet-5-5',
            reasoning_effort='medium',
            workspace_root=str(self.root),
        )
        with patch('harness.adapters.cli_providers.antigravity.discover_antigravity_models', return_value=AG_MODELS):
            plan = adapter._build_default_invocation(r'C:\fake\agy.exe', req, 'PROMPT', output_file)

        self.assertEqual(plan.model, 'claude-sonnet-5-5-medium')
        self.assertEqual(plan.effort, 'medium')
        self.assertEqual(plan.argv[0], r'C:\fake\agy.exe')
        self.assertEqual(plan.argv[1:3], ['-p', 'PROMPT'])
        self.assertEqual(plan.argv[plan.argv.index('--model') + 1], 'claude-sonnet-5-5')
        self.assertEqual(plan.argv[plan.argv.index('--effort') + 1], 'medium')
        self.assertEqual(plan.argv[plan.argv.index('--output-format') + 1], 'json')
        self.assertNotIn('--dangerously-skip-permissions', plan.argv)
        self.assertIsNone(plan.stdin)

        settings_path = Path(plan.argv[plan.argv.index('--settings') + 1])
        self.assertTrue(settings_path.is_file())
        payload = json.loads(settings_path.read_text(encoding='utf-8'))
        target = self.root.resolve().as_posix()
        self.assertEqual(payload, {'permissions': {'allow': [f'read_file({target})']}})
        self.assertEqual(plan.meta['permission_scope'], f'read_file({target})')

    def test_antigravity_json_parsing_uses_measured_usage_and_real_model(self):
        adapter = cli.AntigravityCLIAdapter(timeout=5)
        plan = cli.CLIInvocation(argv=['agy'], model='claude-sonnet-5-5-low', effort='low')
        stdout = json.dumps(
            {
                'conversation_id': 'conv-1',
                'status': 'SUCCESS',
                'response': 'ANSWER\n',
                'duration_seconds': 2.5,
                'num_turns': 1,
                'usage': {
                    'input_tokens': 100,
                    'output_tokens': 7,
                    'thinking_tokens': 3,
                    'cache_read_tokens': 50,
                    'total_tokens': 107,
                },
            }
        )
        answer, usage, meta = adapter._parse_output(stdout, '', self.root / 'none', plan)
        self.assertEqual(answer, 'ANSWER')
        self.assertTrue(usage.exact)
        self.assertEqual((usage.input_tokens, usage.output_tokens, usage.total_tokens), (100, 7, 107))
        self.assertEqual(meta['conversation_id'], 'conv-1')
        self.assertEqual(meta['thinking_tokens'], 3)

        error_out = json.dumps({'status': 'ERROR', 'error': 'quota reached', 'response': ''})
        with self.assertRaises(HarnessError) as ctx:
            adapter._parse_output(error_out, '', self.root / 'none', plan)
        self.assertEqual(ctx.exception.code, 'cli_exec_error')
        self.assertIn('quota reached', str(ctx.exception))
        self.assertIn('quota reached', adapter._failure_detail(error_out, ''))

    # ----- Codex ------------------------------------------------------------
    def test_codex_model_effort_validation_and_invocation(self):
        self.assertEqual(
            cli.resolve_codex_selection('gpt-6.2-sol', 'medium', CODEX_MODELS),
            {'model': 'gpt-6.2-sol', 'effort': 'medium'},
        )
        self.assertEqual(cli.resolve_codex_selection('GPT-6.2-Sol', 'high', CODEX_MODELS)['model'], 'gpt-6.2-sol')
        with self.assertRaises(HarnessError) as ctx:
            cli.resolve_codex_selection('gpt-5.4', 'medium', CODEX_MODELS)
        self.assertEqual(ctx.exception.code, 'unsupported_model')
        self.assertIn('gpt-6.2-sol', str(ctx.exception))
        with self.assertRaises(HarnessError) as ctx:
            cli.resolve_codex_selection('gpt-6.2-sol', 'ultra', CODEX_MODELS)
        self.assertEqual(ctx.exception.code, 'unsupported_effort')

        adapter = cli.CodexCLIAdapter(timeout=5)
        req = RunRequest(
            prompt='读文件',
            agent='Codex',
            model='gpt-6.2-sol',
            reasoning_effort='medium',
            workspace_root=str(self.root),
        )
        with patch('harness.adapters.cli_providers.codex.discover_codex_models', return_value=CODEX_MODELS):
            plan = adapter._build_default_invocation(r'C:\fake\codex.cmd', req, 'PROMPT', self.root / 'out.txt')
        self.assertEqual(plan.model, 'gpt-6.2-sol')
        self.assertEqual(plan.effort, 'medium')
        self.assertEqual(plan.stdin, 'PROMPT')
        argv = plan.argv
        self.assertEqual(argv[1], 'exec')
        self.assertIn('--skip-git-repo-check', argv)
        self.assertEqual(argv[argv.index('--sandbox') + 1], 'workspace-write')
        self.assertEqual(argv[argv.index('-m') + 1], 'gpt-6.2-sol')
        self.assertIn('model_reasoning_effort="medium"', argv)
        self.assertIn('approval_policy="never"', argv)
        self.assertEqual(argv[-1], '-')
        self.assertFalse(any('dangerously' in token for token in argv))

    def test_codex_and_dsh_catalog_parsers(self):
        parsed = cli._parse_codex_models_payload(
            {
                'models': [
                    {
                        'slug': 'gpt-6.2-sol',
                        'display_name': 'GPT-6.2-Sol',
                        'visibility': 'list',
                        'default_reasoning_level': 'low',
                        'supported_reasoning_levels': [{'effort': 'low'}, {'effort': 'medium'}, {'effort': 'high'}],
                    },
                    {
                        'slug': 'codex-auto-review',
                        'display_name': 'Codex Auto Review',
                        'visibility': 'hide',
                        'supported_reasoning_levels': [{'effort': 'medium'}],
                    },
                ]
            }
        )
        by_id = {m['id']: m for m in parsed}
        self.assertEqual(by_id['gpt-6.2-sol']['efforts'], ['low', 'medium', 'high'])
        self.assertEqual(by_id['gpt-6.2-sol']['name'], 'GPT-6.2-Sol')
        self.assertEqual(by_id['gpt-6.2-sol']['visibility'], 'list')

        ag = cli._parse_antigravity_models_output(
            'Fetching available models...\nclaude-sonnet-5-5-low\tClaude Sonnet 5.5 (Low)\n\n'
        )
        self.assertEqual(ag, [{'id': 'claude-sonnet-5-5-low', 'name': 'Claude Sonnet 5.5 (Low)'}])

    # ----- DSH --------------------------------------------------------------
    def test_dsh_validation_and_default_headless_invocation_overlay(self):
        self.assertEqual(cli.resolve_dsh_selection('deepseek-flash', 'low'), ('deepseek-flash', 'low'))
        self.assertEqual(cli.resolve_dsh_selection('deepseek-v4-pro', 'max'), ('deepseek-v4-pro', 'max'))
        self.assertEqual(cli.resolve_dsh_selection('', ''), ('deepseek-flash', 'high'))
        with self.assertRaises(HarnessError) as ctx:
            cli.resolve_dsh_selection('gpt-6.2-sol', 'low')
        self.assertEqual(ctx.exception.code, 'unsupported_model')
        with self.assertRaises(HarnessError) as ctx:
            cli.resolve_dsh_selection('deepseek-flash', 'medium')
        self.assertEqual(ctx.exception.code, 'unsupported_effort')
        self.assertIn('medium', str(ctx.exception))

        # Legacy 'desktop' is never passed to the CLI.
        adapter = cli.DSHCLIAdapter(profile='desktop', timeout=5)
        req = RunRequest(
            prompt='读文件',
            agent='DSH',
            model='deepseek-v4-pro',
            reasoning_effort='max',
            workspace_root=str(self.root),
        )
        output_file = self.root / 'last_message.txt'
        plan = adapter._build_default_invocation('dsh', req, 'PROMPT', output_file)
        self.assertEqual(plan.model, 'deepseek-v4-pro')
        self.assertEqual(plan.effort, 'max')
        self.assertEqual(plan.stdin, 'PROMPT')
        self.assertEqual(plan.argv[:4], ['dsh', '--profile', 'headless', '--patch'])
        overlay = Path(plan.argv[4])
        self.assertEqual(overlay, output_file.parent / 'dsh-headless-overlay.yml')
        text = overlay.read_text(encoding='utf-8')
        self.assertIn('provider: deepseek-official', text)
        self.assertIn('model: deepseek-v4-pro', text)
        self.assertIn('reasoningEffort: max', text)
        self.assertIn('- id: credentials\n  disabled: false', text)
        self.assertIn('- id: authorization\n  disabled: false', text)
        self.assertIn('- id: deepseek-account\n  disabled: false', text)
        argv = plan.argv
        self.assertEqual(argv[argv.index('--permission-mode') + 1], 'workspace-write')
        self.assertEqual(argv[argv.index('--approval-policy') + 1], 'never')
        self.assertEqual(argv[argv.index('--json') + 1], '-')
        self.assertNotIn('dangerously', ' '.join(argv).lower())

    def test_dsh_events_parsing_measured_usage_and_error_reason(self):
        adapter = cli.DSHCLIAdapter(timeout=5)
        plan = cli.CLIInvocation(argv=['dsh'], model='deepseek-flash', effort='low')
        events = [
            {'type': 'session', 'sessionId': 'session-1', 'cwd': 'x'},
            {'type': 'status', 'phase': 'step_end', 'turn': 1, 'step': 1,
             'usage': {'inputTokens': 8394, 'outputTokens': 6, 'totalTokens': 8400}},
            {'type': 'final', 'sessionId': 'session-1', 'reason': {'kind': 'completed'}, 'text': 'WD_OK'},
        ]
        stdout = '\n'.join(json.dumps(e) for e in events)
        answer, usage, meta = adapter._parse_output(stdout, '', self.root / 'none', plan)
        self.assertEqual(answer, 'WD_OK')
        self.assertTrue(usage.exact)
        self.assertEqual((usage.input_tokens, usage.output_tokens, usage.total_tokens), (8394, 6, 8400))
        self.assertEqual(meta['session_id'], 'session-1')
        self.assertEqual(meta['turn_reason'], 'completed')

        error_events = [
            {'type': 'session', 'sessionId': 'session-2'},
            {'type': 'final', 'sessionId': 'session-2', 'reason': {
                'kind': 'error',
                'error': {'code': 'UNSUPPORTED_REASONING_EFFORT', 'message': 'no medium effort'},
            }, 'text': ''},
        ]
        error_out = '\n'.join(json.dumps(e) for e in error_events)
        with self.assertRaises(HarnessError) as ctx:
            adapter._parse_output(error_out, '', self.root / 'none', plan)
        self.assertIn('UNSUPPORTED_REASONING_EFFORT', str(ctx.exception))
        self.assertIn('UNSUPPORTED_REASONING_EFFORT', adapter._failure_detail(error_out, ''))

    # ----- self check + honest RunResult.model with a mock CLI --------------
    def _script(self, body):
        script = self.root / 'offline.py'
        script.write_text('import sys, time, pathlib, subprocess, json\n' + body, encoding='utf-8')
        return str(script)

    def _request(self):
        return RunRequest(prompt='虚构问题', agent='CLI', workspace_root=str(self.root), timeout=5)

    def test_workspace_required_before_any_cli_process(self):
        marker = self.root / 'executed.txt'
        script = self._script(
            f'pathlib.Path({str(marker)!r}).write_text(str(pathlib.Path.cwd()), encoding="utf-8")\n'
            'print("OK")\n'
        )
        project = self.root / '虚构 项目'
        project.mkdir()
        req = self._request()
        for adapter_type in (cli.CodexCLIAdapter, cli.DSHCLIAdapter, cli.AntigravityCLIAdapter):
            adapter = adapter_type(command=sys.executable, args=[script])
            for streaming in (False, True):
                with self.subTest(provider=adapter.provider_id, streaming=streaming):
                    with patch.object(cli.subprocess, 'Popen', wraps=cli.subprocess.Popen) as launch:
                        for invalid in ('', '   ', str(self.root / 'missing'), script):
                            req.workspace_root = invalid
                            with self.assertRaisesRegex(HarnessError, '项目工作目录') as ctx:
                                if streaming:
                                    list(adapter.run_stream(req))
                                else:
                                    adapter.run(req)
                            self.assertEqual(ctx.exception.code, 'invalid_config')
                        launch.assert_not_called()
                    self.assertFalse(marker.exists())
                    req.workspace_root = str(project)
                    result = list(adapter.run_stream(req))[-1]['result'] if streaming else adapter.run(req)
                    self.assertEqual(result.answer, 'OK')
                    self.assertEqual(Path(marker.read_text(encoding='utf-8')), project.resolve())
                    marker.unlink()

    def test_workspace_removed_after_status_and_explicit_self_check(self):
        project = self.root / 'temporary-project'
        project.mkdir()
        adapter = cli.CodexCLIAdapter(command=sys.executable, args=[str(self._mock_cli_script())])
        self.assertTrue(adapter.self_check(workspace_root=str(project))['ok'])
        req = self._request()
        req.workspace_root = str(project)
        stream = adapter.run_stream(req)
        self.assertEqual(next(stream)['type'], 'status')
        project.rmdir()
        with patch.object(cli.subprocess, 'Popen', wraps=cli.subprocess.Popen) as launch:
            with self.assertRaisesRegex(HarnessError, '项目工作目录'):
                list(stream)
            self.assertEqual(adapter.self_check(workspace_root=str(project))['code'], 'invalid_config')
            launch.assert_not_called()

    def test_incremental_providers_before_exit(self):
        usage = {'input_tokens': 20, 'output_tokens': 3, 'total_tokens': 23}
        cases = [
            (cli.CodexCLIAdapter, ['--json'],
             {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '回答'}},
             [{'type': 'turn.completed', 'usage': usage}]),
            (cli.AntigravityCLIAdapter, ['--output-format', 'stream-json'],
             {'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'text_delta': '回'}},
             [{'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'text_delta': '答'}},
              {'event': 'result', 'result': {'response': '回答', 'status': 'SUCCESS', 'usage': usage}}]),
            (cli.DSHCLIAdapter, ['--json'], {'type': 'text', 'text': '回'},
             [{'type': 'text', 'text': '答'},
              {'type': 'status', 'phase': 'step_end', 'usage': {'inputTokens': 20, 'outputTokens': 3}},
              {'type': 'final', 'reason': {'kind': 'completed'}, 'text': '回答'}]),
        ]
        for adapter_type, flags, first, rest in cases:
            with self.subTest(adapter=adapter_type):
                gate = self.root / adapter_type.__name__
                script = self._script(
                    'sys.stdin.read()\n'
                    'sys.stderr.write("x" * 200000)\n'
                    f'print(json.dumps({first!r}), flush=True)\n'
                    f'while not pathlib.Path({gate.name!r}).exists(): time.sleep(.02)\n'
                    f'for item in {rest!r}: print(json.dumps(item))\n'
                )
                adapter = adapter_type(command=sys.executable, args=[script, *flags, '{model}', '{effort}'])
                req = self._request()
                req.model, req.reasoning_effort = 'fiction', 'low'
                stream = adapter.run_stream(req)
                first_delta = next(ev for ev in stream if ev['type'] == 'delta')
                gate.touch()
                events = [first_delta, *stream]
                self.assertEqual(''.join(e['text'] for e in events if e['type'] == 'delta'), '回答')
                result = events[-1]['result']
                self.assertEqual((result.answer, result.model, result.raw_meta['applied_effort']), ('回答', 'fiction', 'low'))
                self.assertTrue(result.usage.exact)
                self.assertEqual(result.usage.total_tokens, 23)

    def test_default_stream_capabilities(self):
        for adapter, expected in [(cli.CodexCLIAdapter(), 'codex'), (cli.AntigravityCLIAdapter(), 'agy')]:
            with self.subTest(provider=expected), patch(f'{type(adapter).__module__}._supports_option', return_value=False) as probe:
                plan = adapter._build_default_invocation('mock', self._request(), 'prompt', self.root / 'out')
                original = plan.argv.copy()
                self.assertEqual(adapter._stream_mode(plan), 'final')
                self.assertEqual(plan.argv, original)
                probe.return_value = True
                self.assertEqual(adapter._stream_mode(plan), expected)
                self.assertIn('--json' if expected == 'codex' else 'stream-json', plan.argv)

    def test_structured_failure_after_partial(self):
        script = self._script(
            'print(json.dumps(dict(type="text", text="半段")))\n'
            'print(json.dumps(dict(type="final", reason=dict(kind="error"))))\n'
        )
        adapter = cli.DSHCLIAdapter(command=sys.executable, args=[script, '--json'])
        stream = adapter.run_stream(self._request())
        self.assertEqual(next(e for e in stream if e['type'] == 'delta')['text'], '半段')
        with self.assertRaisesRegex(HarnessError, 'error'):
            list(stream)

    def test_final_only_fallback_and_missing_usage(self):
        script = self._script('print(json.dumps(dict(status="SUCCESS", response="完整正文")))\n')
        adapter = cli.AntigravityCLIAdapter(command=sys.executable, args=[script, '--output-format', 'json'])
        events = list(adapter.run_stream(self._request()))
        self.assertTrue(any('仅返回最终' in e.get('message', '') for e in events))
        self.assertEqual([e['text'] for e in events if e['type'] == 'delta'], ['完整正文'])
        self.assertFalse(events[-1]['result'].usage.exact)

    def test_cancel_tree_without_newline(self):
        child = "import pathlib,time;time.sleep(1.5);pathlib.Path('orphan').touch()"
        script = self._script(
            f'subprocess.Popen([sys.executable, "-c", {child!r}])\n'
            'print("半段", end="", flush=True)\ntime.sleep(10)\n'
        )
        adapter = cli.CLIAdapter(command=sys.executable, args=[script])
        cancel = threading.Event()
        stream = adapter.run_stream(self._request(), cancel)
        self.assertEqual(next(e for e in stream if e['type'] == 'delta')['text'], '半段')
        cancel.set()
        self.assertEqual(list(stream), [{'type': 'cancelled', 'partial': '半段'}])
        time.sleep(1.8)
        self.assertFalse((self.root / 'orphan').exists())
        self.assertEqual(list(adapter.run_stream(self._request(), cancel)), [{'type': 'cancelled', 'partial': ''}])

    def test_silent_cancel_timeout_and_exit_failure(self):
        script = self._script('time.sleep(10)\n')
        adapter = cli.CLIAdapter(command=sys.executable, args=[script])
        cancel = threading.Event()
        timer = threading.Timer(.35, cancel.set)
        timer.start()
        req = self._request()
        req.prompt = '问' * 100000
        self.assertEqual(list(adapter.run_stream(req, cancel))[-1]['type'], 'cancelled')
        req.timeout = .3
        with self.assertRaises(HarnessError) as ctx:
            adapter.run(req)
        self.assertEqual(ctx.exception.code, 'timeout')
        self._script('print("partial", flush=True)\nsys.exit("offline failure")\n')
        with self.assertRaisesRegex(HarnessError, 'offline failure'):
            list(adapter.run_stream(self._request()))

    def _mock_cli_script(self) -> Path:
        script = self.root / 'mock_cli.py'
        script.write_text(
            '\n'.join(
                [
                    'import pathlib, sys',
                    'prompt = sys.stdin.read()',
                    'probes = list(pathlib.Path(".").glob("weavedesk-selfcheck*.txt"))',
                    'print(probes[0].read_text(encoding="utf-8").strip() if probes else "MISSING")',
                ]
            ),
            encoding='utf-8',
        )
        return script

    def test_self_check_reads_probe_and_only_claimed_model_when_passed(self):
        script = self._mock_cli_script()
        adapter = cli.CLIAdapter(
            command=sys.executable,
            args=[str(script), '--model', '{model}', '--effort', '{effort}'],
            timeout=15,
        )
        res = adapter.self_check(model='mock-model', reasoning_effort='high')
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['model'], 'mock-model')
        self.assertEqual(res['applied_effort'], 'high')
        self.assertTrue(res['answer_excerpt'].startswith('WD_SELFCHECK_'))

        # Without {model} in the args template the requested model is NOT passed
        # to the real process, so RunResult.model must not pretend it was used.
        adapter2 = cli.CLIAdapter(command=sys.executable, args=[str(script)], timeout=15)
        result = adapter2.run(
            RunRequest(prompt='x', agent='CLI', model='unused-model', reasoning_effort='high', workspace_root=str(self.root))
        )
        self.assertEqual(result.model, 'cli-default')
        self.assertEqual(result.raw_meta['requested_model'], 'unused-model')
        self.assertEqual(result.raw_meta['applied_model'], 'cli-default')

        adapter3 = cli.CLIAdapter(
            command=sys.executable,
            args=[str(script), '--model', '{model}', '--effort', '{effort}'],
            timeout=15,
        )
        result3 = adapter3.run(
            RunRequest(prompt='x', agent='CLI', model='real-model', reasoning_effort='high', workspace_root=str(self.root))
        )
        self.assertEqual(result3.model, 'real-model')
        self.assertEqual(result3.raw_meta['applied_effort'], 'high')

    def test_self_check_reports_failure_when_cli_does_not_return_probe(self):
        script = self.root / 'bad_cli.py'
        script.write_text('import sys\nsys.stdin.read()\nprint("not the token")\n', encoding='utf-8')
        adapter = cli.CLIAdapter(command=sys.executable, args=[str(script)], timeout=15)
        res = adapter.self_check(model='mock-model', reasoning_effort='low')
        self.assertFalse(res['ok'])
        self.assertIn('真实执行自检失败', res['detail'])

    def test_native_session_resume_flags_metadata_and_slim_prompt(self):
        base_req = RunRequest(
            prompt='请总结第二节的改动。',
            agent='Codex',
            model='gpt-6.2-sol',
            reasoning_effort='medium',
            workspace_root=str(self.root),
            global_rules=[{'title': '语言规范', 'content': '统一使用简体中文回复。'}],
            pinned_decisions=[{'event_id': 'D-1', 'topic': '采样率', 'status': '现行', 'summary': '固定 200Hz'}],
            resources=[{'path': 'docs/spec.md', 'content': '超长参考说明书正文' * 40}],
            history=[
                {'role': 'user', 'content': '第一轮问题'},
                {'role': 'assistant', 'content': '第一轮回答'},
            ],
        )
        first_prompt = build_cli_prompt(base_req)
        self.assertIn('统一使用简体中文回复', first_prompt)
        self.assertIn('固定 200Hz', first_prompt)
        self.assertIn('超长参考说明书正文', first_prompt)
        self.assertIn('第一轮回答', first_prompt)

        resumed_req = RunRequest(
            **{
                **base_req.__dict__,
                'native_session_id': 'thread-prev-01',
                'recalled_memories': [],
            }
        )
        slim_prompt = build_cli_prompt(resumed_req)
        self.assertEqual(slim_prompt, '请总结第二节的改动。')
        self.assertLess(estimate_tokens(slim_prompt), estimate_tokens(first_prompt) // 5)

        resumed_with_mem = RunRequest(
            **{
                **resumed_req.__dict__,
                'recalled_memories': [
                    {
                        'tier': '热记忆',
                        'source': 'DSH',
                        'created_at': '2026-12-26T10:00:00',
                        'prompt_preview': '跨会话问题',
                        'answer_excerpt': '跨会话核验结论 42',
                    }
                ],
            }
        )
        mem_prompt = build_cli_prompt(resumed_with_mem)
        self.assertIn('跨会话核验结论 42', mem_prompt)
        self.assertIn('请总结第二节的改动。', mem_prompt)
        self.assertNotIn('超长参考说明书正文', mem_prompt)
        self.assertNotIn('第一轮回答', mem_prompt)

        # Codex resume argv + thread.started / cached_input_tokens parsing
        codex_adapter = cli.CodexCLIAdapter(timeout=5)
        with patch('harness.adapters.cli_providers.codex.discover_codex_models', return_value=CODEX_MODELS):
            codex_plan = codex_adapter._build_default_invocation(
                r'C:\fake\codex.cmd', resumed_req, slim_prompt, self.root / 'out.txt'
            )
        self.assertEqual(codex_plan.argv[-3:], ['resume', 'thread-prev-01', '-'])
        codex_plan.meta['stream_mode'] = 'codex'
        codex_stdout = '\n'.join(
            [
                json.dumps({'type': 'thread.started', 'thread_id': 'thread-prev-01'}),
                json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '续聊完成'}}),
                json.dumps(
                    {
                        'type': 'turn.completed',
                        'usage': {
                            'input_tokens': 15200,
                            'cached_input_tokens': 14800,
                            'output_tokens': 45,
                            'total_tokens': 15245,
                        },
                    }
                ),
            ]
        )
        ans, usage, meta = codex_adapter._parse_output(codex_stdout, '', self.root / 'none', codex_plan)
        self.assertEqual(ans, '续聊完成')
        self.assertEqual(meta['thread_id'], 'thread-prev-01')
        self.assertEqual(meta['cache_read_tokens'], 14800)
        self.assertEqual(usage.total_tokens, 15245)

        # Antigravity --conversation + stream-json upgrade
        agy_adapter = cli.AntigravityCLIAdapter(timeout=5)
        agy_req = RunRequest(
            prompt='继续',
            agent='Antigravity',
            model='claude-sonnet-5-5',
            reasoning_effort='low',
            workspace_root=str(self.root),
            native_session_id='conv-prev-02',
        )
        with patch('harness.adapters.cli_providers.antigravity.discover_antigravity_models', return_value=AG_MODELS):
            agy_plan = agy_adapter._build_default_invocation(r'C:\fake\agy.exe', agy_req, '继续', self.root / 'out.txt')
        self.assertEqual(agy_plan.argv[agy_plan.argv.index('--conversation') + 1], 'conv-prev-02')
        with patch('harness.adapters.cli_providers.antigravity._supports_option', return_value=True):
            self.assertEqual(agy_adapter._stream_mode(agy_plan), 'agy')
        self.assertEqual(agy_plan.argv[agy_plan.argv.index('--output-format') + 1], 'stream-json')

        # DSH --session-id + cacheReadTokens aggregation
        dsh_adapter = cli.DSHCLIAdapter(timeout=5)
        dsh_req = RunRequest(
            prompt='继续',
            agent='DSH',
            model='deepseek-flash',
            reasoning_effort='low',
            workspace_root=str(self.root),
            native_session_id='session-prev-03',
        )
        dsh_plan = dsh_adapter._build_default_invocation('dsh', dsh_req, '继续', self.root / 'out.txt')
        self.assertEqual(dsh_plan.argv[-3:], ['--session-id', 'session-prev-03', '-'])
        dsh_stdout = '\n'.join(
            [
                json.dumps({'type': 'session', 'sessionId': 'session-prev-03'}),
                json.dumps(
                    {
                        'type': 'status',
                        'phase': 'step_end',
                        'usage': {'inputTokens': 6100, 'outputTokens': 30, 'cacheReadTokens': 5800},
                    }
                ),
                json.dumps({'type': 'final', 'sessionId': 'session-prev-03', 'reason': {'kind': 'completed'}, 'text': 'OK'}),
            ]
        )
        _, _, dsh_meta = dsh_adapter._parse_output(dsh_stdout, '', self.root / 'none', dsh_plan)
        self.assertEqual(dsh_meta['session_id'], 'session-prev-03')
        self.assertEqual(dsh_meta['cache_read_tokens'], 5800)

        # Custom args template disables native_session_id assumption and keeps full context
        echo_script = self._script('sys.stdout.write(sys.stdin.read())\n')
        custom_adapter = cli.CodexCLIAdapter(command=sys.executable, args=[echo_script])
        custom_res = custom_adapter.run(resumed_req)
        self.assertFalse(custom_res.raw_meta['resumed'])
        self.assertIn('超长参考说明书正文', custom_res.answer)

    def test_cleanup_temp_dir_retries_permission_error_without_raising(self):
        flaky_dir = self.root / 'flaky-temp'
        flaky_dir.mkdir()
        (flaky_dir / 'last_message.txt').write_text('x', encoding='utf-8')
        real_rmtree = cli.shutil.rmtree
        calls = {'count': 0}

        def flaky_rmtree(target, ignore_errors=False):
            calls['count'] += 1
            if calls['count'] <= 2 and not ignore_errors:
                raise PermissionError(32, '另一个程序正在使用此文件')
            return real_rmtree(target, ignore_errors=ignore_errors)

        with patch('harness.adapters.cli.shutil.rmtree', side_effect=flaky_rmtree):
            cli._cleanup_temp_dir(flaky_dir, retries=4, delay=0.001)
        self.assertEqual(calls['count'], 3)
        self.assertFalse(flaky_dir.exists())

        locked_dir = self.root / 'locked-temp'
        locked_dir.mkdir()

        def always_locked(target, ignore_errors=False):
            if not ignore_errors:
                raise PermissionError(32, '句柄仍未释放')

        with patch('harness.adapters.cli.shutil.rmtree', side_effect=always_locked):
            cli._cleanup_temp_dir(locked_dir, retries=2, delay=0.001)
        real_rmtree(locked_dir, ignore_errors=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
