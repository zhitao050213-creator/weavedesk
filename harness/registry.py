"""Adapter routing and lifecycle management for WeaveDesk Harness."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .adapters.ollama import OllamaAdapter
from .adapters.openai_compat import OpenAICompatAdapter
from .config import HarnessConfigStore
from .protocol import HarnessError, RunRequest, RunResult

EXECUTABLE_AGENTS = {'Ollama', 'OpenAI-API'}
CLI_AGENTS = {'Antigravity', 'Codex', 'DSH'}


class HarnessManager:
    """Routes execution requests to the configured adapter while keeping app/ decoupled."""

    def __init__(self, data_dir: Path):
        self.config_store = HarnessConfigStore(data_dir)

    def get_public_config(self) -> dict[str, Any]:
        return self.config_store.public_view()

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        return self.config_store.update(patch)

    def _build_ollama(self, cfg: dict[str, Any]) -> OllamaAdapter:
        ol = cfg['ollama']
        return OllamaAdapter(
            base_url=ol['base_url'],
            default_model=ol['default_model'],
            timeout=ol['timeout'],
        )

    def _build_openai_compat(self, cfg: dict[str, Any]) -> OpenAICompatAdapter:
        oa = cfg['openai_compat']
        api_key, _ = self.config_store.resolve_openai_api_key(cfg)
        return OpenAICompatAdapter(
            base_url=oa['base_url'],
            api_key=api_key,
            default_model=oa['default_model'],
            timeout=oa['timeout'],
        )

    def test_connection(self, provider: str) -> dict[str, Any]:
        cfg = self.config_store.load()
        key = (provider or '').strip().lower()
        if key in ('ollama',):
            return self._build_ollama(cfg).health_check()
        if key in ('openai_compat', 'openai-api', 'openai', 'api'):
            return self._build_openai_compat(cfg).health_check()
        raise HarnessError(f'未知的适配器探测目标：{provider}', code='invalid_provider')

    def run(self, req: RunRequest) -> RunResult:
        prompt = (req.prompt or '').strip()
        if not prompt:
            raise HarnessError('提问内容不能为空', code='empty_prompt')

        agent = (req.agent or '').strip()
        cfg = self.config_store.load()

        if agent == 'Ollama':
            return self._build_ollama(cfg).run(req)

        if agent == 'OpenAI-API':
            return self._build_openai_compat(cfg).run(req)

        if agent in CLI_AGENTS:
            raise HarnessError(
                f'「{agent}」CLI 执行适配器尚未接入（属于第 3 步）。'
                '当前请在下方切换为「Ollama 本地」或「OpenAI 兼容 API」直接对话，或点击「预览记忆召回」。',
                code='unsupported_agent',
            )

        raise HarnessError(f'未知的 Agent：{agent}', code='unsupported_agent')
