import os
from pathlib import Path
from typing import Any, Literal, Self

from dotenv import dotenv_values
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
RAW_DIR = ROOT / "data" / "raw"
SQL_DIR = ROOT / "sql"
LOG_DIR = ROOT / "logs"
OLLAMA_BASE_URL = "http://localhost:11434/v1"
DEFAULT_MODELS = {"openai": "rastro-sql", "anthropic": "claude-opus-5-5"}
# Settings that, when given, describe one model by themselves (the pre-catalog way).
LEGACY_LLM_FIELDS = frozenset({"llm_provider", "llm_model", "llm_base_url", "llm_api_key"})


class Settings(BaseSettings):
    """Everything that changes between machines. Read from the environment, then ROOT/.env."""

    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # --- Database -------------------------------------------------------------------------
    postgres_user: str = "rastro"
    postgres_password: str
    postgres_db: str = "rastro"
    postgres_host: str = "localhost"
    postgres_port: int = 5433
    # Role the model's SQL runs as: SELECT on the mart only.
    readonly_user: str = "rastro_ro"
    readonly_password: str
    # Role the app writes its logs and metrics with: the app schema only.
    app_db_user: str = "rastro_app"
    app_db_password: str | None = None
    sql_statement_timeout: str = "10s"

    # --- Legal search (RAG) ----------------------------------------------------------------
    # Embedding model on an Ollama server, on the CPU. Empty searches by words only, which
    # is also what happens when the server does not answer.
    # Unset uses OLLAMA_BASE_URL, then the local default.
    rag_embedding_url: str | None = None
    rag_embedding_model: str = "bge-m3"
    rag_mode: Literal["lexical", "dense", "hybrid"] = "dense"

    # --- Models ----------------------------------------------------------------------------
    # Catalog of providers and models; API keys stay in the environment.
    rastro_models_file: Path = ROOT / "models.toml"
    # Model id used by the chat when the user has not picked one, and by the CLI.
    rastro_default_model: str | None = None
    rastro_cli_model: str | None = None
    # Comma-separated model ids guests may pick; unset uses `public = true` in the catalog.
    rastro_user_models: str | None = None
    llm_timeout_s: float = 300
    llm_max_retries: int = 2
    # Output cap for providers that require one (Claude).
    llm_max_tokens: int = 16000

    # Single-model setup, still honoured: it becomes the catalog entry "env-default".
    # "openai" is any server that speaks /v1/chat/completions (Ollama, vLLM, OpenAI, ...);
    # "anthropic" is the Claude API.
    llm_provider: Literal["openai", "anthropic"] = "openai"
    llm_base_url: str = OLLAMA_BASE_URL
    llm_model: str = ""
    llm_api_key: str | None = None
    anthropic_api_key: str | None = None
    # Sent with each request by the "openai" provider only.
    llm_extra_body: dict[str, Any] = {"reasoning_effort": "none"}
    llm_temperature: float | None = 0
    # Used by the "anthropic" provider only; unset keeps the model's default.
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None

    # --- Agent -----------------------------------------------------------------------------
    agent_max_steps: int = 6
    # Earlier answered questions sent along with a new one, in the chat.
    agent_context_turns: int = 10

    # --- Web app and access ----------------------------------------------------------------
    # Two accounts. Hashes come from `rastro hash-password`; an account without one is off.
    rastro_admin_user: str = "admin"
    rastro_admin_password_hash: str | None = None
    rastro_guest_user: str = "convidado"
    rastro_guest_password_hash: str | None = None
    # Only for local development: skips the login and treats everyone as admin.
    rastro_auth_disabled: bool = False
    rastro_session_idle_min: int = 60
    rastro_max_login_attempts: int = 10
    rastro_lockout_min: int = 10
    # Limits that keep a shared link from running up the bill.
    rastro_user_daily_questions: int = 100
    rastro_daily_budget_usd: float = 5.0
    rastro_max_question_chars: int = 500
    # Guest questions being answered at the same time, over everyone.
    rastro_max_concurrent: int = 10
    # Behind a reverse proxy (Caddy) the client address comes in X-Forwarded-For.
    rastro_trust_proxy: bool = False

    # --- Local logs ------------------------------------------------------------------------
    rastro_log_dir: Path = LOG_DIR
    # JSON lines file with every answer, for local runs; off in production.
    rastro_jsonl_log: bool = True

    # --- Data sources (ingest) -------------------------------------------------------------
    transferegov_base_url: str = "https://api-publica.transferegov.gestao.gov.br/especiais"
    transferegov_timeout_s: float = 90
    transferegov_retries: int = 5
    transferegov_workers: int = 4

    @field_validator(
        "llm_api_key",
        "anthropic_api_key",
        "llm_temperature",
        "llm_effort",
        "app_db_password",
        "rastro_default_model",
        "rastro_cli_model",
        "rastro_user_models",
        "rastro_admin_password_hash",
        "rastro_guest_password_hash",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _default_model(self) -> Self:
        if not self.llm_model:
            self.llm_model = DEFAULT_MODELS[self.llm_provider]
            # Filling in the default is not the user choosing a model (see legacy_llm).
            self.model_fields_set.discard("llm_model")
        return self

    @property
    def anthropic_key(self) -> str | None:
        """LLM_API_KEY, or ANTHROPIC_API_KEY when only that one is set."""
        return self.llm_api_key or self.anthropic_api_key

    @property
    def anthropic_base_url(self) -> str | None:
        """LLM_BASE_URL when it was changed; the Ollama default does not apply to Claude."""
        return None if self.llm_base_url == OLLAMA_BASE_URL else self.llm_base_url

    @property
    def legacy_llm(self) -> bool:
        """Whether the single-model LLM_* variables were given."""
        given = LEGACY_LLM_FIELDS & self.model_fields_set
        return any(getattr(self, name) is not None for name in given)

    @property
    def user_models(self) -> tuple[str, ...] | None:
        if self.rastro_user_models is None:
            return None
        return tuple(name.strip() for name in self.rastro_user_models.split(",") if name.strip())

    def env_value(self, name: str) -> str | None:
        """A variable that is not a field, from the env or ROOT/.env; None when absent."""
        value = os.environ.get(name)
        if value is None and ENV_FILE.exists():
            value = dotenv_values(ENV_FILE).get(name)
        return value.strip() if value is not None else None

    def secret(self, name: str) -> str | None:
        """A provider's API key; blank counts as unset."""
        return self.env_value(name) or None

    def _dsn(self, user: str, password: str) -> str:
        return (
            f"host={self.postgres_host} port={self.postgres_port} dbname={self.postgres_db} "
            f"user={user} password={password}"
        )

    @property
    def dsn(self) -> str:
        return self._dsn(self.postgres_user, self.postgres_password)

    @property
    def readonly_dsn(self) -> str:
        return self._dsn(self.readonly_user, self.readonly_password)

    @property
    def app_dsn(self) -> str | None:
        """The app role's connection; None until APP_DB_PASSWORD is set."""
        if self.app_db_password is None:
            return None
        return self._dsn(self.app_db_user, self.app_db_password)


def get_settings() -> Settings:
    return Settings()
