"""Adapter implementations for WeaveDesk Harness."""
from .base import BaseAdapter
from .cli import AntigravityCLIAdapter, CLIAdapter, CodexCLIAdapter, DSHCLIAdapter, discover_cli_binary
from .ollama import OllamaAdapter
from .openai_compat import OpenAICompatAdapter

__all__ = [
    'AntigravityCLIAdapter',
    'BaseAdapter',
    'CLIAdapter',
    'CodexCLIAdapter',
    'DSHCLIAdapter',
    'OllamaAdapter',
    'OpenAICompatAdapter',
    'discover_cli_binary',
]
