"""The models the app can use, which provider serves each one, and what they cost.

The catalog lives in a TOML file (models.toml) so models can be added, priced or opened to
guests without touching code. It never holds API keys: a provider names the environment
variable its key is in, and a model is offered only when that key is set.
"""

import logging
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from rastro.config import OLLAMA_BASE_URL, Settings
from rastro.llm.base import LLMClient, LLMError

log = logging.getLogger(__name__)
ProviderKind = Literal["openai", "anthropic"]
Role = Literal["admin", "guest"]
ENV_MODEL_ID = "env-default"
PER_MILLION = 1_000_000


class CatalogError(ValueError):
    """The models file is malformed, or names a model or provider that does not exist."""


class ModelUnavailable(LLMError):
    """The model exists in the catalog, but its provider is not configured here."""


@dataclass(frozen=True)
class ProviderSpec:
    """Where a family of models is served and how to talk to it."""

    id: str
    # Wire protocol: "openai" is /v1/chat/completions (OpenAI, OpenRouter, Ollama, vLLM...);
    # "anthropic" is the Claude Messages API.
    kind: ProviderKind
    label: str = ""
    base_url: str | None = None
    # Variable holding the API key; None for servers that need none (Ollama).
    api_key_env: str | None = None
    # Variable that overrides base_url; set to an empty value to turn the provider off.
    base_url_env: str | None = None


@dataclass(frozen=True)
class ModelSpec:
    """One model as offered in the app, with its price in USD per million tokens."""

    id: str
    provider: str
    model: str
    label: str = ""
    price_in: float | None = None
    price_out: float | None = None
    # Price of input tokens read from the provider's prompt cache; defaults to price_in.
    price_cached_in: float | None = None
    # None leaves the provider default (some reasoning models reject any other value).
    temperature: float | None = None
    extra_body: dict[str, Any] = field(default_factory=dict)
    # Claude only: output effort (low, medium, high, xhigh, max).
    effort: str | None = None
    # Whether guests may pick it (RASTRO_USER_MODELS overrides).
    public: bool = False
    notes: str = ""
    # Id of the model that answers instead when this one's provider fails (out of service, no
    # credit, rejected key) or is not configured here. Usually the same model on OpenRouter.
    fallback: str | None = None
    # False for a model that exists only as someone's fallback: it is not offered in the app.
    listed: bool = True
    # Mark the system prompt for the provider's cache (Claude behind an OpenAI-style API).
    cache_prompt: bool = False

    @property
    def name(self) -> str:
        return self.label or self.model

    def cost(
        self, input_tokens: int, output_tokens: int, cached_input_tokens: int = 0
    ) -> float | None:
        """Approximate USD cost of one call; None when the price is unknown.

        Cache writes are priced as ordinary input, so Claude's first call of a conversation
        comes out a little cheaper than billed.
        """
        if self.price_in is None or self.price_out is None:
            return None
        cached_price = self.price_in if self.price_cached_in is None else self.price_cached_in
        fresh = max(input_tokens - cached_input_tokens, 0)
        total = fresh * self.price_in + cached_input_tokens * cached_price
        total += output_tokens * self.price_out
        return round(total / PER_MILLION, 6)

    def price_text(self) -> str:
        if self.price_in is None or self.price_out is None:
            return "preço desconhecido"
        if self.price_in == 0 and self.price_out == 0:
            return "grátis (local)"
        return f"US$ {self.price_in:g} / {self.price_out:g} por 1M tokens"


class ModelCatalog:
    """Providers and models from the models file, plus the single model the LLM_* variables
    describe (as "env-default"), filtered by which providers are configured here."""

    def __init__(
        self,
        providers: dict[str, ProviderSpec],
        models: list[ModelSpec],
        settings: Settings,
    ) -> None:
        self._providers = dict(providers)
        self._models = {model.id: model for model in models}
        self._settings = settings
        self._clients: dict[str, LLMClient] = {}
        for model in models:
            if model.provider not in self._providers:
                raise CatalogError(f"model {model.id!r} names unknown provider {model.provider!r}")
        for model in models:
            reserve = self._models.get(model.fallback) if model.fallback else None
            if model.fallback and (reserve is None or reserve.fallback or reserve is model):
                raise CatalogError(
                    f"model {model.id!r} has fallback {model.fallback!r}, which is unknown, "
                    "is itself or has a fallback of its own"
                )
        if settings.legacy_llm or not models:
            self._add_env_model()

    @classmethod
    def load(cls, settings: Settings, path: Path | None = None) -> "ModelCatalog":
        path = path or settings.rastro_models_file
        providers, models = parse_catalog(path.read_text("utf-8")) if path.exists() else ({}, [])
        return cls(providers, models, settings)

    def __iter__(self) -> Iterator[ModelSpec]:
        return iter(self._models.values())

    def get(self, model_id: str) -> ModelSpec:
        try:
            return self._models[model_id]
        except KeyError:
            raise CatalogError(f"unknown model {model_id!r}") from None

    def provider(self, spec: ModelSpec) -> ProviderSpec:
        return self._providers[spec.provider]

    def base_url(self, spec: ModelSpec) -> str | None:
        provider = self.provider(spec)
        if provider.base_url_env:
            override = self._settings.env_value(provider.base_url_env)
            if override is not None:
                return override or None
        return provider.base_url

    def missing(self, spec: ModelSpec) -> str | None:
        """Why the model cannot be used here, or None when it can. A model whose provider is
        not configured still works when its fallback is."""
        reason = self._missing_own(spec)
        return reason if reason and self._reserve(spec) is None else None

    def _missing_own(self, spec: ModelSpec) -> str | None:
        provider = self.provider(spec)
        if provider.kind == "openai" and not self.base_url(spec):
            return f"{provider.base_url_env or 'base_url'} vazio"
        if provider.api_key_env and not self._key(provider):
            return f"falta {provider.api_key_env}"
        return None

    def _reserve(self, spec: ModelSpec) -> ModelSpec | None:
        """The fallback model of `spec`, when there is one and its provider is configured."""
        reserve = self._models.get(spec.fallback) if spec.fallback else None
        return reserve if reserve and self._missing_own(reserve) is None else None

    def available(self) -> list[ModelSpec]:
        return [spec for spec in self if self.missing(spec) is None]

    def for_role(self, role: Role) -> list[ModelSpec]:
        """Models this kind of user may pick: all configured ones for the admin."""
        models = [spec for spec in self.available() if spec.listed]
        return models if role == "admin" else [spec for spec in models if self.open_to_guests(spec)]

    def open_to_guests(self, spec: ModelSpec) -> bool:
        """Whether guests may pick the model where it is configured."""
        allowed = self._settings.user_models
        return spec.public if allowed is None else spec.id in allowed

    def default(self, role: Role = "admin", preferred: str | None = None) -> ModelSpec | None:
        """The model to use when none was picked: the preferred one, RASTRO_DEFAULT_MODEL,
        the LLM_* model, or the first one offered, whichever is first allowed for the role."""
        offered = {spec.id: spec for spec in self.for_role(role)}
        configured = self._settings.rastro_default_model
        if configured and configured not in {spec.id for spec in self.available()}:
            log.warning("RASTRO_DEFAULT_MODEL=%s is unknown or not configured", configured)
        candidates = (preferred, self._settings.rastro_default_model, ENV_MODEL_ID)
        for candidate in candidates:
            if candidate and candidate in offered:
                return offered[candidate]
        return next(iter(offered.values()), None)

    def build(self, model: str | ModelSpec) -> LLMClient:
        """A client for the model, reused across calls. Raises ModelUnavailable when neither
        its provider nor its fallback's is configured. With a fallback, the client tries the
        model's own provider first and the fallback's when that one fails."""
        spec = model if isinstance(model, ModelSpec) else self.get(model)
        if spec.id not in self._clients:
            own = self._missing_own(spec)
            reserve = self._reserve(spec)
            if own and reserve is None:
                raise ModelUnavailable(f"model {spec.id} unavailable: {own}")
            # With a reserve behind it, a failing provider is left at once instead of retried.
            if own:
                primary = None
            else:
                primary = self._client(spec) if reserve is None else self._client(spec, retries=0)
            if reserve is None:
                client = primary
            else:
                from rastro.llm.fallback import FallbackClient

                client = FallbackClient(primary, self._client(reserve), reserve, model=spec.model)
                client.spec = spec  # type: ignore[attr-defined]
            self._clients[spec.id] = client  # type: ignore[assignment]
        return self._clients[spec.id]

    def _client(self, spec: ModelSpec, retries: int | None = None) -> LLMClient:
        provider = self.provider(spec)
        key = self._key(provider)
        settings = self._settings
        retries = settings.llm_max_retries if retries is None else retries
        client: Any
        if provider.kind == "anthropic":
            from rastro.llm.anthropic_api import AnthropicClient

            client = AnthropicClient(
                spec.model,
                api_key=key,
                base_url=self.base_url(spec),
                effort=spec.effort,
                timeout=settings.llm_timeout_s,
                max_retries=retries,
                max_tokens=settings.llm_max_tokens,
            )
        else:
            from rastro.llm.openai_compat import OpenAICompatibleClient

            client = OpenAICompatibleClient(
                self.base_url(spec) or "",
                spec.model,
                api_key=key,
                extra_body=spec.extra_body,
                temperature=spec.temperature,
                timeout=settings.llm_timeout_s,
                max_retries=retries,
                cache_prompt=spec.cache_prompt,
            )
        client.spec = spec
        return client

    def _key(self, provider: ProviderSpec) -> str | None:
        if provider.id == "env":
            settings = self._settings
            return settings.anthropic_key if provider.kind == "anthropic" else settings.llm_api_key
        return self._settings.secret(provider.api_key_env) if provider.api_key_env else None

    def _add_env_model(self) -> None:
        settings = self._settings
        anthropic = settings.llm_provider == "anthropic"
        base_url = settings.anthropic_base_url if anthropic else settings.llm_base_url
        local = not anthropic and settings.llm_base_url == OLLAMA_BASE_URL
        self._providers["env"] = ProviderSpec(
            "env",
            settings.llm_provider,
            label="LLM_* do ambiente",
            base_url=base_url,
            api_key_env="ANTHROPIC_API_KEY" if anthropic else None,
        )
        self._models[ENV_MODEL_ID] = ModelSpec(
            ENV_MODEL_ID,
            "env",
            settings.llm_model,
            label=f"{settings.llm_model} (LLM_*)",
            price_in=0.0 if local else None,
            price_out=0.0 if local else None,
            temperature=settings.llm_temperature,
            extra_body={} if anthropic else dict(settings.llm_extra_body),
            effort=settings.llm_effort,
            # Unpriced use would never reach the daily budget, so guests need it released
            # by name (RASTRO_USER_MODELS).
            public=local,
        )


def parse_catalog(text: str) -> tuple[dict[str, ProviderSpec], list[ModelSpec]]:
    """Providers and models from the TOML text of a models file."""
    try:
        data = tomllib.loads(text)
        providers = {
            name: ProviderSpec(id=name, **fields)
            for name, fields in data.get("providers", {}).items()
        }
        models = [ModelSpec(**fields) for fields in data.get("models", [])]
    except (tomllib.TOMLDecodeError, TypeError) as error:
        raise CatalogError(f"invalid models file: {error}") from error
    for provider in providers.values():
        if provider.kind not in ("openai", "anthropic"):
            raise CatalogError(f"provider {provider.id!r} has unknown kind {provider.kind!r}")
    ids = [model.id for model in models]
    if len(ids) != len(set(ids)):
        raise CatalogError("model ids must be unique")
    return providers, models
