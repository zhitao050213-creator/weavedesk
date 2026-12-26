"""Local CLI Harness adapters for Codex, DSH, and Antigravity.

Security & portability guarantees:
- Never uses shell=True (prevents command injection).
- Captures workspace file changes (changed_files) safely via before/after snapshots
  so WeaveDesk can record verified deliverables in memory.sqlite turn_files.
- Passes the selected model / reasoning effort to the real CLI invocation, validates
  it against the CLI's own catalog when available, and refuses silent fallbacks.
- Uses the least-privilege permission path for every provider (workspace-scoped
  read allowance for Antigravity, workspace-write sandbox for Codex, the shipped
  non-interactive DSH headless profile with workspace-write permissions).
"""
from __future__ import annotations

import codecs
import contextlib
import json
import queue
import signal
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ..config import normalize_dsh_profile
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

# Antigravity accepts a model family plus --effort (it switches to the matching
# "<family>-<effort>" variant). The values below are the levels the CLI documents.
ANTIGRAVITY_ALLOWED_EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')

# DSH's deepseek-official adapter accepts off/low/high/max (there is no medium).
DSH_ALLOWED_EFFORTS = ('off', 'low', 'high', 'max')
DSH_DEFAULT_MODEL = 'deepseek-flash'
DSH_DEFAULT_EFFORT = 'high'
# Two advertised models of the installed DSH adapter plus the two legacy DeepSeek
# ids that were verified to still be accepted by deepseek-official.
DSH_MODEL_IDS = ('deepseek-flash', 'deepseek-v4-pro', 'deepseek-chat', 'deepseek-reasoner')
DSH_PROVIDER = 'deepseek-official'

# Never use danger-full-access / --dangerously-skip-permissions as the default.
CODEX_SANDBOX_MODE = 'workspace-write'
DSH_PERMISSION_MODE = 'workspace-write'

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


# ---------------------------------------------------------------------------
# Provider model catalogs (cached, read-only CLI probes)
# ---------------------------------------------------------------------------


def _parse_antigravity_models_output(stdout: str) -> list[dict[str, str]]:
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in (stdout or '').splitlines():
        line = raw.strip().lstrip('\ufeff')
        if '\t' not in line:
            continue
        model_id, name = line.split('\t', 1)
        model_id = model_id.strip()
        name = name.strip()
        if not model_id or any(ch.isspace() for ch in model_id) or model_id in seen:
            continue
        seen.add(model_id)
        models.append({'id': model_id, 'name': name or model_id})
    return models


def discover_antigravity_models(exe: str, *, timeout: float = 30.0) -> list[dict[str, str]]:
    """Return the models advertised by ``agy models`` (id + display name)."""

    def load() -> list[dict[str, str]]:
        try:
            proc = _run_probe([exe, 'models'], timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise HarnessError('Antigravity CLI 模型目录探测超时（agy models）', code='cli_probe_failed') from exc
        except OSError as exc:
            raise HarnessError(f'无法启动 Antigravity CLI 进行模型探测：{exc}', code='cli_probe_failed') from exc
        if proc.returncode != 0:
            detail = _one_line(proc.stderr or proc.stdout, 240)
            raise HarnessError(
                f'Antigravity CLI 模型目录探测失败（退出码 {proc.returncode}）：{detail or "无输出"}',
                code='cli_probe_failed',
            )
        models = _parse_antigravity_models_output(proc.stdout or '')
        if not models:
            raise HarnessError('Antigravity CLI 未返回可用模型列表（请确认已登录）', code='cli_probe_failed')
        return models

    return _cached_probe(('antigravity.models', exe), load)


def _parse_antigravity_family(model_id: str) -> tuple[str, str]:
    for level in sorted(ANTIGRAVITY_ALLOWED_EFFORTS, key=len, reverse=True):
        suffix = f'-{level}'
        if model_id.endswith(suffix) and len(model_id) > len(suffix):
            return model_id[: -len(suffix)], level
    return model_id, ''


def antigravity_model_families(models: list[dict[str, str]]) -> list[str]:
    """Return adjustable model families (variants exist) in catalog order."""
    families: list[str] = []
    for item in models or []:
        model_id = str(item.get('id') or '').strip()
        if not model_id:
            continue
        family, level = _parse_antigravity_family(model_id)
        if level and family not in families:
            families.append(family)
    return families


def _clean_antigravity_family_label(raw_name: str, level: str) -> str:
    label = (raw_name or '').strip()
    if level and label:
        label = re.sub(r'\s*\((?:low|medium|high|xhigh|extra|max)\)\s*$', '', label, flags=re.I).strip()
    return label


def antigravity_catalog_details(models: list[dict[str, str]]) -> dict[str, Any]:
    """Return ordered model IDs/families, per-model allowed efforts, default efforts, and display labels."""
    ordered: list[str] = []
    efforts_by_model: dict[str, list[str]] = {}
    labels_by_model: dict[str, str] = {}
    effort_rank = {lvl: idx for idx, lvl in enumerate(ANTIGRAVITY_ALLOWED_EFFORTS)}

    for item in models or []:
        model_id = str(item.get('id') or '').strip()
        if not model_id:
            continue
        raw_name = str(item.get('name') or '').strip()
        family, level = _parse_antigravity_family(model_id)
        key = family if level else model_id
        if key not in ordered:
            ordered.append(key)
            efforts_by_model[key] = []
        if level and level not in efforts_by_model[key]:
            efforts_by_model[key].append(level)
        clean_label = _clean_antigravity_family_label(raw_name, level)
        if clean_label and key not in labels_by_model:
            labels_by_model[key] = clean_label

    default_efforts: dict[str, str] = {}
    union_efforts: list[str] = []
    for key in ordered:
        levels = sorted(efforts_by_model[key], key=lambda x: effort_rank.get(x, 99))
        efforts_by_model[key] = levels
        if 'high' in levels:
            default_efforts[key] = 'high'
        elif 'medium' in levels:
            default_efforts[key] = 'medium'
        elif levels:
            default_efforts[key] = levels[0]
        else:
            default_efforts[key] = ''
        for lvl in levels:
            if lvl not in union_efforts:
                union_efforts.append(lvl)
    union_efforts.sort(key=lambda x: effort_rank.get(x, 99))

    return {
        'models': ordered,
        'model_efforts': efforts_by_model,
        'model_labels': labels_by_model,
        'default_efforts': default_efforts,
        'efforts': union_efforts,
    }


def codex_catalog_details(models: list[dict[str, Any]]) -> dict[str, Any]:
    """Return visible Codex slugs, per-model allowed efforts, default efforts, and display labels."""
    ordered: list[str] = []
    efforts_by_model: dict[str, list[str]] = {}
    labels_by_model: dict[str, str] = {}
    default_efforts: dict[str, str] = {}
    union_efforts: list[str] = []
    effort_rank = {'off': 0, 'low': 1, 'medium': 2, 'high': 3, 'xhigh': 4, 'max': 5}

    for item in models or []:
        slug = str(item.get('id') or '').strip()
        if not slug:
            continue
        vis = str(item.get('visibility') or '').lower()
        if vis and vis != 'list':
            continue
        if slug not in ordered:
            ordered.append(slug)
        levels = [str(x).lower() for x in (item.get('efforts') or []) if str(x).strip()]
        levels = sorted(dict.fromkeys(levels), key=lambda x: effort_rank.get(x, 99))
        efforts_by_model[slug] = levels
        name = str(item.get('name') or '').strip()
        if name:
            labels_by_model[slug] = name
        def_eff = str(item.get('default_effort') or '').strip().lower()
        default_efforts[slug] = def_eff if def_eff in levels else (levels[0] if levels else '')
        for lvl in levels:
            if lvl not in union_efforts:
                union_efforts.append(lvl)
    union_efforts.sort(key=lambda x: effort_rank.get(x, 99))

    return {
        'models': ordered,
        'model_efforts': efforts_by_model,
        'model_labels': labels_by_model,
        'default_efforts': default_efforts,
        'efforts': union_efforts,
    }


def resolve_antigravity_selection(
    requested: str,
    effort: str,
    models: list[dict[str, str]],
) -> dict[str, str]:
    """Map a UI model selection + effort onto the real ``agy`` model/effort.

    ``agy models`` lists concrete variants such as ``claude-sonnet-5-5-medium``.
    The CLI also accepts the base family (``claude-sonnet-5-5``) together with
    ``--effort medium`` and resolves it to that exact variant. We verify the
    variant exists and return its real id so ``RunResult.model`` never claims a
    model that was not used. Unknown models / unavailable efforts raise.
    """
    req = str(requested or '').strip()
    eff = str(effort or '').strip().lower()
    if eff and eff not in ANTIGRAVITY_ALLOWED_EFFORTS:
        raise HarnessError(
            f'Antigravity 不支持推理强度「{eff}」；可用：{", ".join(ANTIGRAVITY_ALLOWED_EFFORTS)}',
            code='unsupported_effort',
        )

    by_id: dict[str, dict[str, str]] = {}
    by_name: dict[str, str] = {}
    variant_levels: dict[str, list[str]] = {}
    plain_ids: list[str] = []
    for item in models or []:
        model_id = str(item.get('id') or '').strip()
        if not model_id:
            continue
        by_id[model_id] = item
        name = str(item.get('name') or '').strip()
        if name:
            by_name.setdefault(name.lower(), model_id)
        family, level = _parse_antigravity_family(model_id)
        if level:
            variant_levels.setdefault(family, []).append(level)
        elif model_id not in plain_ids:
            plain_ids.append(model_id)

    if not req:
        # No model was selected: let the CLI use its persistent default. We only
        # report a concrete model when the caller actually pinned one.
        return {'model_arg': '', 'effort_arg': eff, 'actual_model': '', 'applied_effort': eff, 'family': ''}

    matched = req if req in by_id else ''
    if not matched:
        lower = req.lower()
        for model_id in by_id:
            if model_id.lower() == lower:
                matched = model_id
                break
        if not matched:
            matched = by_name.get(lower, '')

    suffix = ''
    if matched:
        family, suffix = _parse_antigravity_family(matched)
        if not suffix and matched in variant_levels:
            family = matched
    else:
        family = req
        if family not in variant_levels and family not in plain_ids:
            choices = antigravity_model_families(models) + [m for m in plain_ids if m not in variant_levels]
            raise HarnessError(
                f'Antigravity CLI 不接受模型「{req}」。请在界面重新选择模型；可用：{", ".join(choices) or "（未发现）"}',
                code='unsupported_model',
            )

    if not eff:
        if suffix:
            return {
                'model_arg': matched,
                'effort_arg': '',
                'actual_model': matched,
                'applied_effort': suffix,
                'family': family,
            }
        # Family without an explicit effort: pass the family, do not claim a variant.
        model_arg = family if family in variant_levels else (matched or family)
        return {
            'model_arg': model_arg,
            'effort_arg': '',
            'actual_model': model_arg,
            'applied_effort': '',
            'family': family,
        }

    levels = variant_levels.get(family, [])
    if not levels:
        raise HarnessError(
            f'Antigravity 模型「{family}」的推理强度不可调（固定预算），无法应用「{eff}」',
            code='unsupported_effort',
        )
    if eff not in levels:
        raise HarnessError(
            f'Antigravity 模型「{family}」不支持推理强度「{eff}」；可用：{", ".join(levels)}',
            code='unsupported_effort',
        )
    candidate = f'{family}-{eff}'
    if candidate not in by_id:
        raise HarnessError(
            f'Antigravity 模型「{family}」没有「{eff}」变体；可用：{", ".join(levels)}',
            code='unsupported_effort',
        )
    return {
        'model_arg': family,
        'effort_arg': eff,
        'actual_model': candidate,
        'applied_effort': eff,
        'family': family,
    }


def _parse_codex_models_payload(payload: Any) -> list[dict[str, Any]]:
    raw = payload.get('models') if isinstance(payload, dict) else payload
    models: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return models
    for item in raw:
        if not isinstance(item, dict):
            continue
        slug = str(item.get('slug') or item.get('id') or '').strip()
        if not slug:
            continue
        levels: list[str] = []
        for level in item.get('supported_reasoning_levels') or []:
            val = level.get('effort') if isinstance(level, dict) else level
            val = str(val or '').strip().lower()
            if val and val not in levels:
                levels.append(val)
        models.append(
            {
                'id': slug,
                'name': str(item.get('display_name') or slug),
                'visibility': str(item.get('visibility') or ''),
                'efforts': levels,
                'default_effort': str(item.get('default_reasoning_level') or '').strip().lower(),
            }
        )
    return models


def discover_codex_models(exe: str, *, timeout: float = 30.0) -> list[dict[str, Any]]:
    """Return Codex's real model catalog via ``codex debug models``."""

    def load() -> list[dict[str, Any]]:
        try:
            proc = _run_probe([exe, 'debug', 'models'], timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise HarnessError('Codex CLI 模型目录探测超时（codex debug models）', code='cli_probe_failed') from exc
        except OSError as exc:
            raise HarnessError(f'无法启动 Codex CLI 进行模型探测：{exc}', code='cli_probe_failed') from exc
        if proc.returncode != 0:
            detail = _one_line(proc.stderr or proc.stdout, 240)
            raise HarnessError(
                f'Codex CLI 模型目录探测失败（退出码 {proc.returncode}）：{detail or "无输出"}',
                code='cli_probe_failed',
            )
        try:
            payload = json.loads(proc.stdout or '')
        except json.JSONDecodeError as exc:
            raise HarnessError(f'Codex CLI 模型目录不是合法 JSON：{exc}', code='cli_probe_failed') from exc
        models = _parse_codex_models_payload(payload)
        if not models:
            raise HarnessError('Codex CLI 模型目录为空', code='cli_probe_failed')
        return models

    return _cached_probe(('codex.models', exe), load)


def resolve_codex_selection(requested: str, effort: str, models: list[dict[str, Any]]) -> dict[str, str]:
    """Validate ``-m`` / ``model_reasoning_effort`` against Codex's real catalog."""
    req = str(requested or '').strip()
    eff = str(effort or '').strip().lower()
    if not req:
        return {'model': '', 'effort': eff}

    by_id = {str(m.get('id') or ''): m for m in models or [] if m.get('id')}
    by_name: dict[str, str] = {}
    visible: list[str] = []
    for item in models or []:
        slug = str(item.get('id') or '')
        name = str(item.get('name') or '').strip()
        if name:
            by_name.setdefault(name.lower(), slug)
        if str(item.get('visibility') or '').lower() == 'list' and slug not in visible:
            visible.append(slug)

    matched = req if req in by_id else ''
    if not matched:
        lower = req.lower()
        for slug in by_id:
            if slug.lower() == lower:
                matched = slug
                break
        if not matched:
            matched = by_name.get(lower, '')
    if not matched:
        raise HarnessError(
            f'Codex CLI 不接受模型「{req}」。可用：{", ".join(visible) or "（未发现可见模型）"}',
            code='unsupported_model',
        )

    entry = by_id[matched]
    levels = [str(x).lower() for x in (entry.get('efforts') or [])]
    if eff and not levels:
        raise HarnessError(
            f'Codex 模型「{matched}」未声明可调推理强度，无法应用「{eff}」',
            code='unsupported_effort',
        )
    if eff and eff not in levels:
        raise HarnessError(
            f'Codex 模型「{matched}」不支持推理强度「{eff}」；可用：{", ".join(levels)}',
            code='unsupported_effort',
        )
    return {'model': matched, 'effort': eff}


def resolve_dsh_selection(requested: str, effort: str) -> tuple[str, str]:
    """Validate DSH's deepseek-official route model + effort (no silent fallback)."""
    model = str(requested or '').strip() or DSH_DEFAULT_MODEL
    eff = str(effort or '').strip().lower() or DSH_DEFAULT_EFFORT
    if model not in DSH_MODEL_IDS:
        raise HarnessError(
            f'DSH 的 {DSH_PROVIDER} 路由不接受模型「{model}」。可用：{", ".join(DSH_MODEL_IDS)}',
            code='unsupported_model',
        )
    if eff not in DSH_ALLOWED_EFFORTS:
        raise HarnessError(
            f'DSH 的 {DSH_PROVIDER} 路由不支持推理强度「{eff}」；可用：{", ".join(DSH_ALLOWED_EFFORTS)}（DeepSeek 无 medium 档）',
            code='unsupported_effort',
        )
    return model, eff


def _dsh_home() -> Path:
    return Path(os.environ.get('DSH_HOME') or (Path.home() / '.dsh')).expanduser()


def _env_file_has_deepseek_key(path: Path) -> bool:
    try:
        text = path.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:].strip()
        if not line.startswith('DEEPSEEK_API_KEY'):
            continue
        if '=' in line:
            value = line.split('=', 1)[1].strip().strip('"\'')
            if value:
                return True
    return False


def dsh_credentials_available() -> bool:
    """Whether DSH headless can resolve model credentials without writing keys."""
    if os.environ.get('DEEPSEEK_API_KEY', '').strip():
        return True
    home = _dsh_home()
    for env_file in (Path.cwd() / '.env', home / '.env'):
        if _env_file_has_deepseek_key(env_file):
            return True
    cred_file = home / '.credentials.yaml'
    try:
        text = cred_file.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return False
    # The adapter's temporary patch restores DSH's own stored credentials. The
    # store either holds a DEEPSEEK_API_KEY reference or a DeepSeek account grant.
    return 'DEEPSEEK_API_KEY' in text or 'deepseek-account-platform/default' in text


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
