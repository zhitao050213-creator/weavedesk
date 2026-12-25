"""Adapter implementations for WeaveDesk Harness."""
from .base import BaseAdapter
from .ollama import OllamaAdapter
from .openai_compat import OpenAICompatAdapter

__all__ = ['BaseAdapter', 'OllamaAdapter', 'OpenAICompatAdapter']
