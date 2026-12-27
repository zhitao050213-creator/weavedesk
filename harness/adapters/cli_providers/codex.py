from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from ...protocol import HarnessError, RunRequest, UsageStats
from ..cli_runtime import _one_line, _run_probe, CLIInvocation, _json_event, _supports_option
from ..cli_catalog import CODEX_SANDBOX_MODE, discover_codex_models, resolve_codex_selection
from ..cli_base import CLIAdapter


class CodexCLIAdapter(CLIAdapter):
    provider_id = 'codex_cli'
    agent_label = 'Codex'
    binary_candidates = ('codex', 'codex.exe', 'codex.cmd')

    def _health_probe(self, exe: str) -> dict[str, Any]:
        try:
            proc = _run_probe([exe, 'login', 'status'], timeout=20)
        except subprocess.TimeoutExpired:
            return {'ok': False, 'detail': 'Codex CLI 登录状态探测超时'}
        except OSError as exc:
            return {'ok': False, 'detail': f'无法启动 Codex CLI：{exc}'}
        if proc.returncode == 0:
            return {'ok': True, 'detail': f'Codex CLI 已登录，可直接执行（{Path(exe).name}）'}
        return {'ok': False, 'detail': 'Codex CLI 尚未登录或凭据已失效，请先在终端执行 codex login'}

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> CLIInvocation:
        requested_model = (req.model or '').strip()
        effort = (req.reasoning_effort or '').strip().lower()
        resolved_model = ''
        if requested_model:
            catalog = discover_codex_models(exe)
            selection = resolve_codex_selection(requested_model, effort, catalog)
            resolved_model = selection['model']
            effort = selection['effort']
        args = [
            'exec',
            '--skip-git-repo-check',
            '--color',
            'never',
            '--sandbox',
            CODEX_SANDBOX_MODE,
            '-o',
            str(output_file),
            '-c',
            'approval_policy="never"',
        ]
        if resolved_model:
            args.extend(['-m', resolved_model])
        if effort:
            args.extend(['-c', f'model_reasoning_effort="{effort}"'])
        if req.native_session_id:
            args.extend(['resume', req.native_session_id])
        args.append('-')
        return CLIInvocation(
            argv=[exe, *args],
            stdin=prompt_text,
            model=resolved_model,
            effort=effort,
            meta={
                'model_source': 'codex debug models' if requested_model else 'codex config default',
                'sandbox': CODEX_SANDBOX_MODE,
                'approval_policy': 'never',
            },
        )

    def _stream_mode(self, plan: CLIInvocation) -> str:
        if plan.meta.get('custom_args'):
            return 'codex' if '--json' in plan.argv else 'plain'
        if not _supports_option(plan.argv[0], ('exec',), '--json'):
            return 'final'
        plan.argv.insert(2, '--json')
        return 'codex'

    def _parse_output(self, stdout, stderr, output_file, plan):
        if plan.meta.get('stream_mode') != 'codex':
            return super()._parse_output(stdout, stderr, output_file, plan)
        last_message = ''
        usage = None
        metadata = {}
        for line in stdout.splitlines():
            event = _json_event(line)
            kind = event.get('type')
            if kind == 'thread.started':
                metadata['thread_id'] = event.get('thread_id')
            if kind == 'turn.failed':
                error = event.get('error') or {}
                raise HarnessError(_one_line(error.get('message') or 'Codex 执行失败'), code='cli_exec_error')
            if kind == 'item.completed':
                item = event.get('item') or {}
                if item.get('type') == 'agent_message':
                    last_message = item.get('text', '')
            if kind == 'turn.completed' and event.get('usage'):
                stats = event['usage']
                metadata['cache_read_tokens'] = int(stats.get('cached_input_tokens') or 0)
                inputs = int(stats.get('input_tokens') or 0)
                outputs = int(stats.get('output_tokens') or 0)
                usage = UsageStats(inputs, outputs, int(stats.get('total_tokens') or inputs + outputs), True)
        answer = self._extract_answer(last_message, '', output_file)
        metadata['usage_source'] = 'codex-json' if usage else 'estimate'
        return answer, usage, metadata

    def _failure_detail(self, stdout: str, stderr: str) -> str:
        for line in reversed((stdout or '').splitlines()):
            ev = _json_event(line)
            if ev.get('type') == 'turn.failed':
                err = ev.get('error') if isinstance(ev.get('error'), dict) else {}
                if err.get('message'):
                    return _one_line(err['message'], 420)
            if ev.get('type') == 'error' and ev.get('message'):
                return _one_line(ev['message'], 420)
        err_lines = [
            ln.strip()
            for ln in (stderr or '').splitlines()
            if ln.strip() and not ln.lstrip().lower().startswith('warning:')
        ]
        cleaned_err = ' '.join(err_lines)
        text = _one_line(cleaned_err or stdout or stderr, 1200)
        return text[-420:] if len(text) > 420 else text
