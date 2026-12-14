"""Shared application settings loaded from environment variables."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration for DHARA backend and crawler modules."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    crawler_base_url: str = "https://www.au.bank.in/"
    crawler_user_agent: str = "DHARA-EvidenceBot/0.1 (+https://www.au.bank.in/)"
    crawler_allowed_hosts: tuple[str, ...] = ("www.au.bank.in", "au.bank.in")
    crawler_timeout_seconds: float = 20.0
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

    llm_ollama_base_url: str = "http://127.0.0.1:11434"
    llm_ollama_model: str = "qwen3.5:4b-q4_K_M"
    llm_ollama_timeout_seconds: float = 120.0


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
