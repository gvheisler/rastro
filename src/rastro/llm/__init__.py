"""Model clients: one interface (LLMClient), one class per wire protocol, and a catalog that
builds the right one for each model id."""

from rastro.config import Settings
from rastro.llm.base import Completion, LLMClient, LLMError, Message, ToolCall
from rastro.llm.catalog import (
    CatalogError,
    ModelCatalog,
    ModelSpec,
    ModelUnavailable,
    ProviderSpec,
)
from rastro.llm.metered import LLMCall, MeteredLLM
from rastro.llm.openai_compat import OpenAICompatibleClient

__all__ = [
    "CatalogError",
    "Completion",
    "LLMCall",
    "LLMClient",
    "LLMError",
    "Message",
    "MeteredLLM",
    "ModelCatalog",
    "ModelSpec",
    "ModelUnavailable",
    "OpenAICompatibleClient",
    "ProviderSpec",
    "ToolCall",
    "build_llm",
]


def build_llm(settings: Settings) -> LLMClient:
    """The client the single-model LLM_* variables describe (LLM_PROVIDER, LLM_MODEL, ...)."""
    if settings.llm_provider == "anthropic":
        from rastro.llm.anthropic_api import AnthropicClient

        return AnthropicClient(
            settings.llm_model,
            api_key=settings.anthropic_key,
            base_url=settings.anthropic_base_url,
            effort=settings.llm_effort,
            timeout=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
            max_tokens=settings.llm_max_tokens,
        )
    return OpenAICompatibleClient(
        settings.llm_base_url,
        settings.llm_model,
        api_key=settings.llm_api_key,
        extra_body=settings.llm_extra_body,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout_s,
        max_retries=settings.llm_max_retries,
    )
