"""Abstract base class for Harness execution adapters."""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Iterator
from typing import Any

from ..protocol import RunRequest, RunResult


class BaseAdapter(ABC):
    provider_id: str = ''

    @abstractmethod
    def run(self, req: RunRequest) -> RunResult:
        """Execute a single chat turn and return a structured RunResult."""

    def run_stream(
        self,
        req: RunRequest,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Default streaming fallback: runs synchronously and yields delta + done."""
        if cancel_event is not None and cancel_event.is_set():
            yield {'type': 'cancelled', 'partial': ''}
            return
        yield {'type': 'status', 'message': f'正在请求 {req.agent or self.provider_id}…'}
        result = self.run(req)
        if cancel_event is not None and cancel_event.is_set():
            yield {'type': 'cancelled', 'partial': result.answer}
            return
        if result.reasoning:
            yield {'type': 'reasoning', 'text': result.reasoning}
        if result.answer:
            yield {'type': 'delta', 'text': result.answer}
        yield {'type': 'done', 'result': result}

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        """Probe adapter readiness without exposing secrets."""
