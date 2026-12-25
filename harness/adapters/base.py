"""Abstract base class for Harness execution adapters."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..protocol import RunRequest, RunResult


class BaseAdapter(ABC):
    provider_id: str = ''

    @abstractmethod
    def run(self, req: RunRequest) -> RunResult:
        """Execute a single chat turn and return a structured RunResult."""

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        """Probe adapter readiness without exposing secrets."""
