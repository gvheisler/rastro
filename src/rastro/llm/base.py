"""What every model client shares: the call interface and the reply it returns."""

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


class LLMClient(Protocol):
    """One chat model behind one provider. Messages and tools use the OpenAI chat format."""

    model: str

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> Completion:
        """One chat turn."""
        ...
