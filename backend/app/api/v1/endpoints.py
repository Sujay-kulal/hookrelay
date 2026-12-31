from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.security import encrypt_secret, generate_signing_secret
from app.core.ssrf import SSRFValidationError, validate_endpoint_url_async
from app.db.session import get_db
from app.models.endpoint import Endpoint
from app.models.user import User
from app.schemas.endpoint import (
    EndpointCreateRequest,
    EndpointCreateResponse,
    EndpointListItem,
    EndpointUpdateRequest,
)

router = APIRouter(prefix="/endpoints", tags=["endpoints"])


def _allow_http(settings: Settings) -> bool:
    return settings.allow_http_webhooks and settings.environment.lower() != "production"


@router.post("", response_model=EndpointCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_endpoint(
    payload: EndpointCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> EndpointCreateResponse:
    """Register a webhook endpoint after SSRF validation and secret encryption."""
    try:
        await validate_endpoint_url_async(payload.url, allow_http=_allow_http(settings))
    except SSRFValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Endpoint URL blocked by SSRF policy",
        ) from exc

    raw_secret = generate_signing_secret()
    encrypted_secret = encrypt_secret(raw_secret, settings.fernet_key)

    endpoint = Endpoint(
        user_id=current_user.id,
        url=payload.url,
        description=payload.description,
        signing_secret_enc=encrypted_secret,
        is_active=True,
    )
    db.add(endpoint)
    await db.commit()
    await db.refresh(endpoint)

    return EndpointCreateResponse(
        id=endpoint.id,
        url=endpoint.url,
        description=endpoint.description,
        is_active=endpoint.is_active,
        signing_secret=raw_secret,
        created_at=endpoint.created_at,
        updated_at=endpoint.updated_at,
    )


@router.get("", response_model=list[EndpointListItem])
async def list_endpoints(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[Endpoint]:
    """List active and paused non-deleted endpoints owned by the authenticated user."""
    result = await db.execute(
        select(Endpoint)
        .where(
            Endpoint.user_id == current_user.id,
            Endpoint.deleted_at.is_(None),
        )
        .order_by(Endpoint.created_at.desc())
    )
    return list(result.scalars().all())


@router.patch("/{endpoint_id}", response_model=EndpointListItem)
async def update_endpoint(
    endpoint_id: UUID,
    payload: EndpointUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Endpoint:
    """Update url, description, or active status on a non-deleted endpoint."""
    result = await db.execute(
        select(Endpoint).where(
            Endpoint.id == endpoint_id,
            Endpoint.user_id == current_user.id,
            Endpoint.deleted_at.is_(None),
        )
    )
    endpoint = result.scalar_one_or_none()
    if endpoint is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Endpoint not found",
        )

    fields_set = payload.model_fields_set
    if "url" in fields_set:
        if payload.url is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="url cannot be null",
            )
        try:
            await validate_endpoint_url_async(payload.url, allow_http=_allow_http(settings))
        except SSRFValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Endpoint URL blocked by SSRF policy",
            ) from exc
        endpoint.url = payload.url

    if "description" in fields_set:
        endpoint.description = payload.description

    if "is_active" in fields_set:
        if payload.is_active is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="is_active cannot be null",
            )
        endpoint.is_active = payload.is_active

    endpoint.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(endpoint)
    return endpoint


@router.delete("/{endpoint_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_endpoint(
    endpoint_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Soft-delete an endpoint so historical events and logs remain intact."""
    result = await db.execute(
        select(Endpoint).where(
            Endpoint.id == endpoint_id,
            Endpoint.user_id == current_user.id,
            Endpoint.deleted_at.is_(None),
        )
    )
    endpoint = result.scalar_one_or_none()
    if endpoint is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Endpoint not found",
        )

    now = datetime.now(UTC)
    endpoint.deleted_at = now
    endpoint.is_active = False
    endpoint.updated_at = now
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
