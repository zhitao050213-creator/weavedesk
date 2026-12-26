"""Adapter routing and lifecycle management for WeaveDesk Harness."""
from __future__ import annotations

import atexit
from collections.abc import Iterator
from pathlib import Path
import threading
from typing import Any

from .adapters.acp import ACPPermissionBroker, AntigravityACPClient, supports_acp
from .adapters.cli import (
    AiderCLIAdapter,
    AntigravityCLIAdapter,
    ClaudeCodeCLIAdapter,
    CodexCLIAdapter,
    CustomCLIAdapter,
    DSHCLIAdapter,
    GeminiCLIAdapter,
    OpenCodeCLIAdapter,
)
from .adapters.ollama import OllamaAdapter
from .adapters.openai_compat import OpenAICompatAdapter
from .config import HarnessConfigStore
from .protocol import HarnessError, RunRequest, RunResult

EXECUTABLE_AGENTS = {
    'Ollama',
    'OpenAI-API',
    'Codex',
    'DSH',
    'Antigravity',
    'Claude-Code',
    'Gemini-CLI',
    'OpenCode',
    'Aider',
    'Custom-CLI',
}

CLI_AGENT_KEY_MAP = {
    'Codex': 'codex',
    'DSH': 'dsh',
    'Antigravity': 'antigravity',
    'Claude-Code': 'claude',
    'Gemini-CLI': 'gemini',
    'OpenCode': 'opencode',
    'Aider': 'aider',
    'Custom-CLI': 'custom',
}


class HarnessManager:
    """Routes execution requests to the configured adapter while keeping app/ decoupled."""

    def __init__(self, data_dir: Path):
        self.config_store = HarnessConfigStore(data_dir)
        self.permission_broker = ACPPermissionBroker()
        self._acp_client = AntigravityACPClient(self.permission_broker)
        atexit.register(self._acp_client.close_all)

    def resolve_permission(self, request_id: str, option_id: str) -> dict[str, Any]:
        return self.permission_broker.resolve(request_id, option_id)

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
            'claude': ClaudeCodeCLIAdapter,
            'gemini': GeminiCLIAdapter,
            'opencode': OpenCodeCLIAdapter,
            'aider': AiderCLIAdapter,
            'custom': CustomCLIAdapter,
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
            agent_id: self._build_cli(cli_key, cfg).health_check()
            for agent_id, cli_key in CLI_AGENT_KEY_MAP.items()
        }

    @staticmethod
    def _cli_key(provider: str) -> str:
        key = (provider or '').strip().lower()
        aliases = {
            'codex': 'codex',
            'codex_cli': 'codex',
            'dsh': 'dsh',
            'dsh_cli': 'dsh',
            'deepseek-harness': 'dsh',
            'antigravity': 'antigravity',
            'antigravity_cli': 'antigravity',
            'agy': 'antigravity',
            'claude': 'claude',
            'claude-code': 'claude',
            'claude_code': 'claude',
            'claude_cli': 'claude',
            'gemini': 'gemini',
            'gemini-cli': 'gemini',
            'gemini_cli': 'gemini',
            'opencode': 'opencode',
            'opencode_cli': 'opencode',
            'aider': 'aider',
            'aider_cli': 'aider',
            'custom': 'custom',
            'custom-cli': 'custom',
            'custom_cli': 'custom',
        }
        return aliases.get(key, '')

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
        cli_key = CLI_AGENT_KEY_MAP.get(agent)
        if cli_key:
            return self._build_cli(cli_key, cfg).run(req)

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
        if agent == 'Antigravity':
            adapter = self._build_cli('antigravity', cfg)
            # Prefer bidirectional ACP stdio bridge when running the real agy binary (no custom args).
            entry = cfg['cli'].get('antigravity') or {}
            exe = adapter.resolve_executable()
            if exe and not (entry.get('args') or []) and supports_acp(exe):
                return self._acp_client.run_stream(
                    exe,
                    req,
                    timeout=max(float(entry.get('timeout') or 180), 300.0),
                    cancel_event=cancel_event,
                    approval_policy=str(entry.get('approval_policy') or 'auto_read'),
                )
            return adapter.run_stream(req, cancel_event=cancel_event)
        cli_key = CLI_AGENT_KEY_MAP.get(agent)
        if cli_key:
            return self._build_cli(cli_key, cfg).run_stream(req, cancel_event=cancel_event)

        raise HarnessError(f'未知的 Agent：{agent}', code='unsupported_agent')
