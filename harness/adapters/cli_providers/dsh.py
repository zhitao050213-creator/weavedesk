from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from ...config import normalize_dsh_profile
from ...protocol import HarnessError, RunRequest, UsageStats
from ..cli_runtime import _one_line, _run_probe, CLIInvocation, _json_event
from ..cli_catalog import (
    DSH_PROVIDER,
    DSH_PERMISSION_MODE,
    resolve_dsh_selection,
    dsh_credentials_available,
)
from ..cli_base import CLIAdapter


class DSHCLIAdapter(CLIAdapter):
    provider_id = 'dsh_cli'
    agent_label = 'DSH'
    binary_candidates = ('dsh', 'dsh.cmd', 'dsh.exe')

    def _health_probe(self, exe: str) -> dict[str, Any]:
        profile = normalize_dsh_profile(self.profile)
        try:
            proc = _run_probe([exe, '--profile', profile, '--help'], timeout=30)
        except subprocess.TimeoutExpired:
            return {'ok': False, 'detail': f'DSH CLI（{profile} profile）启动探测超时'}
        except OSError as exc:
            return {'ok': False, 'detail': f'无法启动 DSH CLI：{exc}'}
        if proc.returncode != 0:
            detail = _one_line(proc.stderr or proc.stdout, 220)
            return {'ok': False, 'detail': f'DSH CLI 无法启动 {profile} 非交互 profile：{detail or proc.returncode}'}
        if not dsh_credentials_available():
            return {
                'ok': False,
                'detail': 'DSH headless 可用，但未检测到可用凭据（DEEPSEEK_API_KEY 或已保存的 DSH 登录）',
            }
        return {'ok': True, 'detail': f'DSH CLI（{profile} 非交互 profile）已就绪，可直接执行（{Path(exe).name}）'}

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> CLIInvocation:
        model, effort = resolve_dsh_selection(req.model or '', req.reasoning_effort or '')
        profile = normalize_dsh_profile(self.profile)
        overlay = output_file.parent / 'dsh-headless-overlay.yml'
        overlay.write_text(
            '\n'.join(
                [
                    '# Generated per run by WeaveDesk Harness; never persisted to a profile.',
                    '- id: credentials',
                    '  disabled: false',
                    '- id: authorization',
                    '  disabled: false',
                    '- id: deepseek-account',
                    '  disabled: false',
                    '- id: agent-default-model',
                    '  config:',
                    f'    provider: {DSH_PROVIDER}',
                    f'    model: {model}',
                    f'    reasoningEffort: {effort}',
                    '',
                ]
            ),
            encoding='utf-8',
        )
        args = [
            '--profile',
            profile,
            '--patch',
            str(overlay),
            '--permission-mode',
            DSH_PERMISSION_MODE,
            '--approval-policy',
            'never',
            '--json',
            '-',
        ]
        if req.native_session_id:
            args[-1:] = ['--session-id', req.native_session_id, '-']
        return CLIInvocation(
            argv=[exe, *args],
            stdin=prompt_text,
            model=model,
            effort=effort,
            meta={
                'provider': DSH_PROVIDER,
                'profile': profile,
                'credential_mode': 'stored-auth-restored',
                'sandbox': DSH_PERMISSION_MODE,
                'approval_policy': 'never',
                'output_format': 'json',
            },
        )

    def _stream_mode(self, plan: CLIInvocation) -> str:
        return 'dsh' if '--json' in plan.argv else 'plain'

    def _failure_detail(self, stdout: str, stderr: str) -> str:
        for line in reversed((stdout or '').splitlines()):
            raw = line.strip()
            if not raw.startswith('{'):
                continue
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if event.get('type') == 'error' and event.get('message'):
                return _one_line(event.get('message'), 380)
            reason = event.get('reason') if isinstance(event.get('reason'), dict) else {}
            err = reason.get('error') if isinstance(reason.get('error'), dict) else {}
            if err.get('message') or err.get('code'):
                return _one_line(f"{err.get('code') or 'ERROR'}: {err.get('message') or ''}", 380)
        return _one_line(stderr or stdout, 380)

    def _parse_output(
        self,
        stdout: str,
        stderr: str,
        output_file: Path,
        plan: CLIInvocation,
    ) -> tuple[str, UsageStats | None, dict[str, Any]]:
        if plan.meta.get('stream_mode') == 'plain':
            return super()._parse_output(stdout, stderr, output_file, plan)
        events = [_json_event(line) for line in stdout.splitlines()]

        final: dict[str, Any] | None = None
        session_id = ''
        for event in events:
            if event.get('type') == 'final':
                final = event
            elif event.get('type') == 'session' and event.get('sessionId'):
                session_id = str(event.get('sessionId'))
        if final is None:
            raise HarnessError('DSH CLI 未返回 final 事件（--json 输出格式异常）', code='empty_response')
        reason = final.get('reason') if isinstance(final.get('reason'), dict) else {}
        kind = str(reason.get('kind') or '').strip()
        if kind != 'completed':
            err = reason.get('error') if isinstance(reason.get('error'), dict) else {}
            raise HarnessError(
                f'DSH 执行未完成（{err.get("code") or kind or "unknown"}）：{err.get("message") or "未返回完成原因"}',
                code='cli_exec_error',
            )
        answer = str(final.get('text') or '').strip()
        input_tokens = 0
        output_tokens = 0
        total_tokens = 0
        cache_read_tokens = 0
        for event in events:
            if event.get('type') != 'status' or event.get('phase') != 'step_end':
                continue
            usage = event.get('usage') if isinstance(event.get('usage'), dict) else {}
            input_tokens += int(usage.get('inputTokens') or 0)
            output_tokens += int(usage.get('outputTokens') or 0)
            cache_read_tokens += int(
                usage.get('cacheReadTokens')
                or usage.get('cachedInputTokens')
                or usage.get('cache_read_tokens')
                or 0
            )
            total_tokens += int(usage.get('totalTokens') or (
                int(usage.get('inputTokens') or 0) + int(usage.get('outputTokens') or 0)
            ))
        measured = UsageStats(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens or (input_tokens + output_tokens),
            exact=bool(total_tokens or input_tokens or output_tokens),
        )
        return answer, measured if measured.exact else None, {
            'session_id': str(final.get('sessionId') or session_id or ''),
            'turn_reason': kind,
            'cache_read_tokens': cache_read_tokens,
            'usage_source': 'dsh-headless-json',
        }
