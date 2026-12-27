from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from ...protocol import HarnessError, RunRequest, UsageStats
from ..cli_runtime import _one_line, _run_probe, CLIInvocation, _supports_option
from ..cli_catalog import (
    ANTIGRAVITY_ALLOWED_EFFORTS,
    discover_antigravity_models,
    resolve_antigravity_selection,
)
from ..cli_base import CLIAdapter


def _parse_agy_json(stdout: str) -> dict[str, Any] | None:
    text = (stdout or '').strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        return data.get('result', data) if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        raw = line.strip()
        if not (raw.startswith('{') and raw.endswith('}')):
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data.get('result', data)
    return None


class AntigravityCLIAdapter(CLIAdapter):
    provider_id = 'antigravity_cli'
    agent_label = 'Antigravity'
    binary_candidates = ('agy', 'antigravity', 'antigravity.cmd', 'antigravity.exe')

    def _health_probe(self, exe: str) -> dict[str, Any]:
        try:
            proc = _run_probe([exe, 'login', '--status'], timeout=20)
        except subprocess.TimeoutExpired:
            return {'ok': False, 'detail': 'Antigravity CLI 账号状态探测超时'}
        except OSError as exc:
            return {'ok': False, 'detail': f'无法启动 Antigravity CLI：{exc}'}
        if proc.returncode == 0:
            return {'ok': True, 'detail': f'Antigravity CLI 已登录，可直接执行（{Path(exe).name}）'}
        return {'ok': False, 'detail': 'Antigravity CLI 尚未登录或凭据已失效，请先在终端完成 agy login'}

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> CLIInvocation:
        requested_model = (req.model or '').strip()
        selection: dict[str, str] = {
            'model_arg': '',
            'effort_arg': '',
            'actual_model': '',
            'applied_effort': '',
            'family': '',
        }
        if requested_model:
            catalog = discover_antigravity_models(exe)
            selection = resolve_antigravity_selection(requested_model, req.reasoning_effort or '', catalog)
        elif (req.reasoning_effort or '').strip():
            eff = (req.reasoning_effort or '').strip().lower()
            if eff not in ANTIGRAVITY_ALLOWED_EFFORTS:
                raise HarnessError(
                    f'Antigravity 不支持推理强度「{eff}」；可用：{", ".join(ANTIGRAVITY_ALLOWED_EFFORTS)}',
                    code='unsupported_effort',
                )
            selection['effort_arg'] = eff
            selection['applied_effort'] = eff

        args = ['-p', prompt_text, '--output-format', 'json']
        if req.native_session_id:
            args.extend(['--conversation', req.native_session_id])
        if selection['model_arg']:
            args.extend(['--model', selection['model_arg']])
        if selection['effort_arg']:
            args.extend(['--effort', selection['effort_arg']])

        # Minimal permission fix: headless mode cannot answer permission prompts,
        # and hidden/system paths (e.g. .git/HEAD, needed for git status) are
        # auto-denied even inside the workspace. Scope a session-only read_file
        # allow rule to this workspace; never pass --dangerously-skip-permissions.
        meta: dict[str, Any] = {'permission_mode': 'workspace-read-allow'}
        root_str = (req.workspace_root or '').strip()
        if root_str:
            root = Path(root_str).expanduser()
            if root.is_dir():
                target = root.resolve().as_posix()
                settings_file = output_file.parent / 'agy-session-settings.json'
                settings_file.write_text(
                    json.dumps({'permissions': {'allow': [f'read_file({target})']}}, ensure_ascii=False, separators=(',', ':')),
                    encoding='utf-8',
                )
                args.extend(['--settings', str(settings_file)])
                meta['permission_scope'] = f'read_file({target})'
        return CLIInvocation(
            argv=[exe, *args],
            stdin=None,
            model=selection['actual_model'],
            effort=selection['applied_effort'],
            meta=meta,
        )

    def _stream_mode(self, plan: CLIInvocation) -> str:
        if plan.meta.get('custom_args'):
            if 'stream-json' in plan.argv:
                return 'agy'
            return 'final' if '--output-format' in plan.argv and 'json' in plan.argv else 'plain'
        if not _supports_option(plan.argv[0], (), 'stream-json'):
            return 'final'
        plan.argv[plan.argv.index('--output-format') + 1] = 'stream-json'
        return 'agy'

    def _failure_detail(self, stdout: str, stderr: str) -> str:
        data = _parse_agy_json(stdout)
        if data and data.get('error'):
            return _one_line(f"{data.get('status') or 'ERROR'}: {data.get('error')}", 380)
        return _one_line(stderr or stdout, 380)

    def _parse_output(
        self,
        stdout: str,
        stderr: str,
        output_file: Path,
        plan: CLIInvocation,
    ) -> tuple[str, UsageStats | None, dict[str, Any]]:
        data = _parse_agy_json(stdout)
        if plan.meta.get('stream_mode') in ('agy', 'final') and (not isinstance(data, dict) or 'status' not in data):
            raise HarnessError('Antigravity 未返回 result', code='empty_response')
        if data is None:
            return super()._parse_output(stdout, stderr, output_file, plan)
        status = str(data.get('status') or '').strip().upper()
        if status and status != 'SUCCESS':
            raise HarnessError(
                f'Antigravity 执行失败（{status}）：{data.get("error") or "未知错误"}',
                code='cli_exec_error',
            )
        answer = str(data.get('response') or '').strip()
        raw_usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
        input_tokens = int(raw_usage.get('input_tokens') or 0)
        output_tokens = int(raw_usage.get('output_tokens') or 0)
        total_tokens = int(raw_usage.get('total_tokens') or (input_tokens + output_tokens))
        usage = UsageStats(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            exact=True,
        )
        meta = {
            'conversation_id': data.get('conversation_id') or '',
            'num_turns': int(data.get('num_turns') or 0),
            'duration_seconds': float(data.get('duration_seconds') or 0.0),
            'thinking_tokens': int(raw_usage.get('thinking_tokens') or 0),
            'cache_read_tokens': int(raw_usage.get('cache_read_tokens') or 0),
            'usage_source': 'antigravity-json',
        }
        return answer, usage if raw_usage else None, meta
