"""Local CLI Harness adapters for Codex, DSH, and Antigravity.

Security & portability guarantees:
- Never uses shell=True (prevents command injection).
- Captures workspace file changes (changed_files) safely via before/after snapshots
  so WeaveDesk can record verified deliverables in memory.sqlite turn_files.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from ..protocol import (
    HarnessError,
    RunRequest,
    RunResult,
    UsageStats,
    build_cli_prompt,
    estimate_tokens,
)
from .base import BaseAdapter

IGNORED_DIRS = {'.git', '.local-memory', '.memory', '.worktrees', '__pycache__', '.venv', 'node_modules'}


def _common_extra_dirs() -> list[Path]:
    home = Path.home()
    dirs = [
        home / '.local' / 'bin',
        home / 'bin',
        home / '.antigravity' / 'bin',
        home / '.gemini' / 'antigravity-cli' / 'bin',
        Path('/usr/local/bin'),
        Path('/opt/homebrew/bin'),
    ]
    if os.name == 'nt':
        appdata = os.environ.get('APPDATA', '')
        localappdata = os.environ.get('LOCALAPPDATA', '')
        if appdata:
            dirs.append(Path(appdata) / 'npm')
        if localappdata:
            dirs.extend(
                [
                    Path(localappdata) / 'Programs' / 'antigravity' / 'bin',
                    Path(localappdata) / 'Programs' / 'Antigravity' / 'bin',
                    Path(localappdata) / 'antigravity-cli',
                    Path(localappdata) / 'antigravity-cli' / 'bin',
                    Path(localappdata) / 'Antigravity' / 'bin',
                ]
            )
        # Also inspect current Windows user PATH from registry so newly installed CLIs are found without restart
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Environment') as key:
                user_path, _ = winreg.QueryValueEx(key, 'Path')
                for entry in str(user_path or '').split(';'):
                    entry = os.path.expandvars(entry.strip().strip('"'))
                    if entry:
                        dirs.append(Path(entry))
        except OSError:
            pass
    return dirs


def discover_cli_binary(candidates: tuple[str, ...], configured: str = '') -> str:
    """Resolve an explicit CLI path or discover from PATH and common install locations."""
    cfg_cmd = (configured or '').strip()
    if cfg_cmd:
        p = Path(cfg_cmd).expanduser()
        if p.is_file():
            return str(p.resolve())
        found = shutil.which(cfg_cmd)
        if found:
            return found
        return ''

    for name in candidates:
        found = shutil.which(name)
        if found:
            return found

    exts = ('.exe', '.cmd', '.bat', '') if os.name == 'nt' else ('',)
    for base in _common_extra_dirs():
        if not base.is_dir():
            continue
        for name in candidates:
            for ext in exts:
                cand = base / f'{name}{ext}' if ext and not name.lower().endswith(ext) else base / name
                try:
                    if cand.is_file():
                        return str(cand)
                except OSError:
                    continue
    return ''


def _wrap_command_for_os(exe: str, args: list[str]) -> list[str]:
    """Build argv without shell=True; safely wrap .cmd/.bat on Windows."""
    if os.name == 'nt' and exe.lower().endswith(('.cmd', '.bat')):
        comspec = os.environ.get('COMSPEC') or 'cmd.exe'
        return [comspec, '/d', '/s', '/c', exe, *args]
    return [exe, *args]


def _snapshot_workspace(root_str: str) -> dict[str, tuple[int, int]]:
    """Capture a lightweight relative-path -> (mtime_ns, size) map for deliverable tracking."""
    if not root_str:
        return {}
    root = Path(root_str)
    if not root.is_dir():
        return {}
    snap: dict[str, tuple[int, int]] = {}
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not d.startswith('.')]
        for fn in filenames:
            if fn.startswith('.') or fn.endswith(('.pyc', '.sqlite', '.sqlite-wal', '.sqlite-shm')):
                continue
            fp = Path(dirpath) / fn
            try:
                st = fp.stat()
                rel = fp.relative_to(root).as_posix()
                snap[rel] = (st.st_mtime_ns, st.st_size)
                scanned += 1
                if scanned >= 4000:
                    return snap
            except OSError:
                continue
    return snap


def _diff_snapshots(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[str]:
    changed = [rel for rel, meta in after.items() if before.get(rel) != meta]
    return sorted(changed)[:40]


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

    def health_check(self) -> dict[str, Any]:
        exe = self.resolve_executable()
        if exe:
            return {
                'ok': True,
                'provider': self.provider_id,
                'resolved_path': exe,
                'detail': f'已检测到 {self.agent_label} CLI（{Path(exe).name}）',
            }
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

    def _render_custom_args(self, req: RunRequest, prompt_text: str) -> tuple[list[str], bool]:
        """Render user-provided args template; returns (args, prompt_was_embedded)."""
        embedded = False
        rendered: list[str] = []
        mapping = {
            '{prompt}': prompt_text,
            '{model}': (req.model or '').strip(),
            '{workspace}': (req.workspace_root or '').strip(),
            '{effort}': (req.reasoning_effort or '').strip(),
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
    ) -> tuple[list[str], str | None]:
        """Subclasses override to construct provider-specific non-interactive argv & stdin."""
        return [exe], prompt_text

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
        return (stderr or '').strip()

    def run(self, req: RunRequest) -> RunResult:
        exe = self.resolve_executable()
        if not exe:
            raise HarnessError(
                f'未找到 {self.agent_label} 本地 CLI 可执行文件。'
                '请点击「🔌 API 配置 → 本地 CLI Agent 接入」一键安装或填写路径，或先切换为「Ollama 本地 / OpenAI 兼容 API」。',
                code='cli_not_found',
            )

        prompt_text = build_cli_prompt(req)
        cwd = req.workspace_root if (req.workspace_root and Path(req.workspace_root).is_dir()) else None
        before_snap = _snapshot_workspace(cwd or '')

        timeout = float(req.timeout or self.timeout)
        t0 = time.perf_counter()

        with tempfile.TemporaryDirectory(prefix='wd-cli-') as tmp_dir:
            output_file = Path(tmp_dir) / 'last_message.txt'
            if self.custom_args:
                rendered_args, embedded = self._render_custom_args(req, prompt_text)
                argv = _wrap_command_for_os(exe, rendered_args)
                stdin_data = None if (embedded or not self.pass_prompt_via_stdin) else prompt_text
            else:
                raw_argv, stdin_data = self._build_default_invocation(exe, req, prompt_text, output_file)
                argv = _wrap_command_for_os(raw_argv[0], raw_argv[1:])

            try:
                proc = subprocess.run(
                    argv,
                    input=stdin_data,
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    timeout=timeout,
                    shell=False,
                )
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

            latency_ms = int((time.perf_counter() - t0) * 1000)
            after_snap = _snapshot_workspace(cwd or '')
            changed_files = _diff_snapshots(before_snap, after_snap)

            if proc.returncode != 0:
                err_detail = (proc.stderr or proc.stdout or '').strip()[:360]
                raise HarnessError(
                    f'{self.agent_label} CLI 退出码 {proc.returncode}：{err_detail or "执行失败"}',
                    code='cli_exec_error',
                    status_code=proc.returncode,
                )

            answer = self._extract_answer(proc.stdout or '', proc.stderr or '', output_file)
            if not answer:
                raise HarnessError(f'{self.agent_label} CLI 执行完成但未返回正文内容', code='empty_response')

        in_tok = estimate_tokens(prompt_text)
        out_tok = estimate_tokens(answer)
        return RunResult(
            answer=answer,
            agent=req.agent or self.agent_label,
            model=(req.model or 'cli-default').strip(),
            provider=self.provider_id,
            usage=UsageStats(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                exact=False,
            ),
            latency_ms=latency_ms,
            finish_reason='stop',
            changed_files=changed_files,
            raw_meta={'executable': exe, 'changed_files_count': len(changed_files)},
        )


class CodexCLIAdapter(CLIAdapter):
    provider_id = 'codex_cli'
    agent_label = 'Codex'
    binary_candidates = ('codex', 'codex.exe', 'codex.cmd')

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> tuple[list[str], str | None]:
        args = ['exec', '--skip-git-repo-check', '--color', 'never', '-o', str(output_file)]
        if req.model and req.model.strip():
            args.extend(['-m', req.model.strip()])
        if req.reasoning_effort and req.reasoning_effort.strip().lower() in ('low', 'medium', 'high'):
            args.extend(['-c', f'model_reasoning_effort="{req.reasoning_effort.strip().lower()}"'])
        args.append('-')
        return [exe, *args], prompt_text


class DSHCLIAdapter(CLIAdapter):
    provider_id = 'dsh_cli'
    agent_label = 'DSH'
    binary_candidates = ('dsh', 'dsh.cmd', 'dsh.exe')

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> tuple[list[str], str | None]:
        args: list[str] = []
        if self.profile:
            args.extend(['--profile', self.profile])
        return [exe, *args], prompt_text


class AntigravityCLIAdapter(CLIAdapter):
    provider_id = 'antigravity_cli'
    agent_label = 'Antigravity'
    binary_candidates = ('agy', 'antigravity', 'antigravity.cmd', 'antigravity.exe')

    def _build_default_invocation(
        self,
        exe: str,
        req: RunRequest,
        prompt_text: str,
        output_file: Path,
    ) -> tuple[list[str], str | None]:
        args = ['-p', prompt_text]
        return [exe, *args], None
