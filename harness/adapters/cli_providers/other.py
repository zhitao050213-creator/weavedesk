from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from ...protocol import HarnessError, RunRequest, UsageStats
from ..cli_runtime import _one_line, _run_probe, CLIInvocation, _json_event
from ..cli_base import CLIAdapter


def _parse_json_object(stdout: str) -> dict[str, Any] | None:
    """Parse a JSON object from full stdout or its last JSON line without unwrapping fields."""
    text = (stdout or '').strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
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
            return data
    return None


def _probe_version_health(exe: str, label: str, version_args: tuple[str, ...] = ('--version',)) -> dict[str, Any]:
    try:
        proc = _run_probe([exe, *version_args], timeout=12)
    except subprocess.TimeoutExpired:
        return {'ok': False, 'detail': f'{label} 版本探测超时'}
    except OSError as exc:
        return {'ok': False, 'detail': f'无法启动 {label}：{exc}'}
    ver = _one_line((proc.stdout or proc.stderr or '').strip(), 80)
    if proc.returncode == 0:
        return {'ok': True, 'detail': f'{label} 已安装（{ver or Path(exe).name}），可直接执行'}
    return {'ok': False, 'detail': f'{label} 探测失败：{ver or f"exit {proc.returncode}"}'}


class ClaudeCodeCLIAdapter(CLIAdapter):
    """Anthropic Claude Code CLI adapter (`claude -p --output-format json`)."""

    provider_id = 'claude_cli'
    agent_label = 'Claude Code'
    binary_candidates = ('claude', 'claude.exe', 'claude.cmd')

    def _health_probe(self, exe: str) -> dict[str, Any]:
        return _probe_version_health(exe, 'Claude Code')

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> CLIInvocation:
        args = ['-p', '--output-format', 'json']
        model = (req.model or '').strip()
        if model and model.lower() not in ('default', 'claude-default'):
            args.extend(['--model', model])
        if req.native_session_id:
            args.extend(['--resume', req.native_session_id])
        return CLIInvocation(
            argv=[exe, *args],
            stdin=prompt_text,
            model=model,
            meta={'json_output': True},
        )

    def _parse_output(self, stdout, stderr, output_file, plan):
        if plan.meta.get('custom_args'):
            return super()._parse_output(stdout, stderr, output_file, plan)
        data = _parse_json_object(stdout)
        if isinstance(data, dict):
            if data.get('is_error'):
                raise HarnessError(_one_line(str(data.get('result') or 'Claude Code 执行失败')), code='cli_exec_error')
            ans = str(data.get('result') or data.get('response') or data.get('text') or '').strip()
            raw_u = data.get('usage') if isinstance(data.get('usage'), dict) else {}
            in_tok = int(raw_u.get('input_tokens') or 0)
            out_tok = int(raw_u.get('output_tokens') or 0)
            cache_read = int(raw_u.get('cache_read_input_tokens') or 0)
            tot = in_tok + out_tok
            usage = UsageStats(in_tok, out_tok, tot, exact=True) if tot > 0 else None
            meta = {
                'session_id': str(data.get('session_id') or ''),
                'cache_read_tokens': cache_read,
                'usage_source': 'claude-json' if usage else 'estimate',
            }
            if ans:
                return ans, usage, meta
        return super()._parse_output(stdout, stderr, output_file, plan)


class GeminiCLIAdapter(CLIAdapter):
    """Google open-source Gemini CLI adapter (`gemini --output-format json`)."""

    provider_id = 'gemini_cli'
    agent_label = 'Gemini CLI'
    binary_candidates = ('gemini', 'gemini.exe', 'gemini.cmd')

    def _health_probe(self, exe: str) -> dict[str, Any]:
        return _probe_version_health(exe, 'Gemini CLI')

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> CLIInvocation:
        args = ['--output-format', 'json']
        model = (req.model or '').strip()
        if model and model.lower() not in ('default', 'gemini-default'):
            args.extend(['-m', model])
        if req.native_session_id:
            args.extend(['--resume', req.native_session_id])
        return CLIInvocation(
            argv=[exe, *args],
            stdin=prompt_text,
            model=model,
            meta={'json_output': True},
        )

    def _parse_output(self, stdout, stderr, output_file, plan):
        if plan.meta.get('custom_args'):
            return super()._parse_output(stdout, stderr, output_file, plan)
        data = _parse_json_object(stdout)
        if isinstance(data, dict):
            ans = str(data.get('response') or data.get('result') or data.get('text') or '').strip()
            raw_u = data.get('usage') if isinstance(data.get('usage'), dict) else {}
            in_tok = int(raw_u.get('inputTokens') or raw_u.get('input_tokens') or 0)
            out_tok = int(raw_u.get('outputTokens') or raw_u.get('output_tokens') or 0)
            tot = int(raw_u.get('totalTokens') or raw_u.get('total_tokens') or (in_tok + out_tok))
            usage = UsageStats(in_tok, out_tok, tot, exact=True) if tot > 0 else None
            meta = {
                'session_id': str(data.get('session_id') or data.get('sessionId') or ''),
                'usage_source': 'gemini-cli-json' if usage else 'estimate',
            }
            if ans:
                return ans, usage, meta
        return super()._parse_output(stdout, stderr, output_file, plan)


class OpenCodeCLIAdapter(CLIAdapter):
    """Open-source OpenCode terminal agent adapter (`opencode run --format json`)."""

    provider_id = 'opencode_cli'
    agent_label = 'OpenCode'
    binary_candidates = ('opencode', 'opencode.exe', 'opencode.cmd')

    def _health_probe(self, exe: str) -> dict[str, Any]:
        return _probe_version_health(exe, 'OpenCode')

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> CLIInvocation:
        args = ['run', '--format', 'json']
        model = (req.model or '').strip()
        if model and model.lower() not in ('default', 'opencode-default'):
            args.extend(['--model', model])
        if req.native_session_id:
            args.extend(['--session', req.native_session_id])
        return CLIInvocation(
            argv=[exe, *args],
            stdin=prompt_text,
            model=model,
            meta={'json_output': True},
        )

    def _parse_output(self, stdout, stderr, output_file, plan):
        if plan.meta.get('custom_args'):
            return super()._parse_output(stdout, stderr, output_file, plan)
        parts: list[str] = []
        sid = ''
        for line in (stdout or '').splitlines():
            ev = _json_event(line)
            if not ev:
                continue
            if ev.get('sessionID') or ev.get('session_id'):
                sid = str(ev.get('sessionID') or ev.get('session_id') or '')
            if ev.get('type') == 'text':
                part = ev.get('part') if isinstance(ev.get('part'), dict) else ev
                txt = str(part.get('text') or '').strip()
                if txt:
                    parts.append(txt)
            elif isinstance(ev.get('response'), str) and ev['response'].strip():
                parts.append(ev['response'].strip())
        if parts:
            return '\n'.join(parts).strip(), None, {'session_id': sid, 'usage_source': 'estimate'}
        return super()._parse_output(stdout, stderr, output_file, plan)


class AiderCLIAdapter(CLIAdapter):
    """Aider open-source coding CLI adapter (`aider --yes-always --no-auto-commits`)."""

    provider_id = 'aider_cli'
    agent_label = 'Aider'
    binary_candidates = ('aider', 'aider.exe')

    def _health_probe(self, exe: str) -> dict[str, Any]:
        return _probe_version_health(exe, 'Aider')

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> CLIInvocation:
        args = ['--yes-always', '--no-auto-commits', '--no-stream']
        model = (req.model or '').strip()
        if model and model.lower() not in ('default', 'aider-default'):
            args.extend(['--model', model])
        msg_file = output_file.parent / 'aider_prompt.txt'
        msg_file.write_text(prompt_text, encoding='utf-8')
        args.extend(['--message-file', str(msg_file)])
        return CLIInvocation(
            argv=[exe, *args],
            stdin=None,
            model=model,
        )


class CustomCLIAdapter(CLIAdapter):
    """Universal user-configured CLI Harness adapter (Qwen Code, Goose, Cline CLI, or any local agent)."""

    provider_id = 'custom_cli'
    agent_label = '自定义 CLI'
    binary_candidates = ()

    def _health_probe(self, exe: str) -> dict[str, Any]:
        return {'ok': True, 'detail': f'自定义 CLI 已配置（{Path(exe).name}）'}

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> CLIInvocation:
        return CLIInvocation(argv=[exe], stdin=prompt_text, model=(req.model or '').strip())
