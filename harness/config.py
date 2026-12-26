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
        'label': 'OpenRouter（聚合多模型）',
        'base_url': 'https://openrouter.ai/api/v1',
        'default_model': 'openai/gpt-4o-mini',
        'models': ['openai/gpt-4o-mini', 'anthropic/claude-sonnet-4', 'deepseek/deepseek-chat'],
        'env_keys': ['OPENROUTER_API_KEY', 'WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
    'moonshot': {
        'label': 'Kimi / Moonshot API',
        'base_url': 'https://api.moonshot.cn/v1',
        'default_model': 'moonshot-v1-32k',
        'models': ['moonshot-v1-32k', 'moonshot-v1-128k', 'kimi-k2-0711-preview'],
        'env_keys': ['MOONSHOT_API_KEY', 'KIMI_API_KEY', 'WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
    'zhipu': {
        'label': '智谱 GLM 官方 API',
        'base_url': 'https://open.bigmodel.cn/api/paas/v4',
        'default_model': 'glm-4-plus',
        'models': ['glm-4-plus', 'glm-4-flash', 'glm-z1-air'],
        'env_keys': ['ZHIPU_API_KEY', 'BIGMODEL_API_KEY', 'WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
    'qwen': {
        'label': '通义千问 / 阿里云百炼',
        'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        'default_model': 'qwen-plus',
        'models': ['qwen-plus', 'qwen-max', 'qwen-turbo', 'qwq-plus'],
        'env_keys': ['DASHSCOPE_API_KEY', 'QWEN_API_KEY', 'WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
    'siliconflow': {
        'label': '硅基流动 SiliconFlow',
        'base_url': 'https://api.siliconflow.cn/v1',
        'default_model': 'deepseek-ai/DeepSeek-V3',
        'models': ['deepseek-ai/DeepSeek-V3', 'deepseek-ai/DeepSeek-R1', 'Qwen/Qwen2.5-72B-Instruct'],
        'env_keys': ['SILICONFLOW_API_KEY', 'WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
    'custom': {
        'label': '自定义 OpenAI 兼容服务（LM Studio / vLLM / One-API 等）',
        'base_url': 'http://127.0.0.1:8000/v1',
        'default_model': 'gpt-4o-mini',
        'models': ['gpt-4o-mini'],
        'env_keys': ['WEAVEDESK_API_KEY', 'OPENAI_API_KEY'],
    },
}

DSH_HEADLESS_PROFILE = 'headless'
VALID_APPROVAL_POLICIES = ('auto_read', 'manual', 'auto_all')
DEFAULT_APPROVAL_POLICY = 'auto_read'


def normalize_approval_policy(value: Any) -> str:
    val = str(value or '').strip().lower()
    return val if val in VALID_APPROVAL_POLICIES else DEFAULT_APPROVAL_POLICY


def normalize_dsh_profile(value: Any) -> str:
    """DSH CLI cannot boot the Electron-owned ``desktop`` profile.

    Old local configs defaulted to ``desktop``; treat that legacy value (and a
    blank one) as the shipped non-interactive ``headless`` profile. Any other
    explicitly named profile is preserved for advanced users.
    """
    profile = str(value or '').strip()
    if not profile or profile.lower() == 'desktop':
        return DSH_HEADLESS_PROFILE
    return profile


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
    'cli': {
        'codex': {
            'command': '',
            'args': [],
            'timeout': 180,
            'pass_prompt_via_stdin': True,
        },
        'dsh': {
            'command': '',
            'profile': DSH_HEADLESS_PROFILE,
            'args': [],
            'timeout': 180,
            'pass_prompt_via_stdin': True,
        },
        'antigravity': {
            'command': '',
            'args': [],
            'timeout': 180,
            'pass_prompt_via_stdin': True,
            'approval_policy': DEFAULT_APPROVAL_POLICY,
        },
        'claude': {
            'command': '',
            'args': [],
            'timeout': 180,
            'pass_prompt_via_stdin': True,
        },
        'gemini': {
            'command': '',
            'args': [],
            'timeout': 180,
            'pass_prompt_via_stdin': True,
        },
        'opencode': {
            'command': '',
            'args': [],
            'timeout': 180,
            'pass_prompt_via_stdin': True,
        },
        'aider': {
            'command': '',
            'args': [],
            'timeout': 180,
            'pass_prompt_via_stdin': True,
        },
        'custom': {
            'command': '',
            'args': [],
            'timeout': 180,
            'pass_prompt_via_stdin': True,
        },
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
        cli_in = raw.get('cli') if isinstance(raw.get('cli'), dict) else {}

        preset = str(oa_in.get('preset') or DEFAULT_CONFIG['openai_compat']['preset']).strip().lower()
        if preset not in OPENAI_PRESETS:
            preset = 'custom'

        cli_out: dict[str, Any] = {}
        for cli_key, defaults in DEFAULT_CONFIG['cli'].items():
            entry_in = cli_in.get(cli_key) if isinstance(cli_in.get(cli_key), dict) else {}
            raw_args = entry_in.get('args')
            clean_args = [str(x) for x in raw_args if str(x)] if isinstance(raw_args, list) else []
            item = {
                'command': str(entry_in.get('command') or defaults['command']).strip(),
                'args': clean_args,
                'timeout': self._parse_timeout(entry_in.get('timeout'), defaults['timeout']),
                'pass_prompt_via_stdin': bool(entry_in.get('pass_prompt_via_stdin', defaults['pass_prompt_via_stdin'])),
            }
            if 'profile' in defaults:
                raw_profile = entry_in.get('profile') if entry_in.get('profile') is not None else defaults['profile']
                if cli_key == 'dsh':
                    item['profile'] = normalize_dsh_profile(raw_profile)
                else:
                    item['profile'] = str(raw_profile).strip()
            if 'approval_policy' in defaults:
                item['approval_policy'] = normalize_approval_policy(entry_in.get('approval_policy'))
            cli_out[cli_key] = item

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
            'cli': cli_out,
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
            'cli': {k: dict(v) for k, v in cur['cli'].items()},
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

        if isinstance(patch.get('cli'), dict):
            cli_p = patch['cli']
            for cli_key in tuple(DEFAULT_CONFIG['cli'].keys()):
                if not isinstance(cli_p.get(cli_key), dict):
                    continue
                ep = cli_p[cli_key]
                target = cur['cli'][cli_key]
                if 'command' in ep:
                    cmd_str = str(ep['command'] or '').strip()
                    if any(ord(c) < 32 for c in cmd_str):
                        raise HarnessError(f'{cli_key} 命令路径包含非法控制字符', code='invalid_config')
                    target['command'] = cmd_str
                if 'args' in ep:
                    if isinstance(ep['args'], list):
                        target['args'] = [str(x) for x in ep['args'] if str(x)]
                    elif isinstance(ep['args'], str):
                        target['args'] = [x for x in ep['args'].split() if x]
                if 'timeout' in ep:
                    target['timeout'] = self._parse_timeout(ep['timeout'], target['timeout'])
                if 'pass_prompt_via_stdin' in ep:
                    target['pass_prompt_via_stdin'] = bool(ep['pass_prompt_via_stdin'])
                if 'profile' in target and 'profile' in ep:
                    value = str(ep['profile'] or '').strip()
                    target['profile'] = normalize_dsh_profile(value) if cli_key == 'dsh' else value
                if 'approval_policy' in target and 'approval_policy' in ep:
                    target['approval_policy'] = normalize_approval_policy(ep['approval_policy'])

        _write_json_atomic(self.config_file, cur)
        return self.public_view(cur)
