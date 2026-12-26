"""Adapter routing and lifecycle management for WeaveDesk Harness."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import threading
from typing import Any

from .adapters.cli import AntigravityCLIAdapter, CodexCLIAdapter, DSHCLIAdapter
from .adapters.ollama import OllamaAdapter
from .adapters.openai_compat import OpenAICompatAdapter
from .config import HarnessConfigStore
from .protocol import HarnessError, RunRequest, RunResult

EXECUTABLE_AGENTS = {'Ollama', 'OpenAI-API', 'Codex', 'DSH', 'Antigravity'}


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

    def _build_cli(self, cli_key: str, cfg: dict[str, Any]):
        entry = cfg['cli'][cli_key]
        cls_map = {
            'codex': CodexCLIAdapter,
            'dsh': DSHCLIAdapter,
            'antigravity': AntigravityCLIAdapter,
        }
        cls = cls_map[cli_key]
        return cls(
            command=entry.get('command', ''),
            args=entry.get('args') or [],
            timeout=entry.get('timeout', 180),
            pass_prompt_via_stdin=entry.get('pass_prompt_via_stdin', True),
            profile=entry.get('profile', ''),
        )

    def cli_statuses(self) -> dict[str, dict[str, Any]]:
        cfg = self.config_store.load()
        return {
            'Codex': self._build_cli('codex', cfg).health_check(),
            'DSH': self._build_cli('dsh', cfg).health_check(),
            'Antigravity': self._build_cli('antigravity', cfg).health_check(),
        }

    @staticmethod
    def _cli_key(provider: str) -> str:
        key = (provider or '').strip().lower()
        if key in ('codex', 'codex_cli'):
            return 'codex'
        if key in ('dsh', 'dsh_cli'):
            return 'dsh'
        if key in ('antigravity', 'antigravity_cli', 'agy'):
            return 'antigravity'
        return ''

    def test_connection(
        self,
        provider: str,
        *,
        live: bool = False,
        model: str = '',
        reasoning_effort: str = '',
        workspace_root: str = '',
        timeout: float | None = None,
    ) -> dict[str, Any]:
        cfg = self.config_store.load()
        key = (provider or '').strip().lower()
        if key in ('ollama',):
            return self._build_ollama(cfg).health_check()
        if key in ('openai_compat', 'openai-api', 'openai', 'api'):
            return self._build_openai_compat(cfg).health_check()
        cli_key = self._cli_key(provider)
        if cli_key:
            adapter = self._build_cli(cli_key, cfg)
            if live:
                return adapter.self_check(
                    model=model,
                    reasoning_effort=reasoning_effort,
                    workspace_root=workspace_root,
                    timeout=timeout,
                )
            return adapter.health_check()
        raise HarnessError(f'未知的适配器探测目标：{provider}', code='invalid_provider')

    def self_check(
        self,
        provider: str,
        *,
        model: str = '',
        reasoning_effort: str = '',
        workspace_root: str = '',
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Run a real one-turn CLI self check (reads a random workspace nonce)."""
        return self.test_connection(
            provider,
            live=True,
            model=model,
            reasoning_effort=reasoning_effort,
            workspace_root=workspace_root,
            timeout=timeout,
        )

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
        if agent == 'Codex':
            return self._build_cli('codex', cfg).run(req)
        if agent == 'DSH':
            return self._build_cli('dsh', cfg).run(req)
        if agent == 'Antigravity':
            return self._build_cli('antigravity', cfg).run(req)

        raise HarnessError(f'未知的 Agent：{agent}', code='unsupported_agent')

    def run_stream(
        self,
        req: RunRequest,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[dict[str, Any]]:
        prompt = (req.prompt or '').strip()
        if not prompt:
            raise HarnessError('提问内容不能为空', code='empty_prompt')

        agent = (req.agent or '').strip()
        cfg = self.config_store.load()

        if agent == 'Ollama':
            return self._build_ollama(cfg).run_stream(req, cancel_event=cancel_event)
        if agent == 'OpenAI-API':
            return self._build_openai_compat(cfg).run_stream(req, cancel_event=cancel_event)
        if agent == 'Codex':
            return self._build_cli('codex', cfg).run_stream(req, cancel_event=cancel_event)
        if agent == 'DSH':
            return self._build_cli('dsh', cfg).run_stream(req, cancel_event=cancel_event)
        if agent == 'Antigravity':
            return self._build_cli('antigravity', cfg).run_stream(req, cancel_event=cancel_event)

        raise HarnessError(f'未知的 Agent：{agent}', code='unsupported_agent')
