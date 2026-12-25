"""WeaveDesk Harness Layer — unified multi-agent & model execution adapters.

Zero third-party dependencies (Python 3.9+ standard library only).
"""
from .config import (
    OPENAI_PRESETS,
    HarnessConfigStore,
    mask_api_key,
    validate_http_url,
)
from .protocol import (
    HarnessError,
    RunRequest,
    RunResult,
    UsageStats,
    build_cli_prompt,
    build_messages,
    estimate_tokens,
)
from .registry import HarnessManager

__all__ = [
    'HarnessConfigStore',
    'HarnessError',
    'HarnessManager',
    'OPENAI_PRESETS',
    'RunRequest',
    'RunResult',
    'UsageStats',
    'build_cli_prompt',
    'build_messages',
    'estimate_tokens',
    'mask_api_key',
    'validate_http_url',
]
