from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any
from ..protocol import HarnessError
from .cli_runtime import _one_line, _run_probe, _cached_probe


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
