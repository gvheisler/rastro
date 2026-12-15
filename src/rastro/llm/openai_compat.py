import json
import uuid
from collections.abc import Sequence
from typing import Any

import httpx

from rastro.llm.base import Completion, LLMError, Message, ToolCall


class OpenAICompatibleClient:
    """Chat client for any server that speaks /v1/chat/completions (Ollama, vLLM, ...)."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str | None = None,
        extra_body: dict[str, Any] | None = None,
        temperature: float | None = 0,
        timeout: float = 300,
        max_tokens: int | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model = model
        self._max_tokens = max_tokens
        self._base_url = base_url.rstrip("/")
        self._extra_body = extra_body or {}
        self._temperature = temperature
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(timeout=timeout, headers=headers, transport=transport)

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> Completion:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            **self._extra_body,
        }
        if self._temperature is not None:
            body.setdefault("temperature", self._temperature)
        if self._max_tokens is not None:
            body.setdefault("max_tokens", self._max_tokens)
        if tools:
            body["tools"] = list(tools)
        try:
            response = self._http.post(f"{self._base_url}/chat/completions", json=body)
        except httpx.HTTPError as error:
            raise LLMError(
                f"Could not reach the model server at {self._base_url}: {error}"
            ) from error
        if response.status_code >= 400:
            raise LLMError(f"Model server returned {response.status_code}: {response.text[:300]}")

        try:
            data = response.json()
            message = data["choices"][0]["message"]
            usage = data.get("usage") or {}
            return Completion(
                text=message.get("content") or "",
                tool_calls=tuple(_tool_call(raw) for raw in message.get("tool_calls") or []),
                input_tokens=usage.get("prompt_tokens") or 0,
                output_tokens=usage.get("completion_tokens") or 0,
                cached_input_tokens=(usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                or 0,
                cost_usd=_cost(usage.get("cost")),
            )
        except (ValueError, LookupError, TypeError, AttributeError) as error:
            raise LLMError(
                f"Model server sent an unexpected reply: {response.text[:300]}"
            ) from error


def _tool_call(raw: dict[str, Any]) -> ToolCall:
    function = raw["function"]
    arguments, error = function.get("arguments") or {}, None
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("not an object")
        except ValueError:
            arguments, error = {}, "The arguments were not valid JSON."
    return ToolCall(
        raw.get("id") or f"call_{uuid.uuid4().hex[:8]}", function["name"], arguments, error
    )


def _cost(value: Any) -> float | None:
    """The cost OpenRouter reports in usage.cost; other servers send none."""
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None
