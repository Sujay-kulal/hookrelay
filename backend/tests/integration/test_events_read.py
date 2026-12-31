from datetime import UTC, datetime, timedelta
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    encrypt_secret,
    generate_signing_secret,
    hash_password,
)
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User


def _auth_headers(user_id: str) -> dict[str, str]:
    settings = get_settings()
    token = create_access_token(
        user_id,
        secret_key=settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return {"Authorization": f"Bearer {token}"}


async def _seed_user_with_events(db: AsyncSession) -> dict[str, object]:
    settings = get_settings()
    user = User(
        email=f"read_{uuid4().hex[:10]}@example.com",
        password_hash=hash_password("strong-password-123"),
    )
    db.add(user)
    await db.flush()

    ep_active = Endpoint(
        user_id=user.id,
        url="https://hooks.example.com/active",
        description="Active hook",
        signing_secret_enc=encrypt_secret(generate_signing_secret(), settings.fernet_key),
        is_active=True,
    )
    ep_deleted = Endpoint(
        user_id=user.id,
        url="https://hooks.example.com/deleted",
        description="Deleted hook",
        signing_secret_enc=encrypt_secret(generate_signing_secret(), settings.fernet_key),
        is_active=False,
        deleted_at=datetime.now(UTC),
    )
    db.add_all([ep_active, ep_deleted])
    await db.flush()

    now = datetime.now(UTC)
    ev1 = Event(
        user_id=user.id,
        endpoint_id=ep_active.id,
        event_type="invoice.paid",
        payload={"invoice_id": "inv_1"},
        status="delivered",
        retry_count=1,
        total_attempts=1,
        max_attempts=8,
        created_at=now - timedelta(minutes=1),
    )
    ev2 = Event(
        user_id=user.id,
        endpoint_id=ep_deleted.id,
        event_type="customer.updated",
        payload={"customer_id": "cus_2"},
        status="dead_letter",
        retry_count=8,
        total_attempts=8,
        max_attempts=8,
        last_error="Receiver returned HTTP 500",
        created_at=now - timedelta(minutes=5),
    )
    ev3 = Event(
        user_id=user.id,
        endpoint_id=ep_active.id,
        event_type="alert.fired",
        payload={"alert_id": "al_3"},
        status="retrying",
        retry_count=2,
        total_attempts=2,
        max_attempts=8,
        next_retry_at=now + timedelta(minutes=2),
        created_at=now - timedelta(minutes=10),
    )
    db.add_all([ev1, ev2, ev3])
    await db.flush()

    # Insert attempts out of order to verify ORDER BY attempt_number ASC
    att2 = DeliveryAttempt(
        event_id=ev2.id,
        attempt_number=2,
        request_headers={"Content-Type": "application/json"},
        response_status=500,
        response_body_snippet="error 2",
        error_message="Receiver returned HTTP 500",
        duration_ms=220,
    )
    att1 = DeliveryAttempt(
        event_id=ev2.id,
        attempt_number=1,
        request_headers={"Content-Type": "application/json"},
        response_status=503,
        response_body_snippet="error 1",
        error_message="Receiver returned HTTP 503",
        duration_ms=145,
    )
    db.add_all([att2, att1])
    await db.flush()

    return {
        "user": user,
        "ep_active": ep_active,
        "ep_deleted": ep_deleted,
        "ev1": ev1,
        "ev2": ev2,
        "ev3": ev3,
    }


async def test_events_read_requires_jwt(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/events")).status_code == 401
    assert (await client.get(f"/api/v1/events/{uuid4()}")).status_code == 401


async def test_list_events_filters_pagination_and_soft_deleted_endpoint(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    data = await _seed_user_with_events(db_session)
    headers = _auth_headers(str(data["user"].id))

    # Full list ordered newest first, includes soft-deleted endpoint event
    r_all = await client.get("/api/v1/events", headers=headers)
    assert r_all.status_code == 200
    body = r_all.json()
    assert body["total"] == 3
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [i["id"] for i in body["items"]] == [
        str(data["ev1"].id),
        str(data["ev2"].id),
        str(data["ev3"].id),
    ]
    assert body["items"][0]["endpoint_deleted"] is False
    assert body["items"][0]["endpoint_url"] == "https://hooks.example.com/active"
    assert body["items"][1]["endpoint_deleted"] is True
    assert body["items"][1]["endpoint_url"] == "https://hooks.example.com/deleted"

    # Pagination
    r_page = await client.get("/api/v1/events?limit=1&offset=1", headers=headers)
    assert r_page.status_code == 200
    page_body = r_page.json()
    assert page_body["total"] == 3
    assert page_body["limit"] == 1
    assert page_body["offset"] == 1
    assert len(page_body["items"]) == 1
    assert page_body["items"][0]["id"] == str(data["ev2"].id)

    # Filter by status
    r_status = await client.get("/api/v1/events?status=retrying", headers=headers)
    assert r_status.status_code == 200
    assert r_status.json()["total"] == 1
    assert r_status.json()["items"][0]["id"] == str(data["ev3"].id)

    # Filter by endpoint_id
    r_ep = await client.get(
        f"/api/v1/events?endpoint_id={data['ep_active'].id}",
        headers=headers,
    )
    assert r_ep.status_code == 200
    assert r_ep.json()["total"] == 2
    assert {i["id"] for i in r_ep.json()["items"]} == {
        str(data["ev1"].id),
        str(data["ev3"].id),
    }

    # Invalid status rejected
    r_bad = await client.get("/api/v1/events?status=unknown_state", headers=headers)
    assert r_bad.status_code == 422


async def test_event_detail_attempts_ordering_and_user_isolation(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    alice = await _seed_user_with_events(db_session)
    bob = await _seed_user_with_events(db_session)
    alice_headers = _auth_headers(str(alice["user"].id))
    bob_headers = _auth_headers(str(bob["user"].id))

    # Alice sees her dead-letter event with ordered attempts & payload
    r_detail = await client.get(f"/api/v1/events/{alice['ev2'].id}", headers=alice_headers)
    assert r_detail.status_code == 200
    detail = r_detail.json()
    assert detail["id"] == str(alice["ev2"].id)
    assert detail["endpoint_deleted"] is True
    assert detail["payload"] == {"customer_id": "cus_2"}
    assert detail["max_attempts"] == 8
    assert [a["attempt_number"] for a in detail["delivery_attempts"]] == [1, 2]
    assert detail["delivery_attempts"][0]["response_status"] == 503
    assert detail["delivery_attempts"][0]["error_message"] == "Receiver returned HTTP 503"
    assert detail["delivery_attempts"][1]["response_status"] == 500
    assert detail["delivery_attempts"][1]["duration_ms"] == 220

    # Bob cannot read Alice's event detail or see it in his list
    r_cross = await client.get(f"/api/v1/events/{alice['ev2'].id}", headers=bob_headers)
    assert r_cross.status_code == 404

    r_bob_list = await client.get("/api/v1/events", headers=bob_headers)
    assert r_bob_list.status_code == 200
    bob_ids = {i["id"] for i in r_bob_list.json()["items"]}
    assert str(alice["ev1"].id) not in bob_ids
    assert str(alice["ev2"].id) not in bob_ids
    assert str(bob["ev1"].id) in bob_ids

    # Missing UUID returns 404
    assert (await client.get(f"/api/v1/events/{uuid4()}", headers=alice_headers)).status_code == 404
