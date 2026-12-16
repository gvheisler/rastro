"""A wrapper that measures every call a client makes, without the client knowing."""

import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from rastro.llm.base import Completion, LLMClient, LLMError, Message, Served
from rastro.llm.catalog import ModelSpec
from rastro.redact import redact


@dataclass(frozen=True)
class LLMCall:
    latency_s: float
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cost_usd: float | None = None
    tool_calls: int = 0
    error: str | None = None
    # Set when a fallback model answered instead of the one asked for.
    served: Served | None = None


class MeteredLLM:
    """Decorator over any LLMClient: times each call and prices it with the model's spec.

    The cost the provider reports wins over the catalog price. Without a spec (a client
    built outside the catalog) the cost stays unknown, not zero.
    """

    def __init__(self, inner: LLMClient, spec: ModelSpec | None = None) -> None:
        self.inner = inner
        self.model = inner.model
        self.spec = spec
        self.calls: list[LLMCall] = []

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> Completion:
        started = time.perf_counter()
        try:
            completion = self.inner.complete(messages, tools)
        except LLMError as error:
            self.calls.append(
                LLMCall(
                    _since(started), error=(redact(str(error)) or "")[:200], served=error.served
                )
            )
            raise
        cost = completion.cost_usd
        if cost is None and self.spec is not None:
            cost = self.spec.cost(
                completion.input_tokens, completion.output_tokens, completion.cached_input_tokens
            )
        self.calls.append(
            LLMCall(
                _since(started),
                completion.input_tokens,
                completion.output_tokens,
                completion.cached_input_tokens,
                cost,
                len(completion.tool_calls),
                served=completion.served,
            )
        )
        return completion

    @property
    def cost_usd(self) -> float | None:
        """Total cost of the calls so far; None when any of them has no known price."""
        costs = [call.cost_usd for call in self.calls if call.error is None]
        if any(cost is None for cost in costs):
            return None
        return round(sum(costs), 6)  # type: ignore[arg-type]


def _since(started: float) -> float:
    return round(time.perf_counter() - started, 3)
