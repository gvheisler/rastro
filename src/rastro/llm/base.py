"""What every model client shares: the call interface and the reply it returns."""

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

Message = dict[str, Any]


class LLMError(RuntimeError):
    """The model server could not produce a reply."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    error: str | None = None


@dataclass(frozen=True)
class Completion:
    text: str
    tool_calls: tuple[ToolCall, ...]
    input_tokens: int
    output_tokens: int
    # Part of input_tokens served from the provider's prompt cache (billed cheaper).
    cached_input_tokens: int = 0
    # Cost the provider itself reported for this call (OpenRouter does), in USD.
    cost_usd: float | None = None


class ReplayCache:
    """The last replies in a provider's own format, to be sent back as they came.

    One client serves every chat session, so access is locked, and keys must identify the
    reply by its content as well: providers do not promise unique tool-call ids.
    """

    def __init__(self, limit: int = 64) -> None:
        self._limit = limit
        self._items: dict[tuple[str, ...], Any] = {}
        self._lock = threading.Lock()

    def put(self, key: tuple[str, ...], value: Any) -> None:
        with self._lock:
            self._items[key] = value
            while len(self._items) > self._limit:
                del self._items[next(iter(self._items))]

    def get(self, key: tuple[str, ...]) -> Any:
        with self._lock:
            return self._items.get(key)


class LLMClient(Protocol):
    """One chat model behind one provider. Messages and tools use the OpenAI chat format."""

    model: str

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> Completion:
        """One chat turn."""
        ...
