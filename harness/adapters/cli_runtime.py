from __future__ import annotations

import codecs
import contextlib
import json
import queue
import signal
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from ..protocol import HarnessError


IGNORED_DIRS = {'.git', '.local-memory', '.memory', '.worktrees', '__pycache__', '.venv', 'node_modules'}


_PROBE_CACHE: dict[tuple[str, ...], tuple[float, Any]] = {}
_PROBE_LOCK = threading.Lock()
_PROBE_TTL_SECONDS = 300.0
_HEALTH_TTL_SECONDS = 20.0


def clear_cli_probe_cache() -> None:
    """Clear cached model catalogs / health probes (mainly for tests)."""
    with _PROBE_LOCK:
        _PROBE_CACHE.clear()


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
            dirs.extend([Path(appdata) / 'npm', Path(appdata) / 'npm' / 'node_modules' / '.bin'])
        if localappdata:
            dirs.append(Path(localappdata) / 'agy' / 'bin')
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


def _one_line(text: Any, limit: int = 360) -> str:
    return ' '.join(str(text or '').split())[:limit]


def _cli_utf8_env() -> dict[str, str]:
    # The parent decodes CLI pipes as UTF-8; Python-based wrappers must agree
    # even on Windows systems whose default code page is CP936.
    # Also mark the child process so project memory hooks do not double-inject or
    # double-archive turns that WeaveDesk itself manages.
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "WEAVEDESK_HARNESS_CHILD": "1"}


def _win_creationflags() -> int:
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0


def _run_probe(argv: list[str], *, timeout: float) -> subprocess.CompletedProcess[str]:
    """Run a tiny read-only CLI probe (version/login/models) without a shell."""
    wrapped = _wrap_command_for_os(argv[0], argv[1:])
    return subprocess.run(
        wrapped,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        env=_cli_utf8_env(),
        timeout=timeout,
        shell=False,
        creationflags=_win_creationflags(),
    )


def _cached_probe(key: tuple[str, ...], loader: Callable[[], Any], *, ttl: float = _PROBE_TTL_SECONDS) -> Any:
    now = time.monotonic()
    with _PROBE_LOCK:
        hit = _PROBE_CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]
    value = loader()
    with _PROBE_LOCK:
        _PROBE_CACHE[key] = (time.monotonic() + ttl, value)
    return value


@dataclass
class CLIInvocation:
    """Resolved argv + honest metadata about what the CLI actually used."""

    argv: list[str]
    stdin: str | None = None
    model: str = ''
    effort: str = ''
    meta: dict[str, Any] = field(default_factory=dict)


def _require_workspace(root: str) -> Path:
    """Resolve an explicit directory before any CLI probe or execution."""
    try:
        if root and str(root).strip():
            directory = Path(root).resolve(strict=True)
            if directory.is_dir():
                return directory
    except (OSError, RuntimeError, ValueError):
        pass
    raise HarnessError(
        f'项目工作目录无效或不可访问（{root or "未设置"}），请检查项目路径后重试。',
        code='invalid_config',
    )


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


def _json_event(line: str) -> dict[str, Any]:
    try:
        value = json.loads(line)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _supports_option(exe: str, args: tuple[str, ...], option: str) -> bool:
    def probe():
        try:
            result = _run_probe([exe, *args, '--help'], timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return option in (result.stdout + result.stderr)

    return _cached_probe(('help', exe, *args, option), probe)


def _cleanup_temp_dir(path: str | Path, *, retries: int = 6, delay: float = 0.05) -> None:
    """Remove a temporary directory without raising WinError 32 on delayed Windows handle release."""
    target = Path(path)
    for attempt in range(retries):
        if not target.exists():
            return
        try:
            shutil.rmtree(target)
            return
        except PermissionError:
            if attempt + 1 < retries:
                time.sleep(delay)
        except FileNotFoundError:
            return
        except OSError:
            break
    shutil.rmtree(target, ignore_errors=True)


@contextlib.contextmanager
def _safe_temp_dir(prefix: str) -> Iterator[str]:
    tmp_dir = tempfile.mkdtemp(prefix=prefix)
    try:
        yield tmp_dir
    finally:
        _cleanup_temp_dir(tmp_dir)


def _windows_job():
    """Track descendants even when the CLI launcher exits before cancellation."""
    import ctypes
    from ctypes.wintypes import HANDLE

    kernel = ctypes.WinDLL('kernel32')
    kernel.CreateJobObjectW.restype = HANDLE
    job = kernel.CreateJobObjectW(None, None)
    return HANDLE(job)


def _stop_process(proc: subprocess.Popen, job) -> None:
    # Windows npm launchers run the actual CLI below cmd.exe.
    if job:
        import ctypes
        ctypes.windll.kernel32.TerminateJobObject(job, 1)
    elif os.name == 'nt':
        try:
            subprocess.run(
                ['taskkill.exe', '/T', '/F', '/PID', str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                creationflags=_win_creationflags(),
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def _read_cli(plan: CLIInvocation, cwd: str, timeout: float,
              cancel: threading.Event, partial: list[str],
              parse_event: Callable[[str, str], dict[str, str] | None]):
    """Drain stdout independently of stdin writes and silent periods."""
    mode = plan.meta['stream_mode']
    output = []
    chunks = queue.SimpleQueue()
    deadline = time.monotonic() + timeout
    argv = _wrap_command_for_os(plan.argv[0], plan.argv[1:])
    with tempfile.TemporaryFile() as errors:
        job = _windows_job() if os.name == 'nt' else None
        if job:
            import ctypes
            kernel = ctypes.windll.kernel32
        try:
            proc = subprocess.Popen(
                argv, cwd=cwd, env=_cli_utf8_env(), start_new_session=os.name != 'nt',
                stdin=subprocess.PIPE if plan.stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=errors,
                creationflags=_win_creationflags(),
            )
        except BaseException:
            if job:
                kernel.CloseHandle(job)
            raise
        if job and not kernel.AssignProcessToJobObject(job, ctypes.c_void_p(int(proc._handle))):
            kernel.CloseHandle(job)
            job = None

        def write_prompt():
            try:
                with proc.stdin:
                    proc.stdin.write(plan.stdin.encode('utf-8'))
            except BrokenPipeError:
                pass

        def read_output():
            try:
                with proc.stdout:
                    decoder = codecs.getincrementaldecoder('utf-8')('replace')
                    read = proc.stdout.read1 if mode == 'plain' else proc.stdout.readline
                    while data := read():
                        chunks.put(decoder.decode(data))
                    chunks.put(decoder.decode(b'', final=True))
            finally:
                chunks.put(None)

        try:
            threading.Thread(target=read_output, daemon=True).start()
            if proc.stdin is not None:
                threading.Thread(target=write_prompt, daemon=True).start()
            eof = False
            while not eof or proc.poll() is None:
                if cancel.is_set():
                    return None
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(argv, timeout)
                try:
                    chunk = chunks.get(timeout=0.05)
                except queue.Empty:
                    continue
                if chunk is None:
                    eof = True
                elif chunk:
                    output.append(chunk)
                    event = parse_event(mode, chunk)
                    if event:
                        if event['type'] == 'delta':
                            partial.append(event['text'])
                        yield event
            errors.seek(0)
            return proc.returncode, ''.join(output), errors.read().decode('utf-8', 'replace')
        finally:
            try:
                if proc.returncode is None:
                    _stop_process(proc, job)
            finally:
                if job:
                    kernel.CloseHandle(job)
