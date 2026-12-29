from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class APIKeyCreateRequest(BaseModel):
    """Request body for creating a producer API key."""

    name: str = Field(min_length=1, max_length=100)
    rate_limit_per_min: int = Field(default=60, ge=1, le=10000)

    @field_validator("name")
    @classmethod
    def validate_non_empty_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("API key name must not be blank")
        return stripped


class APIKeyCreateResponse(BaseModel):
    """Response returned once on API key creation, including the raw secret key."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    key_prefix: str
    api_key: str
    rate_limit_per_min: int
    created_at: datetime


class APIKeyListItem(BaseModel):
    """Masked API key metadata returned when listing a user's keys."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    key_prefix: str
    rate_limit_per_min: int
    revoked_at: datetime | None
    created_at: datetime
