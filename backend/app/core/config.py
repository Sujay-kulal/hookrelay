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
    worker_claim_timeout_seconds: int = Field(default=60, ge=5, le=300)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
