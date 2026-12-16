import json

import httpx
import pytest

from rastro.llm import LLMError, OpenAICompatibleClient, ToolCall
from rastro.llm.openai_compat import MAX_RETRY_WAIT_S

TOOLS = [{"type": "function", "function": {"name": "run_sql", "parameters": {"type": "object"}}}]
MESSAGES = [{"role": "user", "content": "oi"}]


def client_for(handler, **kwargs) -> OpenAICompatibleClient:
    return OpenAICompatibleClient(
        "http://llm.test/v1", "modelo", transport=httpx.MockTransport(handler), **kwargs
    )


def reply(message: dict, usage: dict | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": message}],
            "usage": usage or {"prompt_tokens": 11, "completion_tokens": 7},
        },
    )


def test_request_carries_model_messages_tools_and_deterministic_sampling():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return reply({"role": "assistant", "content": "ola"})

    client_for(handler).complete(MESSAGES, TOOLS)
    assert seen["url"] == "http://llm.test/v1/chat/completions"
    assert seen["body"]["model"] == "modelo"
    assert seen["body"]["messages"] == MESSAGES
    assert seen["body"]["tools"] == TOOLS
    assert seen["body"]["temperature"] == 0


def test_tools_are_omitted_when_there_are_none():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return reply({"role": "assistant", "content": "ola"})

    client_for(handler).complete(MESSAGES, [])
    assert "tools" not in seen["body"]


def test_extra_body_and_api_key_are_sent():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return reply({"role": "assistant", "content": "ola"})

    client_for(handler, extra_body={"reasoning_effort": "none"}, api_key="k").complete(
        MESSAGES, TOOLS
    )
    assert seen["body"]["reasoning_effort"] == "none"
    assert seen["auth"] == "Bearer k"


def test_text_reply_and_usage_are_parsed():
    completion = client_for(lambda r: reply({"role": "assistant", "content": "Resposta"})).complete(
        MESSAGES, TOOLS
    )
    assert completion.text == "Resposta"
    assert completion.tool_calls == ()
    assert (completion.input_tokens, completion.output_tokens) == (11, 7)


def test_tool_calls_are_parsed_with_json_arguments():
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "run_sql", "arguments": '{"sql": "select 1"}'},
            }
        ],
    }
    completion = client_for(lambda r: reply(message)).complete(MESSAGES, TOOLS)
    assert completion.text == ""
    assert completion.tool_calls == (ToolCall("c1", "run_sql", {"sql": "select 1"}),)


def test_arguments_that_are_already_objects_are_accepted():
    message = {
        "role": "assistant",
        "tool_calls": [{"id": "c1", "function": {"name": "run_sql", "arguments": {"sql": "x"}}}],
    }
    call = client_for(lambda r: reply(message)).complete(MESSAGES, TOOLS).tool_calls[0]
    assert call.arguments == {"sql": "x"}


def test_invalid_json_arguments_are_reported_instead_of_raised():
    message = {
        "role": "assistant",
        "tool_calls": [{"id": "c1", "function": {"name": "run_sql", "arguments": "{sql: oops"}}],
    }
    call = client_for(lambda r: reply(message)).complete(MESSAGES, TOOLS).tool_calls[0]
    assert call.arguments == {}
    assert call.error and "JSON" in call.error


def test_missing_tool_call_id_gets_a_generated_one():
    message = {
        "role": "assistant",
        "tool_calls": [{"function": {"name": "run_sql", "arguments": "{}"}}],
    }
    call = client_for(lambda r: reply(message)).complete(MESSAGES, TOOLS).tool_calls[0]
    assert call.id


def test_http_errors_become_llm_errors_with_the_server_message():
    client = client_for(lambda r: httpx.Response(500, text="model not found"))
    with pytest.raises(LLMError, match="500.*model not found"):
        client.complete(MESSAGES, TOOLS)


def test_unreachable_server_becomes_an_llm_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(LLMError, match="http://llm.test/v1"):
        client_for(handler).complete(MESSAGES, TOOLS)


def test_temperature_can_be_left_out():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return reply({"role": "assistant", "content": "ola"})

    client_for(handler, temperature=None).complete(MESSAGES, TOOLS)
    assert "temperature" not in seen["body"]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>gateway</html>"),
        httpx.Response(200, json={"error": "overloaded"}),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json=["nope"]),
    ],
)
def test_unexpected_reply_bodies_become_llm_errors(response):
    with pytest.raises(LLMError, match="unexpected reply"):
        client_for(lambda r: response).complete(MESSAGES, TOOLS)


def test_build_llm_uses_the_settings(monkeypatch):
    from rastro.config import Settings
    from rastro.llm import build_llm

    monkeypatch.setenv("POSTGRES_PASSWORD", "x")
    monkeypatch.setenv("READONLY_PASSWORD", "y")
    monkeypatch.setenv("LLM_MODEL", "outro-modelo")
    client = build_llm(Settings(_env_file=None))
    assert isinstance(client, OpenAICompatibleClient)
    assert client.model == "outro-modelo"


def test_transient_failures_are_retried_up_to_the_limit():
    responses = [httpx.Response(503), httpx.Response(429, headers={"Retry-After": "3"})]
    waits = []

    def handler(request: httpx.Request) -> httpx.Response:
        return responses.pop(0) if responses else reply({"role": "assistant", "content": "ola"})

    client = client_for(handler, max_retries=2, sleep=waits.append)
    assert client.complete(MESSAGES, TOOLS).text == "ola"
    assert waits == [0.5, 3.0]


def test_the_wait_the_server_asks_for_is_capped():
    waits = []
    client = client_for(
        lambda r: httpx.Response(429, text="slow down", headers={"Retry-After": "86400"}),
        max_retries=1,
        sleep=waits.append,
    )
    with pytest.raises(LLMError, match="429.*slow down"):
        client.complete(MESSAGES, TOOLS)
    assert waits == [MAX_RETRY_WAIT_S]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),
        ("Wed, 21 Oct 2015 07:28:00", 0.0),
        ("soon", 0.5),
        ("-1", 0.5),
    ],
)
def test_retry_after_may_be_a_date_or_nonsense(header, expected):
    waits = []
    client = client_for(
        lambda r: httpx.Response(503, headers={"Retry-After": header}),
        max_retries=1,
        sleep=waits.append,
    )
    with pytest.raises(LLMError, match="503"):
        client.complete(MESSAGES, TOOLS)
    assert waits == [expected]


def failures(error_or_status, **kwargs) -> int:
    """How many requests a client makes to a server that always fails this way."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if isinstance(error_or_status, Exception):
            raise error_or_status
        return httpx.Response(error_or_status)

    with pytest.raises(LLMError):
        client_for(handler, sleep=lambda _: None, **kwargs).complete(MESSAGES, TOOLS)
    return len(seen)


def test_only_transient_failures_are_retried():
    assert failures(httpx.ConnectError("refused"), max_retries=2) == 3
    assert failures(502, max_retries=2) == 3
    assert failures(400, max_retries=2) == 1
    assert failures(500, max_retries=2) == 1
    assert failures(httpx.ReadTimeout("slow"), max_retries=2) == 1
    assert failures(503) == 1


def test_a_rejected_key_is_reported_without_the_server_text():
    client = client_for(lambda r: httpx.Response(401, text="Incorrect API key: sk-ab***yz"))
    with pytest.raises(LLMError, match="401") as error:
        client.complete(MESSAGES, TOOLS)
    assert "sk-" not in str(error.value)


def test_cached_tokens_and_reported_cost_are_read():
    usage = {
        "prompt_tokens": 1000,
        "completion_tokens": 20,
        "prompt_tokens_details": {"cached_tokens": 900, "cache_write_tokens": 0},
        "cost": 0.0012,
    }
    completion = client_for(lambda r: reply({"content": "ola"}, usage)).complete(MESSAGES, TOOLS)
    assert (completion.input_tokens, completion.cached_input_tokens) == (1000, 900)
    assert completion.cost_usd == 0.0012


def test_reasoning_blocks_go_back_with_their_tool_call():
    details = [{"type": "reasoning.encrypted", "data": "abc", "index": 0}]
    raw_call = {"id": "c1", "function": {"name": "run_sql", "arguments": "{}"}}
    replies = [
        reply({"content": "", "tool_calls": [raw_call], "reasoning_details": details}),
        reply({"content": "pronto"}),
    ]
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return replies.pop(0)

    client = client_for(handler)
    client.complete(MESSAGES, TOOLS)
    other = {"role": "assistant", "content": "", "tool_calls": [{**raw_call, "id": "c0"}]}
    turn = {"role": "assistant", "content": "", "tool_calls": [raw_call]}
    client.complete([*MESSAGES, other, turn], TOOLS)
    assert bodies[1]["messages"] == [*MESSAGES, other, {**turn, "reasoning_details": details}]
    assert "reasoning_details" not in turn


def test_the_system_prompt_is_marked_for_the_provider_cache_only_when_asked():
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content)["messages"])
        return reply({"role": "assistant", "content": "ola"})

    messages = [{"role": "system", "content": "regras"}, *MESSAGES]
    client_for(handler).complete(messages, TOOLS)
    client_for(handler, cache_prompt=True).complete(messages, TOOLS)
    assert sent[0] == messages
    block = {"type": "text", "text": "regras", "cache_control": {"type": "ephemeral"}}
    assert sent[1] == [{"role": "system", "content": [block]}, *MESSAGES]
