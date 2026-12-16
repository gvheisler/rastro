import json
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from rastro.llm.base import Completion, LLMError, Message, ReplayCache, ToolCall

RETRY_STATUS = frozenset({429, 502, 503})
# Timeouts are left out: the server may still be generating, and billing, the reply.
RETRY_ERRORS = (httpx.NetworkError, httpx.RemoteProtocolError, httpx.ConnectTimeout)
MAX_RETRY_WAIT_S = 20.0


class OpenAICompatibleClient:
    """Chat client for any server that speaks /v1/chat/completions (Ollama, vLLM, ...).

    The reasoning blocks OpenRouter returns with a tool call are kept and sent back with it:
    some models (Gemini) reject the next request of the turn without them.
    """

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
        max_retries: int = 0,
        cache_prompt: bool = False,
        sleep: Callable[[float], None] = time.sleep,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model = model
        self._max_tokens = max_tokens
        self._base_url = base_url.rstrip("/")
        self._extra_body = extra_body or {}
        self._temperature = temperature
        self._max_retries = max_retries
        self._cache_prompt = cache_prompt
        self._sleep = sleep
        self._reasoning = ReplayCache()
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(timeout=timeout, headers=headers, transport=transport)

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> Completion:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [self._with_cache_mark(self._with_reasoning(m)) for m in messages],
            **self._extra_body,
        }
        if self._temperature is not None:
            body.setdefault("temperature", self._temperature)
        if self._max_tokens is not None:
            body.setdefault("max_tokens", self._max_tokens)
        if tools:
            body["tools"] = list(tools)
        response = self._post(body)
        if response.status_code == 401:
            # The body is left out: OpenAI's repeats part of the key.
            raise LLMError(f"Model server returned 401: API key rejected by {self._base_url}", 401)
        if response.status_code >= 400:
            raise LLMError(
                f"Model server returned {response.status_code}: {response.text[:300]}",
                response.status_code,
            )

        try:
            data = response.json()
            message = data["choices"][0]["message"]
            usage = data.get("usage") or {}
            tool_calls = tuple(_tool_call(raw) for raw in message.get("tool_calls") or [])
            self._remember(tool_calls, message.get("reasoning_details"))
            return Completion(
                text=message.get("content") or "",
                tool_calls=tool_calls,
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

    def _with_cache_mark(self, message: Message) -> Message:
        """Marks the system prompt for the provider's prompt cache. Anthropic models behind
        OpenRouter cache only what carries `cache_control`; without it every call pays for the
        whole prompt."""
        if not (self._cache_prompt and message["role"] == "system"):
            return message
        text = message["content"]
        block = {"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}
        return {**message, "content": [block]}

    def _post(self, body: dict[str, Any]) -> httpx.Response:
        """Send the request, again after a transient failure, at most max_retries times."""
        attempt = 0
        while True:
            retry_after = None
            try:
                response = self._http.post(f"{self._base_url}/chat/completions", json=body)
            except httpx.HTTPError as error:
                if attempt >= self._max_retries or not isinstance(error, RETRY_ERRORS):
                    raise LLMError(
                        f"Could not reach the model server at {self._base_url}: {error}"
                    ) from error
            else:
                if attempt >= self._max_retries or response.status_code not in RETRY_STATUS:
                    return response
                retry_after = _retry_after(response)
            wait = 0.5 * 2**attempt if retry_after is None else retry_after
            self._sleep(min(wait, MAX_RETRY_WAIT_S))
            attempt += 1

    def _remember(self, tool_calls: Sequence[ToolCall], reasoning: Any) -> None:
        if not tool_calls or not reasoning:
            return
        key = [(call.id, call.name, json.dumps(call.arguments)) for call in tool_calls]
        self._reasoning.put(tuple(part for call in key for part in call), reasoning)

    def _with_reasoning(self, message: Message) -> Message:
        key = tuple(
            part
            for call in message.get("tool_calls") or []
            for part in (call["id"], call["function"]["name"], call["function"]["arguments"])
        )
        reasoning = self._reasoning.get(key)
        return {**message, "reasoning_details": reasoning} if reasoning else message


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds the server asked to wait; the header holds a number or an HTTP date."""
    value = response.headers.get("retry-after", "").strip()
    if value.isdecimal():
        return float(value)
    try:
        moment = parsedate_to_datetime(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return max((moment - datetime.now(UTC)).total_seconds(), 0.0)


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
