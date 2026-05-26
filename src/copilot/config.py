"""Typed application settings.

All settings come from environment variables (or a `.env` file in dev). Never
inject secrets via code.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class _Base(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )


class AppSettings(_Base):
    env: Literal["development", "staging", "production"] = Field("development", alias="APP_ENV")
    host: str = Field("0.0.0.0", alias="APP_HOST")
    port: int = Field(8080, alias="APP_PORT")
    log_level: str = Field("INFO", alias="LOG_LEVEL")
    log_json: bool = Field(False, alias="LOG_JSON")
    # Pick which agent profile this process serves.
    #   "vasooli_bhai" → collections analyst
    #   "rocket_singh" → sales analyst
    agent: Literal["vasooli_bhai", "rocket_singh"] = Field("vasooli_bhai", alias="AGENT")


class SlackSettings(_Base):
    bot_token: SecretStr = Field(SecretStr(""), alias="SLACK_BOT_TOKEN")
    app_token: SecretStr = Field(SecretStr(""), alias="SLACK_APP_TOKEN")
    signing_secret: SecretStr = Field(SecretStr(""), alias="SLACK_SIGNING_SECRET")
    socket_mode: bool = Field(False, alias="SLACK_SOCKET_MODE")
    default_channel: str | None = Field(None, alias="SLACK_DEFAULT_CHANNEL")

    @property
    def enabled(self) -> bool:
        if self.socket_mode:
            # Socket Mode needs an app-level token (xapp-…) — signing secret unused.
            return bool(self.bot_token.get_secret_value()) and bool(
                self.app_token.get_secret_value()
            )
        return bool(self.bot_token.get_secret_value()) and bool(
            self.signing_secret.get_secret_value()
        )


class LLMSettings(_Base):
    """Top-level LLM provider selection + shared settings."""

    provider: Literal["claude", "gemini"] = Field("gemini", alias="LLM_PROVIDER")
    # Shared inference knob (both providers use this)
    max_tokens: int = Field(4096, alias="LLM_MAX_TOKENS")
    tool_loop_max_iters: int = Field(20, alias="LLM_TOOL_LOOP_MAX_ITERS")

    # Gemini settings (used when provider == "gemini")
    gemini_model: str = Field("gemini-3.1-pro-preview", alias="GEMINI_MODEL")
    gcp_project_id: str = Field("", alias="GCP_PROJECT_ID")
    # `global` is the location preview-Gemini models route to
    gcp_region: str = Field("global", alias="GCP_REGION")

    @property
    def enabled(self) -> bool:
        if self.provider == "gemini":
            return bool(self.gcp_project_id)
        return True  # Claude enablement is checked separately


class AnthropicSettings(_Base):
    # provider: "direct"  → Anthropic Console API key
    #          "vertex"   → Google Vertex AI, auth via Application Default Credentials
    provider: Literal["direct", "vertex"] = Field("direct", alias="ANTHROPIC_PROVIDER")
    api_key: SecretStr = Field(SecretStr(""), alias="ANTHROPIC_API_KEY")
    model: str = Field("claude-opus-4-7", alias="ANTHROPIC_MODEL")
    max_tokens: int = Field(4096, alias="ANTHROPIC_MAX_TOKENS")
    tool_loop_max_iters: int = Field(20, alias="ANTHROPIC_TOOL_LOOP_MAX_ITERS")

    # Vertex-only settings (ignored when provider == "direct")
    gcp_project_id: str = Field("", alias="GCP_PROJECT_ID")
    gcp_region: str = Field("us-east5", alias="GCP_REGION")

    @property
    def enabled(self) -> bool:
        if self.provider == "vertex":
            return bool(self.gcp_project_id)
        return bool(self.api_key.get_secret_value())


class MetabaseSettings(_Base):
    base_url: str = Field("https://metabase.sarvam.ai", alias="METABASE_BASE_URL")
    api_key: SecretStr = Field(SecretStr(""), alias="METABASE_API_KEY")
    timeout_seconds: float = Field(60.0, alias="METABASE_TIMEOUT_SECONDS")
    rate_limit_per_sec: float = Field(5.0, alias="METABASE_RATE_LIMIT_PER_SEC")
    default_collection_id: int | None = Field(None, alias="METABASE_DEFAULT_COLLECTION_ID")
    discovery_collections: str = Field("", alias="METABASE_DISCOVERY_COLLECTIONS")
    discovery_dashboards: str = Field("", alias="METABASE_DISCOVERY_DASHBOARDS")

    # Scope allowlist — comma-separated collection IDs the bot may *write* into.
    # Empty list means writes are disabled. Reads are always permitted (Metabase
    # ACLs apply); writes are additionally gated here.
    scope_write_collections: str = Field("", alias="METABASE_SCOPE_WRITE_COLLECTIONS")
    # Optional comma-separated database IDs the bot may run SQL against.
    # Empty means all databases the API key can see.
    scope_database_ids: str = Field("", alias="METABASE_SCOPE_DATABASE_IDS")

    @field_validator("default_collection_id", mode="before")
    @classmethod
    def _blank_to_none(cls, v: object) -> object:
        if isinstance(v, str) and v.strip() == "":
            return None
        return v

    @property
    def enabled(self) -> bool:
        return bool(self.api_key.get_secret_value())

    def discovery_collection_ids(self) -> list[int]:
        return _parse_int_csv(self.discovery_collections)

    def discovery_dashboard_ids(self) -> list[int]:
        return _parse_int_csv(self.discovery_dashboards)

    def scope_write_collection_ids(self) -> set[int]:
        return set(_parse_int_csv(self.scope_write_collections))

    def scope_database_id_set(self) -> set[int]:
        return set(_parse_int_csv(self.scope_database_ids))


class RegistrySettings(_Base):
    registry_db_path: str = Field("./var/registry.sqlite3", alias="REGISTRY_DB_PATH")
    audit_db_path: str = Field("./var/audit.sqlite3", alias="AUDIT_DB_PATH")
    scheduler_db_path: str = Field("./var/scheduler.sqlite3", alias="SCHEDULER_DB_PATH")


class SchedulerSettings(_Base):
    enabled: bool = Field(True, alias="SCHEDULER_ENABLED")
    tick_seconds: float = Field(30.0, alias="SCHEDULER_TICK_SECONDS")


class HygieneSettings(_Base):
    """Periodic orphan-scan for bot-created Metabase artifacts."""

    enabled: bool = Field(True, alias="HYGIENE_ENABLED")
    interval_seconds: float = Field(3600.0, alias="HYGIENE_INTERVAL_SECONDS")
    # Off by default — auto-moving back is risky if a human moved it intentionally.
    auto_reclaim: bool = Field(False, alias="HYGIENE_AUTO_RECLAIM")
    startup_grace_seconds: float = Field(30.0, alias="HYGIENE_STARTUP_GRACE_SECONDS")


class SafetySettings(_Base):
    allow_ddl: bool = Field(False, alias="SAFETY_ALLOW_DDL")
    allow_dml: bool = Field(False, alias="SAFETY_ALLOW_DML")
    max_rows: int = Field(10_000, alias="SAFETY_MAX_ROWS")


class EmailSettings(_Base):
    """SMTP settings for sending analysis reports via email.

    Set EMAIL_ENABLED=true and fill SMTP_* vars (or put them in .env).
    Works with Gmail (smtp.gmail.com:587), Outlook, SendGrid relay, etc.
    For Gmail use an App Password, not your login password.
    """

    enabled: bool = Field(False, alias="EMAIL_ENABLED")
    smtp_host: str = Field("smtp.gmail.com", alias="SMTP_HOST")
    smtp_port: int = Field(587, alias="SMTP_PORT")
    smtp_user: str = Field("", alias="SMTP_USER")
    smtp_password: SecretStr = Field(SecretStr(""), alias="SMTP_PASSWORD")
    # Sender display name / address — defaults to smtp_user if blank
    smtp_from: str = Field("", alias="SMTP_FROM")
    smtp_use_tls: bool = Field(True, alias="SMTP_USE_TLS")

    @property
    def sender(self) -> str:
        return self.smtp_from or self.smtp_user


class Settings:
    """Aggregate settings object — one instance per process."""

    def __init__(self) -> None:
        self.app = AppSettings()
        self.slack = SlackSettings()
        self.llm = LLMSettings()
        self.anthropic = AnthropicSettings()
        self.metabase = MetabaseSettings()
        self.registry = RegistrySettings()
        self.scheduler = SchedulerSettings()
        self.hygiene = HygieneSettings()
        self.safety = SafetySettings()
        self.email = EmailSettings()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def _parse_int_csv(raw: str) -> list[int]:
    if not raw:
        return []
    out: list[int] = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if chunk:
            out.append(int(chunk))
    return out
