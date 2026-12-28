"""Bidirectional Agent Client Protocol (ACP) stdio bridge for Antigravity (`agy acp`).

Provides real-time streaming output, native session reuse, exact measured token usage,
and interactive permission approval cards surfaced directly in WeaveDesk's chat stream.
Uses only Python standard library.
"""
from __future__ import annotations

import json
import os
import queue
import re
import shlex
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..config import DEFAULT_APPROVAL_POLICY, normalize_approval_policy
from ..protocol import HarnessError, RunRequest, RunResult, UsageStats, build_cli_prompt, estimate_tokens
from .cli import (
    _cached_probe,
    _cli_utf8_env,
    _one_line,
    _require_workspace,
    _run_probe,
    _win_creationflags,
    _wrap_command_for_os,
    discover_antigravity_models,
    resolve_antigravity_selection,
)


def supports_acp(exe: str) -> bool:
    """Return True if the resolved CLI binary supports the `acp` subcommand."""
    path_str = str(exe or '').strip()
    if not path_str:
        return False

    def _probe() -> bool:
        try:
            proc = _run_probe([path_str, 'acp', '--help'], timeout=8.0)
        except Exception:
            return False
        text = f'{proc.stdout or ""}\n{proc.stderr or ""}'
        return proc.returncode == 0 and ('Agent Client Protocol' in text or '--stdio' in text)

    return bool(_cached_probe(('acp.support', path_str), _probe))

_OPTION_LABELS_ZH = {
    'allow': '允许',
    'allow_once': '允许本次',
    'allow_always': '始终允许',
    'deny': '拒绝',
    'reject_once': '拒绝',
    'reject_always': '始终拒绝',
}

_WRITE_KINDS = frozenset({'edit', 'write', 'delete', 'move', 'patch'})
_WRITE_TOOLS = frozenset({
    'edit_file',
    'write_file',
    'write_to_file',
    'create_file',
    'delete_file',
    'remove_file',
    'move_file',
    'rename_file',
    'replace_file_content',
    'multi_replace_file_content',
    'apply_patch',
    'patch_file',
    'save_file',
    'mkdir',
    'make_directory',
})
_READ_ONLY_KINDS = frozenset({'read', 'search', 'think', 'fetch'})
_READ_ONLY_TOOLS = frozenset({
    'read_file',
    'view_file',
    'view_file_outline',
    'view_code_item',
    'list_dir',
    'list_directory',
    'find_by_name',
    'grep_search',
    'ripgrep',
    'search_files',
    'search_code',
    'glob',
    'search_web',
    'web_search',
    'read_url_content',
    'fetch_url',
    'list_resources',
    'read_resource',
    'get_file',
    'read_terminal',
    'command_status',
    'list_plugin_accounts',
    'search_marketplace',
    'update_focus',
    'update_steps',
})
_SHELL_TOOLS = frozenset({
    'run_command',
    'execute_command',
    'run_shell',
    'shell',
    'bash',
    'sh',
    'zsh',
    'powershell',
    'pwsh',
    'cmd',
    'terminal',
    'exec',
})
_READ_ONLY_SHELL_CMDS = frozenset({
    'ls', 'dir', 'get-childitem', 'gci', 'tree', 'pwd', 'get-location',
    'cat', 'type', 'get-content', 'gc', 'head', 'tail', 'wc', 'stat', 'file',
    'get-item', 'get-itemproperty', 'test-path', 'resolve-path',
    'rg', 'grep', 'egrep', 'fgrep', 'findstr', 'select-string', 'sls',
    'select-object', 'select', 'where-object', 'where', 'sort-object', 'sort',
    'measure-object', 'measure', 'format-table', 'ft', 'format-list', 'fl',
    'out-string', 'uniq', 'cut', 'tr', 'echo', 'write-output', 'printf',
    'which', 'where.exe', 'get-command', 'gcm', 'whoami', 'hostname',
    'date', 'get-date', 'env', 'printenv', 'find', 'fd', 'diff', 'fc',
})
_READ_ONLY_GIT_SUBCMDS = frozenset({
    'status', 'diff', 'log', 'show', 'rev-parse', 'ls-files', 'ls-tree',
    'describe', 'shortlog', 'blame', 'cat-file', '--version', '-v',
})
_DANGEROUS_SHELL_RE = re.compile(
    r'(?i)(?:\$\(|`|\n|\r|<<|\b(?:'
    r'out-file|set-content|add-content|clear-content|new-item|remove-item|move-item|copy-item|rename-item|'
    r'set-itemproperty|remove-itemproperty|invoke-expression|iex|start-process|stop-process|'
    r'taskkill|kill|tee|rm|rmdir|rd|del|erase|mv|move|cp|copy|mkdir|md|touch|'
    r'chmod|chown|chgrp|icacls|attrib|dd|mkfs|truncate|shred|ln|reg|sc|netsh|'
    r'pip|pip3|npm|pnpm|yarn|npx|pnpx|winget|choco|scoop|apt|apt-get|brew'
    r')\b)'
)
_ABS_PATH_TOKEN_RE = re.compile(
    r'^(?:[A-Za-z]:[\\/]|\\\\|~(?:$|[\\/])|'
    r'/(?:etc|usr|var|home|root|opt|tmp|Users|Windows|'
    r'private|System|Library|Applications|Volumes|bin|sbin|dev|proc|sys|mnt|media|srv|run)\b)'
)
_PATH_ARG_KEYS = (
    'Path', 'path', 'TargetFile', 'file_path', 'filePath', 'AbsolutePath',
    'DirectoryPath', 'SearchPath', 'target_file', 'dir', 'directory', 'cwd', 'Cwd',
)


def _path_is_within_workspace(raw_path: str, cwd: str) -> bool:
    """Return True if raw_path resolves inside cwd (or if cwd is unspecified)."""
    p = str(raw_path or '').strip()
    if not p or not cwd:
        return True
    if p.lower().startswith('file:///'):
        p = p[8:] if (len(p) >= 10 and p[9] == ':') else p[7:]
    elif p.lower().startswith('file://'):
        p = p[7:]
    try:
        root = Path(cwd).expanduser().resolve()
        candidate = Path(p).expanduser()
        resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
        return resolved == root or root in resolved.parents
    except Exception:
        return False


def _extract_tool_paths(tool_call: dict[str, Any]) -> list[str]:
    paths_out: list[str] = []
    args = tool_call.get('args') or tool_call.get('rawInput') or {}
    if isinstance(args, dict):
        for key in _PATH_ARG_KEYS:
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                paths_out.append(val.strip())
    locs = tool_call.get('locations')
    if isinstance(locs, list):
        for item in locs:
            if isinstance(item, dict):
                val = item.get('path') or item.get('uri')
                if isinstance(val, str) and val.strip():
                    paths_out.append(val.strip())
            elif isinstance(item, str) and item.strip():
                paths_out.append(item.strip())
    return paths_out


def _split_shell_segments(cmd: str) -> list[str] | None:
    """Split a single-line shell command on unquoted |, &&, ||, ; and reject unquoted redirection."""
    segments: list[str] = []
    buf: list[str] = []
    quote = ''
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if quote:
            if ch == '\\' and quote == '"' and i + 1 < n:
                buf.append(ch)
                buf.append(cmd[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ''
            buf.append(ch)
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == '>':
            return None
        if ch == ';':
            segments.append(''.join(buf).strip())
            buf = []
            i += 1
            continue
        if ch in ('&', '|'):
            if i + 1 < n and cmd[i + 1] == ch:
                segments.append(''.join(buf).strip())
                buf = []
                i += 2
                continue
            if ch == '|':
                segments.append(''.join(buf).strip())
                buf = []
                i += 1
                continue
            # Single '&' (background / PowerShell call operator) is not auto-approved.
            return None
        buf.append(ch)
        i += 1
    if quote:
        return None
    tail = ''.join(buf).strip()
    if tail:
        segments.append(tail)
    return [s for s in segments if s]


def _tokenize_segment(seg: str) -> list[str] | None:
    try:
        return shlex.split(seg, posix=(os.name != 'nt'))
    except ValueError:
        return None


def _is_readonly_shell_segment(seg: str, cwd: str) -> bool:
    tokens = _tokenize_segment(seg)
    if not tokens:
        return False
    # Strip surrounding quotes on Windows non-posix shlex output.
    clean = [t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'") else t for t in tokens]
    if not clean:
        return False

    # Check any absolute path arguments stay inside the workspace root.
    if cwd:
        for tok in clean[1:]:
            if _ABS_PATH_TOKEN_RE.match(tok) and not _path_is_within_workspace(tok, cwd):
                return False

    head = clean[0].lower()
    if head in _READ_ONLY_SHELL_CMDS:
        if head == 'find' and any(t.lower() in ('-delete', '-exec', '-execdir', '-ok', '-fprint', '-fprintf') for t in clean[1:]):
            return False
        return True

    if head == 'git':
        # Skip leading read-only flags like `-C <path>` or `--no-pager`.
        idx = 1
        while idx < len(clean):
            tok = clean[idx]
            if tok in ('-C', '--git-dir', '--work-tree'):
                if idx + 1 >= len(clean):
                    return False
                if cwd and not _path_is_within_workspace(clean[idx + 1], cwd):
                    return False
                idx += 2
                continue
            if tok in ('--no-pager', '-p', '--paginate'):
                idx += 1
                continue
            break
        if idx >= len(clean):
            return False
        sub = clean[idx].lower()
        rest = clean[idx + 1 :]
        if sub in _READ_ONLY_GIT_SUBCMDS:
            return True
        if sub == 'branch':
            return all(t in ('-a', '-r', '-v', '-vv', '--list', '--show-current', '--all', '--remotes') for t in rest)
        if sub == 'remote':
            return not rest or rest == ['-v'] or (len(rest) >= 1 and rest[0] == 'show')
        if sub == 'config':
            return any(t in ('--get', '--get-all', '--list', '-l') for t in rest) and not any(
                t in ('--unset', '--unset-all', '--add', '--replace-all', '--remove-section', '--rename-section')
                for t in rest
            )
        return False

    if head == 'node':
        return len(clean) >= 2 and clean[1] in ('--check', '-c', '-v', '--version')

    if head in ('python', 'python3', 'py'):
        if len(clean) == 2 and clean[1] in ('-V', '--version'):
            return True
        # Allow read-only WeaveDesk local memory store lookups (`search`, `timeline`, `get`).
        args_after = [t for t in clean[1:] if t != '-B']
        if args_after and args_after[0].replace('\\', '/').endswith('memory/src/store.py'):
            subcmds = {'search', 'timeline', 'get', 'status'}
            return any(t in subcmds for t in args_after[1:])
        return False

    return False


def _is_readonly_shell_command(cmd: str, cwd: str = '') -> tuple[bool, str]:
    text = str(cmd or '').strip()
    if not text:
        return False, '无法识别命令内容，需手动确认'
    if _DANGEROUS_SHELL_RE.search(text):
        return False, '命令可能修改本地文件或环境'
    segments = _split_shell_segments(text)
    if not segments:
        return False, '命令包含重定向或复合语法，需手动确认'
    for seg in segments:
        if not _is_readonly_shell_segment(seg, cwd):
            return False, '命令可能修改本地文件或环境'
    return True, '只读查看命令，已自动放行'


def evaluate_permission_policy(
    tool_call: dict[str, Any],
    *,
    cwd: str = '',
    policy: str = DEFAULT_APPROVAL_POLICY,
) -> tuple[bool, str]:
    """Decide whether an ACP permission request can be auto-approved.

    Under the default `auto_read` policy (matching Antigravity's own safety model):
    - Workspace read-only / search / fetch / think tools and strictly read-only shell commands auto-approve.
    - Any file write/edit/delete/move, outside-workspace access, sandbox bypass, or non-readonly command
      requires interactive human approval.
    """
    mode = normalize_approval_policy(policy)
    if mode == 'manual':
        return False, '当前策略为全部手动审核'
    if mode == 'auto_all':
        return True, '已开启全自动放行'

    name = str(tool_call.get('name') or '').strip().lower()
    kind = str(tool_call.get('kind') or '').strip().lower()
    args = tool_call.get('args') or tool_call.get('rawInput') or {}

    if kind in _WRITE_KINDS or name in _WRITE_TOOLS:
        return False, '将修改或写入本地文件'

    if kind in _READ_ONLY_KINDS or name in _READ_ONLY_TOOLS:
        for p in _extract_tool_paths(tool_call):
            if not _path_is_within_workspace(p, cwd):
                return False, '将访问工作区外路径'
        return True, '工作区只读/检索操作，已自动放行'

    if kind == 'execute' or name in _SHELL_TOOLS:
        if isinstance(args, dict) and any(
            bool(args.get(flag)) for flag in ('BypassSandbox', 'bypass_sandbox', 'dangerouslyDisableSandbox')
        ):
            return False, '请求绕过沙箱执行命令'
        cmd = ''
        if isinstance(args, dict):
            for key in ('CommandLine', 'command', 'cmd', 'script'):
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    cmd = val.strip()
                    break
        if not cmd:
            cmd = str(tool_call.get('title') or '').strip()
        return _is_readonly_shell_command(cmd, cwd=cwd)

    return False, '未知工具操作，需要手动确认'


def _pick_allow_option(options: list[dict[str, str]]) -> dict[str, str] | None:
    """Pick the narrowest allow option (prefer `allow_once` over `allow_always`)."""
    for opt in options:
        if str(opt.get('kind') or '').lower() == 'allow_once':
            return opt
    for opt in options:
        if str(opt.get('option_id') or '').lower() in ('allow_once', 'allow'):
            return opt
    for opt in options:
        if str(opt.get('kind') or '').lower().startswith('allow'):
            return opt
    return None


class ACPPermissionBroker:
    """Coordinates pending ACP permission prompts between SSE streams and HTTP decision callbacks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}

    def create(self, options: list[dict[str, str]], meta: dict[str, Any] | None = None) -> str:
        req_id = f'perm-{uuid.uuid4().hex[:12]}'
        valid_ids = [str(o.get('option_id') or '') for o in options if o.get('option_id')]
        with self._lock:
            self._pending[req_id] = {
                'event': threading.Event(),
                'decision': '',
                'valid_ids': valid_ids,
                'options': list(options),
                'meta': dict(meta or {}),
                'created_at': time.monotonic(),
            }
        return req_id

    def resolve(self, request_id: str, option_id: str) -> dict[str, Any]:
        rid = str(request_id or '').strip()
        oid = str(option_id or '').strip()
        with self._lock:
            entry = self._pending.get(rid)
            if not entry:
                raise KeyError(f'授权请求不存在或已结束：{rid}')
            valid = entry['valid_ids']
            if valid and oid not in valid:
                raise ValueError(f'无效的授权选项：{oid}')
            entry['decision'] = oid
            entry['event'].set()
            matched = next((o for o in entry['options'] if o.get('option_id') == oid), {})
            return {
                'ok': True,
                'request_id': rid,
                'option_id': oid,
                'option_name': str(matched.get('name') or oid),
            }

    def wait_decision(
        self,
        request_id: str,
        *,
        cancel_event: threading.Event | None = None,
        timeout: float = 600.0,
    ) -> tuple[str, dict[str, Any]]:
        with self._lock:
            entry = self._pending.get(request_id)
        if not entry:
            return '', {}
        ev: threading.Event = entry['event']
        deadline = time.monotonic() + max(5.0, float(timeout))
        try:
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    return '', {}
                if ev.wait(timeout=0.15):
                    decision = str(entry.get('decision') or '')
                    matched = next((o for o in entry['options'] if o.get('option_id') == decision), {})
                    return decision, matched
            return '', {}
        finally:
            self.discard(request_id)

    def discard(self, request_id: str) -> None:
        with self._lock:
            entry = self._pending.pop(request_id, None)
            if entry:
                entry['event'].set()

    def list_pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    'request_id': rid,
                    'options': list(entry['options']),
                    'meta': dict(entry['meta']),
                }
                for rid, entry in self._pending.items()
            ]


def _format_permission_detail(tool_call: dict[str, Any]) -> tuple[str, str, str, str]:
    name = str(tool_call.get('name') or 'tool').strip()
    kind = str(tool_call.get('kind') or '').strip().lower()
    title = str(tool_call.get('title') or '').strip()
    args = tool_call.get('args') or tool_call.get('rawInput') or {}
    detail = ''
    if isinstance(args, dict):
        for key in ('CommandLine', 'command', 'Path', 'path', 'TargetFile', 'file_path', 'url', 'Url'):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                detail = val.strip()
                break
        if not detail and args:
            detail = _one_line(json.dumps(args, ensure_ascii=False), 260)
    if not title:
        title = detail or name
    return name, kind, _one_line(title, 180), _one_line(detail, 280)


def _normalize_permission_options(raw_options: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in raw_options or []:
        if not isinstance(item, dict):
            continue
        oid = str(item.get('optionId') or item.get('id') or '').strip()
        if not oid:
            continue
        kind = str(item.get('kind') or '').strip().lower()
        raw_name = str(item.get('name') or '').strip()
        label = _OPTION_LABELS_ZH.get(oid.lower()) or _OPTION_LABELS_ZH.get(kind) or raw_name or oid
        out.append({'option_id': oid, 'name': label, 'kind': kind, 'raw_name': raw_name})
    if not out:
        out = [
            {'option_id': 'allow', 'name': '允许', 'kind': 'allow_once', 'raw_name': 'Allow'},
            {'option_id': 'deny', 'name': '拒绝', 'kind': 'reject_once', 'raw_name': 'Deny'},
        ]
    return out


def _extract_changed_path(tool_call: dict[str, Any], cwd: str) -> str:
    name = str(tool_call.get('name') or '').strip().lower()
    kind = str(tool_call.get('kind') or '').strip().lower()
    if name not in _WRITE_TOOLS and kind not in ('edit', 'write', 'delete'):
        return ''
    args = tool_call.get('args') or tool_call.get('rawInput') or {}
    if not isinstance(args, dict):
        return ''
    for key in ('Path', 'path', 'TargetFile', 'file_path', 'filePath'):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            raw = val.strip()
            try:
                rel = Path(raw).resolve().relative_to(Path(cwd).resolve()).as_posix()
                return rel
            except Exception:
                return raw
    return ''


class _ACPWorker:
    """Single live `agy acp` stdio JSON-RPC worker bound to one (exe, cwd) pair."""

    def __init__(self, exe: str, cwd: str, *, sandbox: bool = True) -> None:
        self.exe = exe
        self.cwd = cwd
        self.sandbox = sandbox
        self.lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_tail: list[str] = []
        self._next_id = 0
        self._initialized = False
        self._known_sessions: set[str] = set()
        self._session_models: dict[str, str] = {}

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        if self.is_alive() and self._initialized:
            return
        self.close()
        args = ['acp']
        if self.sandbox:
            args.append('--sandbox')
        argv = _wrap_command_for_os(self.exe, args)
        self._queue = queue.Queue()
        self._stderr_tail = []
        self._next_id = 0
        self._initialized = False
        self._known_sessions = set()
        self._session_models = {}
        try:
            proc = subprocess.Popen(
                argv,
                cwd=self.cwd,
                env=_cli_utf8_env(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                errors='replace',
                bufsize=1,
                start_new_session=os.name != 'nt',
                creationflags=_win_creationflags(),
            )
        except OSError as exc:
            raise HarnessError(f'无法启动 Antigravity ACP 服务：{exc}', code='cli_launch_failed') from exc
        self._proc = proc

        def _read_stdout() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    s = line.strip()
                    if not s:
                        continue
                    try:
                        msg = json.loads(s)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict):
                        self._queue.put(msg)
            finally:
                self._queue.put(None)

        def _read_stderr() -> None:
            try:
                assert proc.stderr is not None
                for line in proc.stderr:
                    txt = line.rstrip()
                    if txt:
                        self._stderr_tail.append(txt)
                        if len(self._stderr_tail) > 40:
                            del self._stderr_tail[:-40]
            except Exception:
                pass

        threading.Thread(target=_read_stdout, daemon=True).start()
        threading.Thread(target=_read_stderr, daemon=True).start()

        res = self._call_sync(
            'initialize',
            {
                'protocolVersion': 1,
                'clientCapabilities': {},
                'clientInfo': {'name': 'WeaveDesk', 'version': '0.2'},
            },
            timeout=20.0,
        )
        if not isinstance(res, dict):
            self.close()
            raise HarnessError('Antigravity ACP 初始化未返回有效响应', code='cli_failed')
        self._initialized = True

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        self._initialized = False
        self._known_sessions.clear()
        self._session_models.clear()
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass

    def _next_req_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def send_json(self, obj: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise HarnessError('Antigravity ACP 进程已意外退出', code='cli_failed')
        try:
            proc.stdin.write(json.dumps(obj, ensure_ascii=False) + '\n')
            proc.stdin.flush()
        except OSError as exc:
            self.close()
            raise HarnessError(f'写入 Antigravity ACP 通道失败：{exc}', code='cli_failed') from exc

    def _call_sync(self, method: str, params: dict[str, Any], *, timeout: float = 20.0) -> dict[str, Any]:
        req_id = self._next_req_id()
        self.send_json({'jsonrpc': '2.0', 'id': req_id, 'method': method, 'params': params})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                msg = self._queue.get(timeout=0.2)
            except queue.Empty:
                if not self.is_alive():
                    detail = _one_line(' '.join(self._stderr_tail[-5:]), 280)
                    raise HarnessError(f'Antigravity ACP 进程异常退出：{detail or "无输出"}', code='cli_failed')
                continue
            if msg is None:
                detail = _one_line(' '.join(self._stderr_tail[-5:]), 280)
                raise HarnessError(f'Antigravity ACP 通道已关闭：{detail or "无输出"}', code='cli_failed')
            if msg.get('id') == req_id:
                if 'error' in msg:
                    err = msg['error']
                    err_msg = err.get('message') if isinstance(err, dict) else str(err)
                    raise HarnessError(f'Antigravity ACP {method} 失败：{err_msg}', code='cli_failed')
                return msg.get('result') if isinstance(msg.get('result'), dict) else {}
        raise HarnessError(f'Antigravity ACP {method} 超时', code='timeout')

    def ensure_session(self, native_session_id: str) -> tuple[str, bool]:
        """Return the effective session ID and whether its context was restored."""
        sid = (native_session_id or '').strip()
        if sid and sid in self._known_sessions:
            return sid, True
        if sid:
            try:
                res = self._call_sync('session/resume', {'sessionId': sid, 'cwd': self.cwd, 'mcpServers': []}, timeout=20.0)
                resolved = str(res.get('sessionId') or '').strip() or sid
                self._known_sessions.add(resolved)
                return resolved, resolved == sid
            except HarnessError:
                pass
        res = self._call_sync('session/new', {'cwd': self.cwd, 'mcpServers': []}, timeout=20.0)
        resolved = str(res.get('sessionId') or '').strip()
        if not resolved:
            raise HarnessError('Antigravity ACP 未返回 sessionId', code='cli_failed')
        self._known_sessions.add(resolved)
        cur_model = str(((res.get('models') or {}).get('currentModelId')) or '').strip()
        if cur_model:
            self._session_models[resolved] = cur_model
        return resolved, False

    def set_model_if_needed(self, sid: str, model_id: str) -> None:
        target = (model_id or '').strip()
        if not target or self._session_models.get(sid) == target:
            return
        self._call_sync('session/set_model', {'sessionId': sid, 'modelId': target}, timeout=15.0)
        self._session_models[sid] = target

    def stream_turn(
        self,
        *,
        sid: str,
        prompt_text: str,
        broker: ACPPermissionBroker,
        timeout: float,
        cancel_event: threading.Event | None = None,
        approval_policy: str = DEFAULT_APPROVAL_POLICY,
    ) -> Iterator[dict[str, Any]]:
        req_id = self._next_req_id()
        self.send_json(
            {
                'jsonrpc': '2.0',
                'id': req_id,
                'method': 'session/prompt',
                'params': {
                    'sessionId': sid,
                    'prompt': [{'type': 'text', 'text': prompt_text}],
                },
            }
        )
        deadline = time.monotonic() + max(30.0, float(timeout))
        answer_parts: list[str] = []
        reasoning_parts: list[str] = []
        changed_files: list[str] = []
        auto_approved_count = 0
        eff_policy = normalize_approval_policy(approval_policy)

        while True:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    self.send_json({'jsonrpc': '2.0', 'method': 'session/cancel', 'params': {'sessionId': sid}})
                except Exception:
                    pass
                self.close()
                yield {'type': 'cancelled', 'partial': ''.join(answer_parts).strip()}
                return

            if time.monotonic() >= deadline:
                try:
                    self.send_json({'jsonrpc': '2.0', 'method': 'session/cancel', 'params': {'sessionId': sid}})
                except Exception:
                    pass
                self.close()
                raise HarnessError(f'Antigravity ACP 执行超时（>{int(timeout)}s）', code='timeout')

            try:
                msg = self._queue.get(timeout=0.15)
            except queue.Empty:
                if not self.is_alive():
                    detail = _one_line(' '.join(self._stderr_tail[-5:]), 280)
                    raise HarnessError(f'Antigravity ACP 进程意外退出：{detail or "无输出"}', code='cli_failed')
                continue

            if msg is None:
                detail = _one_line(' '.join(self._stderr_tail[-5:]), 280)
                raise HarnessError(f'Antigravity ACP 通道中断：{detail or "无输出"}', code='cli_failed')

            # Server -> client interactive request (has both `method` and `id`).
            if 'method' in msg and 'id' in msg:
                method = str(msg.get('method') or '')
                rpc_id = msg.get('id')
                params = msg.get('params') if isinstance(msg.get('params'), dict) else {}
                if method == 'session/request_permission':
                    tool_call = params.get('toolCall') if isinstance(params.get('toolCall'), dict) else {}
                    tool_name, tool_kind, title, detail = _format_permission_detail(tool_call)
                    options = _normalize_permission_options(params.get('options'))
                    should_auto, reason = evaluate_permission_policy(
                        tool_call,
                        cwd=self.cwd,
                        policy=eff_policy,
                    )
                    allow_opt = _pick_allow_option(options) if should_auto else None
                    if should_auto and allow_opt is not None:
                        auto_approved_count += 1
                        self.send_json(
                            {
                                'jsonrpc': '2.0',
                                'id': rpc_id,
                                'result': {
                                    'outcome': {
                                        'outcome': 'selected',
                                        'optionId': allow_opt['option_id'],
                                    }
                                },
                            }
                        )
                        yield {
                            'type': 'permission_auto',
                            'tool_name': tool_name,
                            'tool_kind': tool_kind,
                            'title': title,
                            'detail': detail,
                            'reason': reason,
                            'count': auto_approved_count,
                        }
                        continue
                    perm_id = broker.create(
                        options,
                        meta={
                            'session_id': sid,
                            'tool_name': tool_name,
                            'tool_kind': tool_kind,
                            'title': title,
                            'detail': detail,
                            'reason': reason,
                        },
                    )
                    yield {
                        'type': 'permission_request',
                        'request_id': perm_id,
                        'tool_name': tool_name,
                        'tool_kind': tool_kind,
                        'title': title,
                        'detail': detail,
                        'reason': reason,
                        'options': options,
                    }
                    # Extend deadline while waiting for human approval so user isn't timed out mid-thought.
                    wait_started = time.monotonic()
                    chosen_id, chosen_opt = broker.wait_decision(
                        perm_id,
                        cancel_event=cancel_event,
                        timeout=600.0,
                    )
                    deadline += max(0.0, time.monotonic() - wait_started)
                    if cancel_event is not None and cancel_event.is_set():
                        try:
                            self.send_json(
                                {'jsonrpc': '2.0', 'id': rpc_id, 'result': {'outcome': {'outcome': 'cancelled'}}}
                            )
                            self.send_json({'jsonrpc': '2.0', 'method': 'session/cancel', 'params': {'sessionId': sid}})
                        except Exception:
                            pass
                        self.close()
                        yield {'type': 'cancelled', 'partial': ''.join(answer_parts).strip()}
                        return
                    if chosen_id:
                        self.send_json(
                            {
                                'jsonrpc': '2.0',
                                'id': rpc_id,
                                'result': {'outcome': {'outcome': 'selected', 'optionId': chosen_id}},
                            }
                        )
                        yield {
                            'type': 'permission_resolved',
                            'request_id': perm_id,
                            'option_id': chosen_id,
                            'option_name': str(chosen_opt.get('name') or chosen_id),
                            'kind': str(chosen_opt.get('kind') or ''),
                            'title': title,
                        }
                    else:
                        self.send_json(
                            {'jsonrpc': '2.0', 'id': rpc_id, 'result': {'outcome': {'outcome': 'cancelled'}}}
                        )
                        yield {
                            'type': 'permission_resolved',
                            'request_id': perm_id,
                            'option_id': 'cancelled',
                            'option_name': '已超时取消',
                            'kind': 'reject_once',
                            'title': title,
                        }
                else:
                    # Unknown server->client RPC: return JSON-RPC Method Not Found cleanly.
                    self.send_json(
                        {
                            'jsonrpc': '2.0',
                            'id': rpc_id,
                            'error': {'code': -32601, 'message': f'Unsupported client method: {method}'},
                        }
                    )
                continue

            # Notification: session/update
            if msg.get('method') == 'session/update':
                upd = (msg.get('params') or {}).get('update') or {}
                if not isinstance(upd, dict):
                    continue
                kind = str(upd.get('sessionUpdate') or '')
                if kind == 'agent_message_chunk':
                    content = upd.get('content')
                    text = content.get('text') if isinstance(content, dict) else ''
                    if isinstance(text, str) and text:
                        answer_parts.append(text)
                        yield {'type': 'delta', 'text': text}
                elif kind == 'agent_thought_chunk':
                    content = upd.get('content')
                    text = content.get('text') if isinstance(content, dict) else ''
                    if isinstance(text, str) and text:
                        reasoning_parts.append(text)
                        yield {'type': 'reasoning', 'text': text}
                elif kind in ('tool_call', 'tool_call_update'):
                    tname, _, ttitle, _ = _format_permission_detail(upd)
                    status_str = str(upd.get('status') or '')
                    if status_str in ('in_progress', 'running', 'completed'):
                        label = f'执行工具：{tname} · {ttitle}' if ttitle and ttitle != tname else f'执行工具：{tname}'
                        yield {'type': 'status', 'message': label}
                    if status_str in ('completed', 'in_progress', ''):
                        cpath = _extract_changed_path(upd, self.cwd)
                        if cpath and cpath not in changed_files:
                            changed_files.append(cpath)
                continue

            # Final response to session/prompt
            if msg.get('id') == req_id:
                if 'error' in msg:
                    err = msg['error']
                    err_msg = err.get('message') if isinstance(err, dict) else str(err)
                    code = 'rate_limited' if re.search(r'quota|rate|limit|exhausted', str(err_msg), re.I) else 'cli_failed'
                    raise HarnessError(f'Antigravity ACP 执行失败：{err_msg}', code=code)
                result_obj = msg.get('result') if isinstance(msg.get('result'), dict) else {}
                yield {
                    'type': '_acp_complete',
                    'answer': ''.join(answer_parts).strip(),
                    'reasoning': ''.join(reasoning_parts).strip(),
                    'changed_files': changed_files,
                    'usage': result_obj.get('usage') if isinstance(result_obj.get('usage'), dict) else {},
                    'stop_reason': str(result_obj.get('stopReason') or 'end_turn'),
                }
                return


class AntigravityACPClient:
    """Manages reusable `agy acp` workers per (executable, workspace_root)."""

    def __init__(self, broker: ACPPermissionBroker, *, sandbox: bool = True) -> None:
        self.broker = broker
        self.sandbox = sandbox
        self._pool_lock = threading.Lock()
        self._workers: dict[tuple[str, str], _ACPWorker] = {}

    def _get_worker(self, exe: str, cwd: str) -> _ACPWorker:
        key = (str(Path(exe).resolve()), str(Path(cwd).resolve()))
        with self._pool_lock:
            worker = self._workers.get(key)
            if worker is None:
                worker = _ACPWorker(exe, cwd, sandbox=self.sandbox)
                self._workers[key] = worker
            return worker

    def close_all(self) -> None:
        with self._pool_lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for w in workers:
            w.close()

    def run_stream(
        self,
        exe: str,
        req: RunRequest,
        *,
        timeout: float = 300.0,
        cancel_event: threading.Event | None = None,
        approval_policy: str = DEFAULT_APPROVAL_POLICY,
    ) -> Iterator[dict[str, Any]]:
        cwd = str(_require_workspace(req.workspace_root))

        requested_model = (req.model or '').strip()
        selection: dict[str, str] = {'actual_model': requested_model, 'applied_effort': (req.reasoning_effort or '').strip().lower()}
        if requested_model:
            catalog = discover_antigravity_models(exe)
            selection = resolve_antigravity_selection(requested_model, req.reasoning_effort or '', catalog)

        worker = self._get_worker(exe, cwd)
        started = time.monotonic()

        with worker.lock:
            yield {'type': 'status', 'message': '正在连接 Antigravity ACP 会话…'}
            _require_workspace(cwd)
            worker.start()
            sid, resumed = worker.ensure_session(req.native_session_id)
            # A failed resume opens a fresh session that needs the full brief.
            prompt_text = build_cli_prompt(replace(req, native_session_id=sid if resumed else ''))
            actual_model = selection.get('actual_model') or requested_model
            if actual_model:
                worker.set_model_if_needed(sid, actual_model)
            eff_policy = normalize_approval_policy(approval_policy)
            if eff_policy == 'auto_read':
                connect_msg = '已连接 Antigravity ACP（只读操作自动审核放行，仅改动本地文件时弹窗确认）…'
            elif eff_policy == 'auto_all':
                connect_msg = '已连接 Antigravity ACP（当前为全自动放行模式）…'
            else:
                connect_msg = '已连接 Antigravity ACP，等待回复（所有工具调用将在此弹出授权）…'
            yield {'type': 'status', 'message': connect_msg}

            _require_workspace(cwd)
            final_data: dict[str, Any] | None = None
            for ev in worker.stream_turn(
                sid=sid,
                prompt_text=prompt_text,
                broker=self.broker,
                timeout=float(req.timeout or timeout),
                cancel_event=cancel_event,
                approval_policy=eff_policy,
            ):
                if ev.get('type') == 'cancelled':
                    yield ev
                    return
                if ev.get('type') == '_acp_complete':
                    final_data = ev
                    break
                yield ev

        if final_data is None:
            raise HarnessError('Antigravity ACP 未返回完整响应', code='empty_response')

        answer = str(final_data.get('answer') or '').strip()
        if not answer:
            raise HarnessError('Antigravity ACP 返回了空响应', code='empty_response')

        raw_usage = final_data.get('usage') or {}
        in_tok = int(raw_usage.get('inputTokens') or 0)
        out_tok = int(raw_usage.get('outputTokens') or 0)
        tot_tok = int(raw_usage.get('totalTokens') or (in_tok + out_tok))
        cache_read = int(raw_usage.get('cachedReadTokens') or 0)
        exact = bool(tot_tok > 0 or in_tok > 0 or out_tok > 0)
        usage = UsageStats(
            input_tokens=in_tok if exact else estimate_tokens(prompt_text),
            output_tokens=out_tok if exact else estimate_tokens(answer),
            total_tokens=tot_tok if exact else (estimate_tokens(prompt_text) + estimate_tokens(answer)),
            exact=exact,
        )
        raw_meta: dict[str, Any] = {
            'transport': 'acp',
            'native_session_id': sid,
            'resumed': resumed,
            'usage_source': 'antigravity-acp' if exact else 'estimated',
            'stop_reason': final_data.get('stop_reason') or 'end_turn',
        }
        if cache_read > 0:
            raw_meta['cache_read_tokens'] = cache_read
        if selection.get('applied_effort'):
            raw_meta['applied_effort'] = selection['applied_effort']

        result = RunResult(
            answer=answer,
            agent='Antigravity',
            model=actual_model or 'antigravity-default',
            provider='antigravity_acp',
            usage=usage,
            latency_ms=int((time.monotonic() - started) * 1000),
            finish_reason=str(final_data.get('stop_reason') or 'stop'),
            reasoning=str(final_data.get('reasoning') or ''),
            changed_files=list(final_data.get('changed_files') or []),
            raw_meta=raw_meta,
        )
        yield {'type': 'done', 'result': result}
