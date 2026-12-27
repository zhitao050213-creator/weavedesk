from __future__ import annotations

import secrets
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from ..config import normalize_dsh_profile
from ..protocol import HarnessError, RunRequest, RunResult, UsageStats, build_cli_prompt, estimate_tokens
from .base import BaseAdapter
from .cli_runtime import (
    _HEALTH_TTL_SECONDS,
    discover_cli_binary,
    _one_line,
    _run_probe,
    _cached_probe,
    CLIInvocation,
    _require_workspace,
    _snapshot_workspace,
    _diff_snapshots,
    _json_event,
    _cleanup_temp_dir,
    _safe_temp_dir,
    _read_cli,
)


class CLIAdapter(BaseAdapter):
    """Generic safe subprocess adapter for local coding/agent CLIs."""

    provider_id: str = 'cli'
    agent_label: str = 'CLI'
    binary_candidates: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        command: str = '',
        args: list[str] | None = None,
        timeout: float = 180.0,
        pass_prompt_via_stdin: bool = True,
        profile: str = '',
    ):
        self.configured_command = (command or '').strip()
        self.custom_args = [str(a) for a in (args or []) if str(a)]
        self.timeout = float(timeout or 180.0)
        self.pass_prompt_via_stdin = bool(pass_prompt_via_stdin)
        self.profile = (profile or '').strip()

    def resolve_executable(self) -> str:
        return discover_cli_binary(self.binary_candidates, self.configured_command)

    # ------------------------------------------------------------------
    # Health / readiness
    # ------------------------------------------------------------------
    def _health_probe(self, exe: str) -> dict[str, Any]:
        try:
            proc = _run_probe([exe, '--version'], timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {'ok': False, 'detail': f'{self.agent_label} CLI 无法启动：{exc}'}
        if proc.returncode == 0:
            return {'ok': True, 'detail': f'已检测到 {self.agent_label} CLI（{Path(exe).name}）'}
        return {'ok': False, 'detail': f'{self.agent_label} CLI 版本探测失败（退出码 {proc.returncode}）'}

    def health_check(self) -> dict[str, Any]:
        exe = self.resolve_executable()
        if not exe:
            hint = (
                f'指定的 {self.agent_label} 路径不存在：{self.configured_command}'
                if self.configured_command
                else f'未在 PATH 中找到 {self.agent_label} CLI（可在设置中手动指定命令路径）'
            )
            return {
                'ok': False,
                'provider': self.provider_id,
                'resolved_path': '',
                'detail': hint,
            }

        if self.custom_args:
            # User-supplied argument templates are opaque; we cannot run a
            # provider-specific readiness probe against them. Still require the
            # executable to exist (as before).
            return {
                'ok': True,
                'provider': self.provider_id,
                'resolved_path': exe,
                'detail': f'已检测到 {self.agent_label} CLI（{Path(exe).name}，自定义参数）',
            }

        key = ('health', self.provider_id, exe, normalize_dsh_profile(self.profile) if self.provider_id == 'dsh_cli' else self.profile)
        try:
            result = _cached_probe(key, lambda: self._run_health_probe(exe), ttl=_HEALTH_TTL_SECONDS)
        except Exception as exc:  # never let a health probe crash the UI
            result = {'ok': False, 'detail': f'{self.agent_label} 就绪探测异常：{type(exc).__name__}: {exc}'}
        out = dict(result)
        out.update({'provider': self.provider_id, 'resolved_path': exe})
        return out

    def _run_health_probe(self, exe: str) -> dict[str, Any]:
        base = self._health_probe(exe)
        if not base.get('ok'):
            return base
        return {'ok': True, 'detail': f'{self.agent_label} CLI 已就绪（{Path(exe).name}），可直接执行'}

    # ------------------------------------------------------------------
    # Invocation construction
    # ------------------------------------------------------------------
    def _render_custom_args(self, req: RunRequest, prompt_text: str) -> tuple[list[str], bool]:
        """Render user-provided args template; returns (args, prompt_was_embedded)."""
        embedded = False
        rendered: list[str] = []
        mapping = {
            '{prompt}': prompt_text,
            '{model}': (req.model or '').strip(),
            '{workspace}': (req.workspace_root or '').strip(),
            '{effort}': (req.reasoning_effort or '').strip().lower(),
            '{profile}': self.profile,
        }
        for token in self.custom_args:
            val = token
            for k, v in mapping.items():
                if k in val:
                    if k == '{prompt}':
                        embedded = True
                    val = val.replace(k, v)
            rendered.append(val)
        return rendered, embedded

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> CLIInvocation:
        """Subclasses override to construct provider-specific non-interactive argv & stdin."""
        return CLIInvocation(argv=[exe], stdin=prompt_text)

    def _extract_answer(self, stdout: str, stderr: str, output_file: Path) -> str:
        if output_file.is_file():
            try:
                from_file = output_file.read_text(encoding='utf-8', errors='replace').strip()
                if from_file:
                    return from_file
            except OSError:
                pass
        out = (stdout or '').strip()
        if out:
            return out
        return ''

    def _parse_output(
        self,
        stdout: str,
        stderr: str,
        output_file: Path,
        plan: CLIInvocation,
    ) -> tuple[str, UsageStats | None, dict[str, Any]]:
        """Return (answer, measured_usage_or_None, extra_meta)."""
        return self._extract_answer(stdout, stderr, output_file), None, {}

    def _failure_detail(self, stdout: str, stderr: str) -> str:
        return _one_line(stderr or stdout, 360)

    def run(self, req: RunRequest) -> RunResult:
        for event in self.run_stream(req):
            if event['type'] == 'done':
                return event['result']
        raise HarnessError('CLI 未完成', code='cli_exec_error')

    def run_stream(self, req: RunRequest, cancel_event: threading.Event | None = None) -> Iterator[dict[str, Any]]:
        cancel = cancel_event or threading.Event()
        if cancel.is_set():
            yield {'type': 'cancelled', 'partial': ''}
            return
        cwd = str(_require_workspace(req.workspace_root))
        req = replace(req, workspace_root=cwd)
        exe = self.resolve_executable()
        if not exe:
            raise HarnessError(
                f'未找到 {self.agent_label} 本地 CLI 可执行文件。'
                '请点击「🔌 API 配置 → 本地 CLI Agent 接入」一键安装或填写路径，或先切换为「Ollama 本地 / OpenAI 兼容 API」。',
                code='cli_not_found',
            )

        if self.custom_args:
            req = replace(req, native_session_id='')
        prompt_text = build_cli_prompt(req)
        before_snap = _snapshot_workspace(cwd)

        timeout = float(req.timeout or self.timeout)
        t0 = time.perf_counter()

        with _safe_temp_dir(prefix='wd-cli-') as tmp_dir:
            output_file = Path(tmp_dir) / 'last_message.txt'
            if self.custom_args:
                rendered_args, embedded = self._render_custom_args(req, prompt_text)
                stdin_data = None if (embedded or not self.pass_prompt_via_stdin) else prompt_text
                plan = CLIInvocation(
                    argv=[exe, *rendered_args],
                    stdin=stdin_data,
                    model=(req.model or '').strip() if any('{model}' in t for t in self.custom_args) else '',
                    effort=(req.reasoning_effort or '').strip().lower() if any('{effort}' in t for t in self.custom_args) else '',
                    meta={'custom_args': True},
                )
            else:
                plan = self._build_default_invocation(exe, req, prompt_text, output_file)
            if cancel.is_set():
                yield {'type': 'cancelled', 'partial': ''}
                return
            mode = self._stream_mode(plan)
            plan.meta['stream_mode'] = mode
            if mode == 'final':
                yield {'type': 'status', 'message': '当前 CLI 仅返回最终结果，正在等待…'}
            else:
                yield {'type': 'status', 'message': f'正在执行 {self.agent_label}，等待输出…'}
            if cancel.is_set():
                yield {'type': 'cancelled', 'partial': ''}
                return

            partial = []
            # Probes and the status yield can outlive the selected directory.
            _require_workspace(cwd)
            try:
                completed = yield from _read_cli(plan, cwd, timeout, cancel, partial, self._stream_event)
            except subprocess.TimeoutExpired as exc:
                raise HarnessError(
                    f'{self.agent_label} CLI 执行超时（>{int(timeout)}s），已自动终止子进程',
                    code='timeout',
                ) from exc
            except OSError as exc:
                raise HarnessError(
                    f'启动 {self.agent_label} CLI 失败：{exc}',
                    code='cli_exec_error',
                ) from exc

            if cancel.is_set() or completed is None:
                yield {'type': 'cancelled', 'partial': ''.join(partial)}
                return
            returncode, stdout, stderr = completed
            latency_ms = int((time.perf_counter() - t0) * 1000)
            after_snap = _snapshot_workspace(cwd)
            changed_files = _diff_snapshots(before_snap, after_snap)

            if returncode != 0:
                err_detail = self._failure_detail(stdout, stderr)
                raise HarnessError(
                    f'{self.agent_label} CLI 退出码 {returncode}：{err_detail or "执行失败"}',
                    code='cli_exec_error',
                    status_code=returncode,
                )

            answer, measured_usage, extra_meta = self._parse_output(
                stdout, stderr, output_file, plan
            )
            if not answer:
                raise HarnessError(f'{self.agent_label} CLI 执行完成但未返回正文内容', code='empty_response')

        actual_model = (plan.model or '').strip() or 'cli-default'
        if measured_usage is not None:
            usage = measured_usage
        else:
            in_tok = estimate_tokens(prompt_text)
            out_tok = estimate_tokens(answer)
            usage = UsageStats(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                exact=False,
            )
        raw_meta: dict[str, Any] = {
            'executable': exe,
            'changed_files_count': len(changed_files),
            'requested_model': (req.model or '').strip(),
            'requested_effort': (req.reasoning_effort or '').strip().lower(),
            'applied_model': actual_model,
            'applied_effort': plan.effort,
        }
        raw_meta.update(plan.meta)
        raw_meta.update(extra_meta)
        raw_meta['resumed'] = bool(req.native_session_id)
        if not self.custom_args:
            raw_meta['native_session_id'] = (
                extra_meta.get('thread_id') or extra_meta.get('conversation_id')
                or extra_meta.get('session_id') or req.native_session_id
            )
        if measured_usage is None:
            raw_meta['usage_source'] = 'estimate'
        result = RunResult(
            answer=answer,
            agent=req.agent or self.agent_label,
            model=actual_model,
            provider=self.provider_id,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason='stop',
            changed_files=changed_files,
            raw_meta=raw_meta,
        )

        if not partial and not cancel.is_set():
            if mode != 'final':
                yield {'type': 'status', 'message': 'CLI 未提供增量正文，已收到最终结果'}
            if not cancel.is_set():
                partial.append(answer)
                yield {'type': 'delta', 'text': answer}
        if cancel.is_set():
            yield {'type': 'cancelled', 'partial': ''.join(partial)}
        else:
            yield {'type': 'done', 'result': result}

    def _stream_mode(self, plan: CLIInvocation) -> str:
        return 'plain'

    def _stream_event(self, mode: str, chunk: str) -> dict[str, str] | None:
        if mode == 'plain':
            return {'type': 'delta', 'text': chunk}
        if mode == 'final':
            return None
        event = _json_event(chunk)
        kind = event.get('type')
        if mode == 'codex':
            item = event.get('item') or {}
            if kind == 'item.completed' and item.get('type') == 'agent_message' and item.get('text'):
                return {'type': 'delta', 'text': item.get('text', '')}
            if kind == 'item.started':
                return {'type': 'status', 'message': 'Codex 正在执行步骤…'}
        elif mode == 'dsh':
            if kind in ('text', 'delta', 'thinking') and event.get('text'):
                return {'type': 'reasoning' if kind == 'thinking' else 'delta', 'text': event['text']}
            if kind == 'status' and event.get('phase') == 'step_start':
                return {'type': 'status', 'message': 'DSH 正在执行步骤…'}
        elif mode == 'agy':
            step = event.get('step_update') or {}
            if step.get('step_type') == 'agent_response' and step.get('text_delta'):
                return {'type': 'delta', 'text': step['text_delta']}
        return None

    # ------------------------------------------------------------------
    # Real end-to-end self check
    # ------------------------------------------------------------------
    def self_check(
        self,
        *,
        model: str = '',
        reasoning_effort: str = '',
        workspace_root: str = '',
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Run one real turn that proves the CLI can read a workspace file.

        A random nonce file is created in the workspace (a dedicated temporary
        directory unless ``workspace_root`` is explicitly supplied), the CLI is
        asked to read it, and the returned answer must contain the nonce. This
        exercises the real argv/stdin path, model/effort selection, permissions
        and answer parsing, not just executable discovery.
        """
        t0 = time.perf_counter()
        token = f'WD_SELFCHECK_{secrets.token_hex(8).upper()}'
        tmp_dir_path: str | None = None
        try:
            if workspace_root:
                root = _require_workspace(workspace_root)
            else:
                tmp_dir_path = tempfile.mkdtemp(prefix='wd-cli-selfcheck-')
                root = Path(tmp_dir_path)
            probe_name = f'weavedesk-selfcheck-{secrets.token_hex(4)}.txt'
            probe_file = root / probe_name
            probe_file.write_text(token, encoding='utf-8')
            try:
                req = RunRequest(
                    prompt=(
                        f'This is a read-only self check. Read the file {probe_name} in the current '
                        'workspace using your file-reading tool, then reply with only its exact content.'
                    ),
                    agent=self.agent_label,
                    model=(model or '').strip(),
                    reasoning_effort=(reasoning_effort or '').strip().lower(),
                    workspace_root=str(root),
                    timeout=float(timeout) if timeout else None,
                )
                result = self.run(req)
            finally:
                try:
                    probe_file.unlink()
                except OSError:
                    pass
            ok = token in (result.answer or '')
            return {
                'ok': ok,
                'provider': self.provider_id,
                'agent': self.agent_label,
                'model': result.model,
                'requested_model': (model or '').strip(),
                'applied_effort': result.raw_meta.get('applied_effort', ''),
                'latency_ms': result.latency_ms,
                'answer_excerpt': (result.answer or '')[:120],
                'detail': (
                    f'{self.agent_label} 真实执行自检通过：读取工作区探针文件并返回正确内容（model={result.model}）'
                    if ok
                    else f'{self.agent_label} 真实执行自检失败：CLI 有返回正文，但未返回探针文件内容'
                ),
            }
        except HarnessError as exc:
            return {
                'ok': False,
                'provider': self.provider_id,
                'agent': self.agent_label,
                'code': exc.code,
                'latency_ms': int((time.perf_counter() - t0) * 1000),
                'detail': f'{self.agent_label} 真实执行自检失败：{exc}',
            }
        except Exception as exc:  # keep the API shape stable for unexpected failures
            return {
                'ok': False,
                'provider': self.provider_id,
                'agent': self.agent_label,
                'code': 'self_check_error',
                'latency_ms': int((time.perf_counter() - t0) * 1000),
                'detail': f'{self.agent_label} 真实执行自检异常：{type(exc).__name__}: {exc}',
            }
        finally:
            if tmp_dir_path is not None:
                _cleanup_temp_dir(tmp_dir_path)
