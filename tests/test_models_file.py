import tomllib

import pytest

from rastro.config import ROOT, Settings
from rastro.llm import ModelCatalog
from rastro.llm.catalog import parse_catalog

MODELS_FILE = ROOT / "models.toml"
TEXT = MODELS_FILE.read_text(encoding="utf-8")
PROVIDERS, MODELS = parse_catalog(TEXT)


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "x")
    monkeypatch.setenv("READONLY_PASSWORD", "y")

    def load(**env):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return ModelCatalog.load(Settings(_env_file=None), MODELS_FILE)

    return load


def test_every_model_has_a_known_provider_and_every_provider_a_model():
    assert {model.provider for model in MODELS} == set(PROVIDERS)
    assert set(PROVIDERS) == {"ollama", "openai", "anthropic", "openrouter"}


def strings(value):
    if isinstance(value, dict):
        return [text for item in value.values() for text in strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    return [value] if isinstance(value, str) else []


def test_no_field_looks_like_a_key():
    for text in strings(tomllib.loads(TEXT)):
        assert not text.lower().startswith(("sk-", "sk_", "bearer ")), text
        assert len(text) < 60, text
    for provider in PROVIDERS.values():
        assert provider.api_key_env is None or provider.api_key_env.endswith("_API_KEY")


def test_every_model_is_priced_and_cached_input_is_never_dearer():
    for model in MODELS:
        assert model.price_in is not None and model.price_out is not None, model.id
        assert model.price_cached_in is None or model.price_cached_in <= model.price_in, model.id


def test_guests_only_get_cheap_models():
    public = [model for model in MODELS if model.public]
    assert public
    assert all(model.price_in <= 1 and model.price_out <= 3 for model in public)


def test_only_claude_models_set_the_effort_field():
    for model in MODELS:
        is_claude = PROVIDERS[model.provider].kind == "anthropic"
        assert is_claude == (model.effort is not None), model.id
        assert not (is_claude and model.extra_body), model.id


def test_every_model_can_be_built_once_the_keys_are_set(catalog):
    loaded = catalog(OPENAI_API_KEY="a", ANTHROPIC_API_KEY="b", OPENROUTER_API_KEY="c")
    assert [spec.id for spec in loaded.available()] == [model.id for model in MODELS]
    assert all(loaded.build(spec).model == spec.model for spec in loaded)


def test_without_keys_only_the_local_model_is_offered(catalog):
    assert [spec.id for spec in catalog().available()] == ["qwen3-local"]


def test_every_claude_model_has_an_openrouter_reserve_that_is_not_offered():
    by_id = {model.id: model for model in MODELS}
    claudes = [model for model in MODELS if model.provider == "anthropic"]
    assert claudes
    for model in claudes:
        reserve = by_id[model.fallback]
        assert (reserve.provider, reserve.listed, reserve.public) == ("openrouter", False, False)
        assert reserve.cache_prompt
        assert reserve.model == f"anthropic/{model.model.replace('-5-5', '-5.5')}"
