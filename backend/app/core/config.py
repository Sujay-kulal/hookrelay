from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables and root .env."""

    model_config = SettingsConfigDict(
        env_file=(ROOT_ENV_FILE, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(min_length=1)
    redis_url: str = Field(min_length=1)
    jwt_secret_key: str = Field(min_length=16)
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = Field(default=30, ge=1)
    fernet_key: str = Field(min_length=1)
    allow_http_webhooks: bool = False
    environment: str = "development"

    # Phase 3: Redis Streams queue & delivery worker
    redis_stream_key: str = "hookrelay:deliveries"
    redis_consumer_group: str = "workers"
    run_embedded_worker: bool = False
    delivery_timeout_seconds: float = Field(default=10.0, gt=0, le=30.0)
    delivery_max_redirects: int = Field(default=3, ge=0, le=5)
    worker_max_concurrency: int = Field(default=5, ge=1, le=20)
    worker_block_ms: int = Field(default=30_000, ge=100, le=60_000)
    worker_claim_timeout_seconds: int = Field(default=60, ge=1, le=300)

    # Phase 4: Retries (Redis Sorted Set + full-jitter backoff) & crash recovery
    redis_retry_zset_key: str = "hookrelay:retries"
    redis_stream_maxlen: int = Field(default=10_000, ge=100, le=1_000_000)
    retry_base_seconds: float = Field(default=60.0, gt=0, le=3600.0)
    retry_cap_seconds: float = Field(default=3600.0, gt=0, le=86400.0)
    retry_check_interval_seconds: float = Field(default=15.0, gt=0, le=300.0)
    retry_batch_size: int = Field(default=50, ge=1, le=500)
    xautoclaim_interval_seconds: float = Field(default=60.0, gt=0, le=600.0)
    xautoclaim_idle_ms: int = Field(default=60_000, ge=100, le=600_000)
    recovery_sweep_interval_seconds: float = Field(default=900.0, gt=0, le=86400.0)

    # Phase 7: Optional Gemini failure summaries & pgvector similar-error search
    gemini_api_key: str | None = None
    gemini_summary_model: str = "gemini-3.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_embedding_dimensions: int = Field(default=768, ge=128, le=3072)
    gemini_timeout_seconds: float = Field(default=20.0, gt=0, le=60.0)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
