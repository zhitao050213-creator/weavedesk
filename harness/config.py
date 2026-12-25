"""Local-only configuration storage for WeaveDesk Harness (never committed to Git)."""
from __future__ import annotations

import json
import os
import urllib.parse
from pathlib import Path
from typing import Any

from .protocol import HarnessError

OPENAI_PRESETS: dict[str, dict[str, Any]] = {
    'deepseek': {
        'label': 'DeepSeek 官方 API',
        'base_url': 'https://api.deepseek.com/v1',
        'default_model': 'deepseek-chat',
        'models': ['deepseek-chat', 'deepseek-reasoner'],
        'env_keys': ['DEEPSEEK_API_KEY', 'WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
    'openai': {
        'label': 'OpenAI 官方 API',
        'base_url': 'https://api.openai.com/v1',
        'default_model': 'gpt-4o-mini',
        'models': ['gpt-4o-mini', 'gpt-4.1', 'o4-mini'],
        'env_keys': ['OPENAI_API_KEY', 'WEAVEDESK_API_KEY'],
    },
    'gemini': {
        'label': 'Gemini OpenAI 兼容端点',
        'base_url': 'https://generativelanguage.googleapis.com/v1beta/openai',
        'default_model': 'gemini-2.5-flash',
        'models': ['gemini-2.5-flash', 'gemini-2.5-pro'],
        'env_keys': ['GEMINI_API_KEY', 'WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
    'openrouter': {
        'label': 'OpenRouter',
        'base_url': 'https://openrouter.ai/api/v1',
        'default_model': 'openai/gpt-4o-mini',
        'models': ['openai/gpt-4o-mini', 'anthropic/claude-sonnet-4', 'deepseek/deepseek-chat'],
        'env_keys': ['OPENROUTER_API_KEY', 'WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
    'custom': {
        'label': '自定义 OpenAI 兼容服务',
        'base_url': 'http://127.0.0.1:8000/v1',
        'default_model': 'gpt-4o-mini',
        'models': ['gpt-4o-mini'],
        'env_keys': ['WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
}

DEFAULT_CONFIG: dict[str, Any] = {
    'version': 1,
    'ollama': {
        'base_url': 'http://127.0.0.1:11434',
        'default_model': 'qwen2.5:1.5b',
        'timeout': 120,
    },
    'openai_compat': {
        'preset': 'deepseek',
        'base_url': 'https://api.deepseek.com/v1',
        'api_key': '',
        'default_model': 'deepseek-chat',
        'timeout': 90,
    },
}


def validate_http_url(url: str, *, field_name: str = 'base_url') -> str:
    clean = (url or '').strip().rstrip('/')
    if not clean:
        raise HarnessError(f'{field_name} 不能为空', code='invalid_config')
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise HarnessError(
            f'{field_name} 必须是合法的 http:// 或 https:// 地址',
            code='invalid_config',
        )
    if parsed.username or parsed.password:
        raise HarnessError(f'{field_name} 中请勿内嵌账号密码', code='invalid_config')
    return clean


def mask_api_key(key: str) -> str:
    k = (key or '').strip()
    if not k:
        return ''
    if len(k) <= 8:
        return '***' + k[-2:]
    return f'{k[:3]}***{k[-4:]}'


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


class HarnessConfigStore:
    """Reads/writes local harness config inside .local-memory/harness_config.json."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).resolve()
        self.config_file = self.data_dir / 'harness_config.json'

    def load(self) -> dict[str, Any]:
        raw: dict[str, Any] = {}
        if self.config_file.is_file():
            try:
                loaded = json.loads(self.config_file.read_text(encoding='utf-8'))
                if isinstance(loaded, dict):
                    raw = loaded
            except Exception:
                raw = {}

        ol_in = raw.get('ollama') if isinstance(raw.get('ollama'), dict) else {}
        oa_in = raw.get('openai_compat') if isinstance(raw.get('openai_compat'), dict) else {}

        preset = str(oa_in.get('preset') or DEFAULT_CONFIG['openai_compat']['preset']).strip().lower()
        if preset not in OPENAI_PRESETS:
            preset = 'custom'

        return {
            'version': 1,
            'ollama': {
                'base_url': str(ol_in.get('base_url') or DEFAULT_CONFIG['ollama']['base_url']).strip().rstrip('/'),
                'default_model': str(ol_in.get('default_model') or DEFAULT_CONFIG['ollama']['default_model']).strip(),
                'timeout': self._parse_timeout(ol_in.get('timeout'), DEFAULT_CONFIG['ollama']['timeout']),
            },
            'openai_compat': {
                'preset': preset,
                'base_url': str(oa_in.get('base_url') or OPENAI_PRESETS[preset]['base_url']).strip().rstrip('/'),
                'api_key': str(oa_in.get('api_key') or '').strip(),
                'default_model': str(oa_in.get('default_model') or OPENAI_PRESETS[preset]['default_model']).strip(),
                'timeout': self._parse_timeout(oa_in.get('timeout'), DEFAULT_CONFIG['openai_compat']['timeout']),
            },
        }

    @staticmethod
    def _parse_timeout(val: Any, fallback: int) -> int:
        try:
            num = int(float(val))
            return max(5, min(600, num))
        except (TypeError, ValueError):
            return fallback

    def resolve_openai_api_key(self, cfg: dict[str, Any] | None = None) -> tuple[str, str]:
        """Return (api_key, source) where source is 'config', 'env:<NAME>', or 'none'."""
        cur = cfg if cfg is not None else self.load()
        oa = cur['openai_compat']
        if oa.get('api_key'):
            return oa['api_key'], 'config'

        preset = oa.get('preset') or 'custom'
        env_candidates = list(OPENAI_PRESETS.get(preset, OPENAI_PRESETS['custom'])['env_keys'])
        base_low = (oa.get('base_url') or '').lower()
        if 'deepseek' in base_low and 'DEEPSEEK_API_KEY' not in env_candidates:
            env_candidates.insert(0, 'DEEPSEEK_API_KEY')
        elif 'generativelanguage' in base_low and 'GEMINI_API_KEY' not in env_candidates:
            env_candidates.insert(0, 'GEMINI_API_KEY')

        for env_name in env_candidates:
            val = os.environ.get(env_name, '').strip()
            if val:
                return val, f'env:{env_name}'
        return '', 'none'

    def public_view(self, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return a frontend-safe config dictionary that NEVER includes raw API keys."""
        cur = cfg if cfg is not None else self.load()
        key, source = self.resolve_openai_api_key(cur)
        oa = cur['openai_compat']
        return {
            'config_path': str(self.config_file),
            'ollama': dict(cur['ollama']),
            'openai_compat': {
                'preset': oa['preset'],
                'base_url': oa['base_url'],
                'default_model': oa['default_model'],
                'timeout': oa['timeout'],
                'has_api_key': bool(key),
                'api_key_source': source,
                'api_key_preview': mask_api_key(key),
            },
            'presets': {
                k: {
                    'label': v['label'],
                    'base_url': v['base_url'],
                    'default_model': v['default_model'],
                    'models': list(v['models']),
                }
                for k, v in OPENAI_PRESETS.items()
            },
        }

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise HarnessError('配置格式无效', code='invalid_config')
        cur = self.load()

        if isinstance(patch.get('ollama'), dict):
            ol_p = patch['ollama']
            if 'base_url' in ol_p and str(ol_p['base_url']).strip():
                cur['ollama']['base_url'] = validate_http_url(str(ol_p['base_url']), field_name='Ollama 地址')
            if 'default_model' in ol_p and str(ol_p['default_model']).strip():
                cur['ollama']['default_model'] = str(ol_p['default_model']).strip()
            if 'timeout' in ol_p:
                cur['ollama']['timeout'] = self._parse_timeout(ol_p['timeout'], cur['ollama']['timeout'])

        if isinstance(patch.get('openai_compat'), dict):
            oa_p = patch['openai_compat']
            if 'preset' in oa_p:
                preset = str(oa_p['preset'] or 'custom').strip().lower()
                cur['openai_compat']['preset'] = preset if preset in OPENAI_PRESETS else 'custom'
            if 'base_url' in oa_p and str(oa_p['base_url']).strip():
                cur['openai_compat']['base_url'] = validate_http_url(
                    str(oa_p['base_url']),
                    field_name='OpenAI 兼容 API 地址',
                )
            if 'default_model' in oa_p and str(oa_p['default_model']).strip():
                cur['openai_compat']['default_model'] = str(oa_p['default_model']).strip()
            if 'timeout' in oa_p:
                cur['openai_compat']['timeout'] = self._parse_timeout(
                    oa_p['timeout'],
                    cur['openai_compat']['timeout'],
                )
            if oa_p.get('clear_api_key'):
                cur['openai_compat']['api_key'] = ''
            elif 'api_key' in oa_p and str(oa_p['api_key']).strip():
                cur['openai_compat']['api_key'] = str(oa_p['api_key']).strip()

        _write_json_atomic(self.config_file, cur)
        return self.public_view(cur)
