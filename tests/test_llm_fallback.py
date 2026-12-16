import pytest

from rastro.llm import Completion, LLMError, ModelSpec
from rastro.llm.fallback import FallbackClient, should_fall_back

RESERVE = ModelSpec(
    "claude-x-or", "openrouter", "anthropic/claude-x", price_in=2.0, price_out=10.0, listed=False
)
ASK = ([{"role": "user", "content": "oi"}], [])


class Fake:
    """Answers or fails as told, one reply per call, and counts the calls."""

    def __init__(self, model, *replies):
        self.model = model
        self.replies = list(replies)
        self.calls = 0

    def complete(self, messages, tools):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def reply(text="ok", **fields):
    return Completion(text, (), 100, 10, **fields)


def client(primary, reserve, clock=None, **options):
    return FallbackClient(
        primary, reserve, RESERVE, model="claude-x", clock=clock or Clock(), **options
    )


def test_the_preferred_provider_answers_while_it_works():
    primary, reserve = Fake("claude-x", reply("a")), Fake("or")
    completion = client(primary, reserve).complete(*ASK)
    assert completion.text == "a" and completion.served is None
    assert reserve.calls == 0


@pytest.mark.parametrize(
    "error",
    [
        LLMError("Claude API returned 529: overloaded", 529),
        LLMError("Claude API returned 500: boom", 500),
        LLMError("Claude API returned 429: slow down", 429),
        LLMError("Claude API returned 401: invalid x-api-key", 401),
        LLMError("Claude API returned 403: forbidden", 403),
        LLMError("Claude API returned 404: model not found", 404),
        LLMError("Claude API returned 400: Your credit balance is too low", 400),
        LLMError("Could not reach the Claude API: timed out"),
        LLMError("Claude API: Could not resolve authentication method"),
    ],
)
def test_a_provider_that_is_down_or_out_of_credit_hands_over_to_the_reserve(error):
    primary, reserve = Fake("claude-x", error), Fake("or", reply("from the reserve"))
    completion = client(primary, reserve).complete(*ASK)
    assert completion.text == "from the reserve"
    assert (completion.served.model_id, completion.served.provider) == ("claude-x-or", "openrouter")
    assert completion.served.model == "anthropic/claude-x"


@pytest.mark.parametrize("status", [400, 413, 422])
def test_a_request_the_reserve_would_refuse_too_is_not_handed_over(status):
    error = LLMError("Claude API returned 400: messages.0: must have non-empty content", status)
    assert not should_fall_back(error)
    primary, reserve = Fake("claude-x", error), Fake("or", reply())
    with pytest.raises(LLMError, match="non-empty"):
        client(primary, reserve).complete(*ASK)
    assert reserve.calls == 0


def test_the_reserve_is_priced_by_its_own_spec_unless_it_reports_a_cost():
    down = LLMError("down", 503)
    primary = Fake("claude-x", down, down)
    reserve = Fake("or", reply(), reply(cost_usd=0.5))
    fallback = client(primary, reserve, cooldown_s=0)
    assert fallback.complete(*ASK).cost_usd == pytest.approx((100 * 2 + 10 * 10) / 1e6)
    assert fallback.complete(*ASK).cost_usd == 0.5


def test_a_failed_provider_rests_so_the_next_calls_do_not_wait_for_it():
    clock = Clock()
    down = LLMError("down", 503)
    primary = Fake("claude-x", down, reply("back"))
    reserve = Fake("or", reply("r1"), reply("r2"), reply("r3"))
    fallback = client(primary, reserve, clock, cooldown_s=60)

    assert fallback.complete(*ASK).text == "r1"
    clock.now += 30
    assert fallback.complete(*ASK).text == "r2"
    assert primary.calls == 1  # not asked during the rest

    clock.now += 31
    completion = fallback.complete(*ASK)
    assert (completion.text, completion.served) == ("back", None)
    assert primary.calls == 2


def test_without_the_preferred_provider_configured_the_reserve_always_answers():
    reserve = Fake("or", reply("a"), reply("b"))
    fallback = client(None, reserve)
    assert [fallback.complete(*ASK).served.model_id for _ in range(2)] == ["claude-x-or"] * 2


def test_when_the_reserve_fails_too_its_error_is_raised():
    primary = Fake("claude-x", LLMError("down", 503))
    reserve = Fake("or", LLMError("Model server returned 402: no credits", 402))
    with pytest.raises(LLMError, match="402"):
        client(primary, reserve).complete(*ASK)


def test_an_error_from_the_reserve_says_the_reserve_was_the_one_that_failed():
    primary = Fake("claude-x", LLMError("down", 503))
    reserve = Fake("or", LLMError("Model server returned 429: slow down", 429))
    with pytest.raises(LLMError) as raised:
        client(primary, reserve).complete(*ASK)
    assert raised.value.served.model_id == "claude-x-or"
