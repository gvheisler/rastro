import pytest

from rastro.config import Settings
from rastro.llm import (
    CatalogError,
    Completion,
    LLMError,
    MeteredLLM,
    ModelCatalog,
    ModelSpec,
    ModelUnavailable,
    OpenAICompatibleClient,
)
from rastro.llm.anthropic_api import AnthropicClient
from support import ScriptedLLM, say

MODELS = """
[providers.local]
kind = "openai"
base_url = "http://localhost:11434/v1"
base_url_env = "OLLAMA_BASE_URL"

[providers.paid]
kind = "openai"
base_url = "https://paid.example/v1"
api_key_env = "PAID_API_KEY"

[providers.claude]
kind = "anthropic"
api_key_env = "ANTHROPIC_API_KEY"

[[models]]
id = "small"
provider = "local"
model = "small-8b"
price_in = 0
price_out = 0
temperature = 0
extra_body = { reasoning_effort = "none" }

[[models]]
id = "cheap"
provider = "paid"
model = "vendor/cheap"
price_in = 1.0
price_out = 2.0
price_cached_in = 0.1
public = true

[[models]]
id = "strong"
provider = "claude"
model = "claude-x"
effort = "low"
"""


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    path = tmp_path / "models.toml"
    path.write_text(MODELS, encoding="utf-8")
    monkeypatch.setenv("POSTGRES_PASSWORD", "x")
    monkeypatch.setenv("READONLY_PASSWORD", "y")

    def load(**env):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return ModelCatalog.load(Settings(_env_file=None), path)

    return load


def ids(models):
    return [spec.id for spec in models]


def test_a_model_is_offered_only_when_its_provider_has_a_key(catalog):
    assert ids(catalog().available()) == ["small"]
    assert ids(catalog(PAID_API_KEY="k", ANTHROPIC_API_KEY="a").available()) == [
        "small",
        "cheap",
        "strong",
    ]


def test_a_missing_key_is_named_without_failing_the_catalog(catalog):
    loaded = catalog()
    assert loaded.missing(loaded.get("cheap")) == "falta PAID_API_KEY"
    with pytest.raises(ModelUnavailable, match="PAID_API_KEY"):
        loaded.build("cheap")


def test_a_blank_base_url_variable_turns_the_local_provider_off(catalog):
    assert ids(catalog(OLLAMA_BASE_URL="", PAID_API_KEY="k").available()) == ["cheap"]


def test_guests_get_public_models_unless_the_environment_lists_others(catalog):
    assert ids(catalog(PAID_API_KEY="k").for_role("guest")) == ["cheap"]
    assert ids(catalog(RASTRO_USER_MODELS="small, strong").for_role("guest")) == ["small"]


def test_default_respects_the_role(catalog):
    loaded = catalog(PAID_API_KEY="k", RASTRO_DEFAULT_MODEL="small")
    assert loaded.default("admin").id == "small"
    assert loaded.default("guest").id == "cheap"
    assert loaded.default("admin", preferred="cheap").id == "cheap"


def test_build_picks_the_client_for_the_protocol_and_reuses_it(catalog):
    loaded = catalog(PAID_API_KEY="k", ANTHROPIC_API_KEY="a")
    assert isinstance(loaded.build("cheap"), OpenAICompatibleClient)
    assert isinstance(loaded.build("strong"), AnthropicClient)
    assert loaded.build("cheap") is loaded.build("cheap")
    assert loaded.build("cheap").spec.id == "cheap"


def test_the_single_model_variables_still_work(catalog):
    loaded = catalog(LLM_MODEL="outro", LLM_BASE_URL="https://x.example/v1", LLM_API_KEY="k")
    assert loaded.default().id == "env-default"
    assert loaded.build("env-default").model == "outro"
    assert loaded.get("env-default").cost(10, 10) is None


def test_without_a_models_file_the_local_default_is_used(monkeypatch, tmp_path):
    monkeypatch.setenv("POSTGRES_PASSWORD", "x")
    monkeypatch.setenv("READONLY_PASSWORD", "y")
    loaded = ModelCatalog.load(Settings(_env_file=None), tmp_path / "none.toml")
    assert loaded.default("guest").model == "rastro-sql"


@pytest.mark.parametrize(
    "text",
    [
        "not toml [",
        '[[models]]\nid="a"\nprovider="ghost"\nmodel="m"',
        '[providers.p]\nkind="soap"',
        '[providers.p]\nkind="openai"\napi_key="sk-inline"',
        '[providers.p]\nkind="openai"\n' + '[[models]]\nid="a"\nprovider="p"\nmodel="m"\n' * 2,
    ],
)
def test_a_bad_models_file_is_rejected(text, tmp_path, monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "x")
    monkeypatch.setenv("READONLY_PASSWORD", "y")
    path = tmp_path / "models.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(CatalogError):
        ModelCatalog.load(Settings(_env_file=None), path)


SPEC = ModelSpec("m", "p", "model", price_in=1.0, price_out=2.0, price_cached_in=0.1)


def test_cost_prices_cached_input_apart():
    assert SPEC.cost(1_000_000, 500_000) == 2.0
    assert SPEC.cost(1_000_000, 0, cached_input_tokens=1_000_000) == 0.1
    assert ModelSpec("m", "p", "model").cost(10, 10) is None


def test_metered_client_records_each_call_and_prefers_the_reported_cost():
    llm = MeteredLLM(
        ScriptedLLM(Completion("a", (), 1000, 100), Completion("b", (), 10, 1, cost_usd=0.5)), SPEC
    )
    llm.complete([], [])
    llm.complete([], [])
    assert [call.cost_usd for call in llm.calls] == [0.0012, 0.5]
    assert llm.cost_usd == 0.5012


def test_metered_client_records_failures_and_unknown_prices():
    failing = MeteredLLM(ScriptedLLM(LLMError("down")), SPEC)
    with pytest.raises(LLMError):
        failing.complete([], [])
    assert failing.calls[0].error == "down"

    unpriced = MeteredLLM(ScriptedLLM(say("ok")))
    unpriced.complete([], [])
    assert unpriced.cost_usd is None


def test_nothing_is_offered_when_no_provider_is_configured(catalog):
    loaded = catalog(OLLAMA_BASE_URL="")
    assert loaded.available() == []
    assert loaded.default() is None


def test_an_unpriced_model_is_not_offered_to_guests(catalog):
    loaded = catalog(LLM_MODEL="caro", LLM_BASE_URL="https://x.example/v1", LLM_API_KEY="k")
    assert "env-default" not in ids(loaded.for_role("guest"))


def test_the_cli_model_is_never_swapped_for_another(catalog, monkeypatch, tmp_path):
    from rastro.agent.run import build_agent

    catalog()
    monkeypatch.setenv("RASTRO_MODELS_FILE", str(tmp_path / "models.toml"))
    monkeypatch.setenv("RASTRO_CLI_MODEL", "cheap")
    with pytest.raises(ModelUnavailable, match="PAID_API_KEY"):
        build_agent()
    monkeypatch.setenv("RASTRO_CLI_MODEL", "chep")
    with pytest.raises(CatalogError, match="chep"):
        build_agent()


def test_the_replay_cache_survives_many_threads():
    from concurrent.futures import ThreadPoolExecutor

    from rastro.llm.base import ReplayCache

    cache = ReplayCache(limit=2)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: cache.put((str(n),), n), range(2000)))
    cache.put(("last",), "kept")
    assert cache.get(("last",)) == "kept"


WITHOUT_STRONG = MODELS[: MODELS.index('[[models]]\nid = "strong"')]
WITH_RESERVE = (
    WITHOUT_STRONG
    + """
[providers.router]
kind = "openai"
base_url = "https://router.example/v1"
api_key_env = "ROUTER_API_KEY"

[[models]]
id = "strong"
provider = "claude"
model = "claude-x"
fallback = "strong-or"
public = true

[[models]]
id = "strong-or"
provider = "router"
model = "vendor/claude-x"
listed = false
"""
)


@pytest.fixture
def with_reserve(tmp_path, monkeypatch):
    path = tmp_path / "models.toml"
    path.write_text(WITH_RESERVE, encoding="utf-8")
    monkeypatch.setenv("POSTGRES_PASSWORD", "x")
    monkeypatch.setenv("READONLY_PASSWORD", "y")

    def load(**env):
        for name in ("ANTHROPIC_API_KEY", "ROUTER_API_KEY"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return ModelCatalog.load(Settings(_env_file=None), path)

    return load


def test_with_both_keys_the_model_uses_its_own_provider_and_keeps_the_reserve(with_reserve):
    from rastro.llm.fallback import FallbackClient

    catalog = with_reserve(ANTHROPIC_API_KEY="a", ROUTER_API_KEY="b")
    client = catalog.build("strong")
    assert isinstance(client, FallbackClient) and client.spec.id == "strong"
    assert client.model == "claude-x"
    assert catalog.build("strong") is client
    offered = [spec.id for spec in catalog.for_role("admin")]
    assert "strong" in offered and "strong-or" not in offered
    assert "strong-or" in [spec.id for spec in catalog.available()]
    assert catalog.get("strong-or").listed is False


def test_without_the_own_key_the_reserve_still_serves_the_model(with_reserve):
    catalog = with_reserve(ROUTER_API_KEY="b")
    assert catalog.missing(catalog.get("strong")) is None
    guests = [spec.id for spec in catalog.for_role("guest")]
    assert "strong" in guests and "strong-or" not in guests
    assert catalog.build("strong")._primary is None


def test_without_the_reserve_key_the_model_is_a_plain_client(with_reserve):
    client = with_reserve(ANTHROPIC_API_KEY="a").build("strong")
    assert isinstance(client, AnthropicClient)


def test_without_any_key_the_model_is_unavailable(with_reserve):
    catalog = with_reserve()
    assert catalog.missing(catalog.get("strong")) == "falta ANTHROPIC_API_KEY"
    with pytest.raises(ModelUnavailable, match="falta ANTHROPIC_API_KEY"):
        catalog.build("strong")


@pytest.mark.parametrize(
    "fallback", ["nowhere", "strong", "strong-or"], ids=["unknown", "itself", "chain"]
)
def test_a_fallback_must_be_another_model_without_a_fallback_of_its_own(tmp_path, fallback):
    text = WITH_RESERVE.replace(
        "listed = false\n", f'listed = false\nfallback = "{fallback}"\n', 1
    ).replace('fallback = "strong-or"\npublic', f'fallback = "{fallback}"\npublic', 1)
    path = tmp_path / "models.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(CatalogError, match="fallback"):
        ModelCatalog.load(
            Settings(_env_file=None, postgres_password="x", readonly_password="y"), path
        )
