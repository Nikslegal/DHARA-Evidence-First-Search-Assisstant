"""Shared application settings loaded from environment variables."""

from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration for DHARA backend and crawler modules."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    api_cors_origins: tuple[str, ...] = ()
    crawler_base_url: str = "https://www.au.bank.in/"
    crawler_user_agent: str = "DHARA-EvidenceBot/0.1 (+https://www.au.bank.in/)"
    crawler_allowed_hosts: tuple[str, ...] = ("www.au.bank.in", "au.bank.in")
    crawler_timeout_seconds: float = 20.0
    crawler_max_response_bytes: int = Field(default=25 * 1024 * 1024, gt=0)
    crawler_request_delay_seconds: float = 0.75
    crawler_max_sitemaps: int = 250
    crawler_max_sitemap_depth: int = 10
    crawler_max_retries: int = 3
    crawler_backoff_base_seconds: float = 1.0
    crawler_max_retry_after_seconds: float = 60.0
    crawler_batch_size: int = 25
    crawler_concurrency: int = 1
    crawler_sqlite_path: str = "data/crawl/dhara_crawl.db"
    crawler_inventory_csv_path: str = "data/reports/sitemap_inventory.csv"
    database_url: str | None = None

    chunk_target_tokens: int = 500
    chunk_max_tokens: int = 600
    chunk_overlap_tokens: int = 75
    planned_embedding_model: str = "intfloat/multilingual-e5-small"
    planned_embedding_dim: int = 384
    embedding_model_path: str = "data/models/multilingual-e5-small"
    embedding_backend: str = "pytorch"
    embedding_onnx_model_path: str = "data/models/multilingual-e5-small/onnx/model_O4.onnx"
    hf_api_token: str | None = None
    hf_api_timeout_seconds: float = 30.0

    llm_ollama_base_url: str = "http://127.0.0.1:11434"
    llm_ollama_model: str = "qwen3.5:4b-q4_K_M"
    llm_ollama_timeout_seconds: float = 120.0
    llm_answer_temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    llm_answer_top_p: float = Field(default=0.9, gt=0.0, le=1.0)

    admin_bearer_token: str | None = None
    refresh_interval_hours: float = 24.0
    refresh_publish_enabled: bool = False
    refresh_max_retries: int = 2
    chat_rate_limit_per_minute: int = 30

    @field_validator("api_cors_origins")
    @classmethod
    def validate_api_cors_origins(cls, origins: tuple[str, ...]) -> tuple[str, ...]:
        """Accept explicit HTTP(S) origins only; wildcard origins are forbidden."""
        normalized: list[str] = []
        for origin in origins:
            candidate = origin.strip()
            if not candidate or "*" in candidate:
                raise ValueError("api_cors_origins must contain explicit origins, not wildcards")
            try:
                parts = urlsplit(candidate)
                hostname = parts.hostname
                port = parts.port
            except ValueError as exc:
                raise ValueError("api_cors_origins contains a malformed origin") from exc
            if (
                parts.scheme.lower() not in {"http", "https"}
                or not hostname
                or parts.username is not None
                or parts.password is not None
                or parts.path not in {"", "/"}
                or parts.query
                or parts.fragment
                or (port is not None and port < 1)
            ):
                raise ValueError("api_cors_origins must contain valid HTTP(S) origins")

            normalized_host = hostname.encode("idna").decode("ascii").lower()
            authority = f"[{normalized_host}]" if ":" in normalized_host else normalized_host
            if port is not None and not (
                (parts.scheme.lower() == "http" and port == 80)
                or (parts.scheme.lower() == "https" and port == 443)
            ):
                authority = f"{authority}:{port}"
            normalized_origin = f"{parts.scheme.lower()}://{authority}"
            if normalized_origin not in normalized:
                normalized.append(normalized_origin)
        return tuple(normalized)

    @model_validator(mode="after")
    def require_production_postgresql(self) -> "Settings":
        """Never let a production configuration start without PostgreSQL."""
        if self.app_env.strip().lower() in {"prod", "production"}:
            if not self.database_url:
                raise ValueError("DATABASE_URL is required in production")
            if self.database_url.lower().startswith("sqlite"):
                raise ValueError("SQLite DATABASE_URL is not supported in production")
            if any(
                urlsplit(origin).scheme.lower() != "https"
                for origin in self.api_cors_origins
            ):
                raise ValueError("HTTPS API_CORS_ORIGINS are required in production")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
