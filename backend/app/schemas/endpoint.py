from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EndpointCreateRequest(BaseModel):
    """Request body for registering a webhook target endpoint."""

    url: str = Field(min_length=1, max_length=2048)
    description: str | None = Field(default=None, max_length=255)

    @field_validator("url")
    @classmethod
    def strip_url(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Endpoint URL must not be blank")
        return stripped

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class EndpointUpdateRequest(BaseModel):
    """Request body for updating a non-deleted webhook target endpoint."""

    url: str | None = Field(default=None, min_length=1, max_length=2048)
    description: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None

    @field_validator("url")
    @classmethod
    def strip_optional_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Endpoint URL must not be blank")
        return stripped

    @field_validator("description")
    @classmethod
    def normalize_optional_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class EndpointCreateResponse(BaseModel):
    """Response returned once on endpoint creation, including raw signing secret."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    url: str
    description: str | None
    is_active: bool
    signing_secret: str
    created_at: datetime
    updated_at: datetime


class EndpointListItem(BaseModel):
    """Endpoint metadata returned on list/update calls (signing secret hidden)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    url: str
    description: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
