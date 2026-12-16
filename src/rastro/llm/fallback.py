"""A client that answers with a reserve model when the preferred one is out of service."""

import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from rastro.llm.base import Completion, LLMClient, LLMError, Message, Served
from rastro.redact import redact

if TYPE_CHECKING:
    from rastro.llm.catalog import ModelSpec

log = logging.getLogger(__name__)

# Statuses that mean the request itself is wrong: the reserve would refuse it too. Anthropic
# also answers 400 when the account has no credit left, which the reserve can cover.
REQUEST_FAULTS = frozenset({400, 413, 422})
OUT_OF_CREDIT = re.compile(r"credit|billing|balance|quota|payment", re.IGNORECASE)
COOLDOWN_S = 60.0


def should_fall_back(error: LLMError) -> bool:
    """Whether another provider could answer where this one failed: it was unreachable, down
    or overloaded, rate limited, refused the key or had no credit; not when the request was
    malformed (a blank message, a body too large)."""
    if error.status in REQUEST_FAULTS:
        return OUT_OF_CREDIT.search(str(error)) is not None
    return True


class FallbackClient:
    """Asks `primary` first; on a failure the reserve can cover, asks `reserve` instead and
    leaves `primary` alone for `cooldown_s`, so each call does not wait for it to fail again.

    `primary` is None when its provider is not configured here: the reserve answers always.
    One client serves every chat session, so the cooldown is locked.
    """

    def __init__(
        self,
        primary: LLMClient | None,
        reserve: LLMClient,
        reserve_spec: "ModelSpec",
        *,
        model: str,
        cooldown_s: float = COOLDOWN_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.model = model
        self._primary = primary
        self._reserve = reserve
        self._spec = reserve_spec
        self._cooldown_s = cooldown_s
        self._clock = clock
        self._resting_until = 0.0
        self._lock = threading.Lock()

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> Completion:
        if self._primary is not None and not self._resting():
            try:
                return self._primary.complete(messages, tools)
            except LLMError as error:
                if not should_fall_back(error):
                    raise
                self._rest(error)
        spec = self._spec
        served = Served(spec.id, spec.provider, spec.model)
        try:
            completion = self._reserve.complete(messages, tools)
        except LLMError as error:
            error.served = served
            raise
        cost = completion.cost_usd
        if cost is None:
            cost = spec.cost(
                completion.input_tokens, completion.output_tokens, completion.cached_input_tokens
            )
        return replace(completion, served=served, cost_usd=cost)

    def _resting(self) -> bool:
        with self._lock:
            return self._clock() < self._resting_until

    def _rest(self, error: LLMError) -> None:
        with self._lock:
            self._resting_until = self._clock() + self._cooldown_s
        log.warning(
            "%s failed (status %s); using %s for %.0f s: %s",
            self.model,
            error.status,
            self._spec.id,
            self._cooldown_s,
            (redact(str(error)) or "")[:200],
        )
