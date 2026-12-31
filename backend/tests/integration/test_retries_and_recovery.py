import asyncio
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.rate_limit import create_redis_client
from app.core.security import (
    create_access_token,
    encrypt_secret,
    generate_signing_secret,
    hash_password,
)
from app.main import app
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.models.user import User
from app.worker.consumer import ensure_consumer_group, process_stream_message, run_xautoclaim_loop
from app.worker.retry_scheduler import move_due_retries, run_db_recovery_sweep


def _make_test_settings(suffix: str) -> Settings:
    """Build isolated Settings with short retry/recovery delays for tests ONLY."""
    base = get_settings()
    return base.model_copy(
        update={
            "redis_stream_key": f"hookrelay:test:deliveries:{suffix}",
            "redis_retry_zset_key": f"hookrelay:test:retries:{suffix}",
            "redis_consumer_group": "workers",
            "retry_base_seconds": 0.05,
            "retry_cap_seconds": 0.2,
            "retry_check_interval_seconds": 0.1,
            "xautoclaim_interval_seconds": 0.2,
            "xautoclaim_idle_ms": 300,
            "worker_claim_timeout_seconds": 1,
            "recovery_sweep_interval_seconds": 60.0,
        }
    )


async def _create_user_endpoint(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    deleted: bool = False,
) -> tuple[UUID, UUID]:
    async with session_factory() as db:
        user = User(
            email=f"p4_{uuid4().hex[:10]}@example.com",
            password_hash=hash_password("strong-password-123"),
        )
        db.add(user)
        await db.flush()

        endpoint = Endpoint(
            user_id=user.id,
            url="https://hooks.example.com/receiver",
            description="Phase 4 test endpoint",
            signing_secret_enc=encrypt_secret(generate_signing_secret(), settings.fernet_key),
            is_active=not deleted,
            deleted_at=datetime.now(UTC) if deleted else None,
        )
        db.add(endpoint)
        await db.commit()
        return user.id, endpoint.id


async def _create_event(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: UUID,
    endpoint_id: UUID,
    *,
    status: str = "pending",
    retry_count: int = 0,
    total_attempts: int = 0,
    max_attempts: int = 8,
    next_retry_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> UUID:
    async with session_factory() as db:
        event = Event(
            user_id=user_id,
            endpoint_id=endpoint_id,
            event_type="invoice.failed",
            payload={"invoice_id": f"inv_{uuid4().hex[:6]}"},
            status=status,
            retry_count=retry_count,
            total_attempts=total_attempts,
            max_attempts=max_attempts,
            next_retry_at=next_retry_at,
        )
        if updated_at is not None:
            event.updated_at = updated_at
        db.add(event)
        await db.commit()
        return event.id


async def _cleanup_user(session_factory: async_sessionmaker[AsyncSession], user_id: UUID) -> None:
    async with session_factory() as db:
        ev_ids = (
            await db.execute(select(Event.id).where(Event.user_id == user_id))
        ).scalars().all()
        if ev_ids:
            await db.execute(delete(DeliveryAttempt).where(DeliveryAttempt.event_id.in_(ev_ids)))
        await db.execute(delete(Event).where(Event.user_id == user_id))
        await db.execute(delete(Endpoint).where(Endpoint.user_id == user_id))
        await db.execute(delete(User).where(User.id == user_id))
        await db.commit()


async def _validator(_url: str, *, allow_http: bool = False) -> list[str]:
    return ["93.184.216.34"]


def _fail_transport(_ip: str) -> httpx.AsyncBaseTransport:
    return httpx.MockTransport(lambda req: httpx.Response(500, text="boom"))


def _ok_transport(_ip: str) -> httpx.AsyncBaseTransport:
    return httpx.MockTransport(lambda req: httpx.Response(200, text='{"ok":true}'))


async def test_backoff_zset_scheduling_and_atomic_lua_mover(
    async_engine: AsyncEngine,
) -> None:
    suffix = uuid4().hex[:10]
    settings = _make_test_settings(suffix)
    redis = create_redis_client(settings.redis_url, socket_timeout=10.0)
    session_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    user_id, endpoint_id = await _create_user_endpoint(session_factory, settings)
    event_id = await _create_event(session_factory, user_id, endpoint_id)

    try:
        await ensure_consumer_group(redis, settings.redis_stream_key, settings.redis_consumer_group)
        msg_id = await redis.xadd(settings.redis_stream_key, {"event_id": str(event_id)})

        before = datetime.now(UTC)
        outcome = await process_stream_message(
            redis=redis,
            session_factory=session_factory,
            settings=settings,
            stream_key=settings.redis_stream_key,
            group_name=settings.redis_consumer_group,
            message_id=msg_id,
            fields={"event_id": str(event_id)},
            url_validator=_validator,
            transport_factory=_fail_transport,
        )
        assert outcome == "retrying_scheduled"

        async with session_factory() as db:
            ev = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one()
            assert ev.status == "retrying"
            assert ev.retry_count == 1
            assert ev.total_attempts == 1
            assert ev.next_retry_at is not None
            # Short test backoff window: [0, 0.05s]
            assert before <= ev.next_retry_at <= before + timedelta(seconds=5)
            scheduled_epoch = ev.next_retry_at.timestamp()

        score = await redis.zscore(settings.redis_retry_zset_key, str(event_id))
        assert score is not None
        assert abs(float(score) - scheduled_epoch) < 0.05

        # Not due yet -> mover leaves it in ZSET
        assert (
            await move_due_retries(
                redis,
                settings.redis_retry_zset_key,
                settings.redis_stream_key,
                now_epoch=scheduled_epoch - 10.0,
            )
            == 0
        )
        assert await redis.zscore(settings.redis_retry_zset_key, str(event_id)) is not None

        # Drain original message via XREADGROUP so only newly moved message appears next
        await redis.xreadgroup(
            groupname=settings.redis_consumer_group,
            consumername="drain",
            streams={settings.redis_stream_key: ">"},
            count=10,
        )

        # Now due -> atomic Lua script removes from ZSET and pushes to Stream
        assert (
            await move_due_retries(
                redis,
                settings.redis_retry_zset_key,
                settings.redis_stream_key,
                now_epoch=scheduled_epoch + 1.0,
            )
            == 1
        )
        assert await redis.zscore(settings.redis_retry_zset_key, str(event_id)) is None

        # Second call cannot double-enqueue
        assert (
            await move_due_retries(
                redis,
                settings.redis_retry_zset_key,
                settings.redis_stream_key,
                now_epoch=scheduled_epoch + 1.0,
            )
            == 0
        )

        entries = await redis.xreadgroup(
            groupname=settings.redis_consumer_group,
            consumername="checker",
            streams={settings.redis_stream_key: ">"},
            count=10,
        )
        assert len(entries) == 1
        assert entries[0][1][0][1]["event_id"] == str(event_id)
    finally:
        await redis.delete(settings.redis_stream_key, settings.redis_retry_zset_key)
        await redis.aclose()
        await _cleanup_user(session_factory, user_id)


async def test_eighth_failure_dead_letter_and_replay_preserves_attempt_number(
    async_engine: AsyncEngine,
    client: AsyncClient,
) -> None:
    suffix = uuid4().hex[:10]
    settings = _make_test_settings(suffix)
    redis = create_redis_client(settings.redis_url, socket_timeout=10.0)
    session_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    user_id, endpoint_id = await _create_user_endpoint(session_factory, settings)
    del_user_id, del_endpoint_id = await _create_user_endpoint(
        session_factory, settings, deleted=True
    )
    event_id = await _create_event(session_factory, user_id, endpoint_id, max_attempts=8)
    delivering_id = await _create_event(
        session_factory, user_id, endpoint_id, status="delivering"
    )
    deleted_ep_ev_id = await _create_event(session_factory, del_user_id, del_endpoint_id)

    app.dependency_overrides[get_settings] = lambda: settings
    try:
        await ensure_consumer_group(redis, settings.redis_stream_key, settings.redis_consumer_group)

        # Attempts 1..7 fail -> retrying & scheduled in ZSET
        for attempt_num in range(1, 8):
            msg_id = await redis.xadd(settings.redis_stream_key, {"event_id": str(event_id)})
            outcome = await process_stream_message(
                redis=redis,
                session_factory=session_factory,
                settings=settings,
                stream_key=settings.redis_stream_key,
                group_name=settings.redis_consumer_group,
                message_id=msg_id,
                fields={"event_id": str(event_id)},
                url_validator=_validator,
                transport_factory=_fail_transport,
            )
            assert outcome == "retrying_scheduled"
            async with session_factory() as db:
                ev = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one()
                assert ev.status == "retrying"
                assert ev.retry_count == attempt_num
                assert ev.total_attempts == attempt_num
                assert ev.next_retry_at is not None

        # 8th failure -> dead_letter, no next_retry_at
        msg_id_8 = await redis.xadd(settings.redis_stream_key, {"event_id": str(event_id)})
        outcome_8 = await process_stream_message(
            redis=redis,
            session_factory=session_factory,
            settings=settings,
            stream_key=settings.redis_stream_key,
            group_name=settings.redis_consumer_group,
            message_id=msg_id_8,
            fields={"event_id": str(event_id)},
            url_validator=_validator,
            transport_factory=_fail_transport,
        )
        assert outcome_8 == "dead_letter"

        async with session_factory() as db:
            ev = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one()
            assert ev.status == "dead_letter"
            assert ev.retry_count == 8
            assert ev.total_attempts == 8
            assert ev.next_retry_at is None

        # Manual replay via API (JWT auth) — verify error cases first
        token = create_access_token(
            str(user_id),
            secret_key=settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
            expires_delta=timedelta(minutes=settings.jwt_expire_minutes),
        )
        del_token = create_access_token(
            str(del_user_id),
            secret_key=settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
            expires_delta=timedelta(minutes=settings.jwt_expire_minutes),
        )
        headers = {"Authorization": f"Bearer {token}"}

        # Override get_db so replay endpoints see rows committed by session_factory
        async def _override_committed_db():
            async with session_factory() as s:
                yield s

        from app.db.session import get_db

        prev_override = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = _override_committed_db
        try:
            # 404 missing event
            r_missing = await client.post(f"/api/v1/events/{uuid4()}/replay", headers=headers)
            assert r_missing.status_code == 404
            # 409 currently delivering
            r_deliv = await client.post(f"/api/v1/events/{delivering_id}/replay", headers=headers)
            assert r_deliv.status_code == 409
            # 409 deleted endpoint
            r_deleted = await client.post(
                f"/api/v1/events/{deleted_ep_ev_id}/replay",
                headers={"Authorization": f"Bearer {del_token}"},
            )
            assert r_deleted.status_code == 409

            # 202 replay resets retry_count ONLY, keeps total_attempts == 8
            r_replay = await client.post(f"/api/v1/events/{event_id}/replay", headers=headers)
        finally:
            if prev_override is not None:
                app.dependency_overrides[get_db] = prev_override
            else:
                app.dependency_overrides.pop(get_db, None)

        assert r_replay.status_code == 202
        assert r_replay.json() == {
            "id": str(event_id),
            "status": "pending",
            "retry_count": 0,
            "total_attempts": 8,
        }
        # Stale ZSET entry removed by replay
        assert await redis.zscore(settings.redis_retry_zset_key, str(event_id)) is None

        # Process replayed event (9th attempt succeeds!)
        replay_msg_id = await redis.xadd(settings.redis_stream_key, {"event_id": str(event_id)})
        outcome_9 = await process_stream_message(
            redis=redis,
            session_factory=session_factory,
            settings=settings,
            stream_key=settings.redis_stream_key,
            group_name=settings.redis_consumer_group,
            message_id=replay_msg_id,
            fields={"event_id": str(event_id)},
            url_validator=_validator,
            transport_factory=_ok_transport,
        )
        assert outcome_9 == "delivered"

        async with session_factory() as db:
            ev = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one()
            assert ev.status == "delivered"
            assert ev.retry_count == 1
            assert ev.total_attempts == 9

            attempt_nums = (
                await db.execute(
                    select(DeliveryAttempt.attempt_number)
                    .where(DeliveryAttempt.event_id == event_id)
                    .order_by(DeliveryAttempt.attempt_number)
                )
            ).scalars().all()
            assert attempt_nums == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    finally:
        app.dependency_overrides.pop(get_settings, None)
        await redis.delete(settings.redis_stream_key, settings.redis_retry_zset_key)
        await redis.aclose()
        await _cleanup_user(session_factory, user_id)
        await _cleanup_user(session_factory, del_user_id)


async def test_db_recovery_sweep_schedules_null_next_retry_and_heals_state(
    async_engine: AsyncEngine,
) -> None:
    suffix = uuid4().hex[:10]
    settings = _make_test_settings(suffix)
    redis = create_redis_client(settings.redis_url, socket_timeout=10.0)
    session_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    user_id, endpoint_id = await _create_user_endpoint(session_factory, settings)

    now = datetime.now(UTC)
    legacy_null_id = await _create_event(
        session_factory,
        user_id,
        endpoint_id,
        status="retrying",
        retry_count=2,
        total_attempts=2,
        next_retry_at=None,
    )
    legacy_exhausted_id = await _create_event(
        session_factory,
        user_id,
        endpoint_id,
        status="retrying",
        retry_count=8,
        total_attempts=8,
        max_attempts=8,
        next_retry_at=None,
    )
    stuck_pending_id = await _create_event(
        session_factory,
        user_id,
        endpoint_id,
        status="pending",
        updated_at=now - timedelta(seconds=10),
    )
    stuck_delivering_id = await _create_event(
        session_factory,
        user_id,
        endpoint_id,
        status="delivering",
        updated_at=now - timedelta(seconds=10),
    )
    overdue_retrying_id = await _create_event(
        session_factory,
        user_id,
        endpoint_id,
        status="retrying",
        retry_count=1,
        total_attempts=1,
        next_retry_at=now - timedelta(seconds=5),
    )
    future_retrying_id = await _create_event(
        session_factory,
        user_id,
        endpoint_id,
        status="retrying",
        retry_count=1,
        total_attempts=1,
        next_retry_at=now + timedelta(seconds=300),
    )

    try:
        await ensure_consumer_group(redis, settings.redis_stream_key, settings.redis_consumer_group)
        stats = await run_db_recovery_sweep(redis, session_factory, settings, now=now)
        assert stats.unscheduled_retrying >= 1
        assert stats.exhausted_retrying_dead_lettered >= 1
        assert stats.stuck_pending_enqueued >= 1
        assert stats.stuck_delivering_enqueued >= 1
        assert stats.overdue_retrying_enqueued >= 1
        assert stats.future_retrying_healed >= 1

        async with session_factory() as db:
            legacy_row = (
                await db.execute(select(Event).where(Event.id == legacy_null_id))
            ).scalar_one()
            assert legacy_row.status == "retrying"
            assert legacy_row.next_retry_at is not None

            exhausted_row = (
                await db.execute(select(Event).where(Event.id == legacy_exhausted_id))
            ).scalar_one()
            assert exhausted_row.status == "dead_letter"
            assert exhausted_row.next_retry_at is None

        # Scheduled in ZSET
        assert await redis.zscore(settings.redis_retry_zset_key, str(legacy_null_id)) is not None
        future_score = await redis.zscore(settings.redis_retry_zset_key, str(future_retrying_id))
        assert future_score is not None

        # Stuck/overdue IDs pushed onto stream
        entries = await redis.xreadgroup(
            groupname=settings.redis_consumer_group,
            consumername="sweep-check",
            streams={settings.redis_stream_key: ">"},
            count=20,
        )
        enqueued_ids = {fields["event_id"] for _s, msgs in entries for _mid, fields in msgs}
        assert str(stuck_pending_id) in enqueued_ids
        assert str(stuck_delivering_id) in enqueued_ids
        assert str(overdue_retrying_id) in enqueued_ids

        # Second sweep sees zero unscheduled/exhausted retrying rows left
        stats2 = await run_db_recovery_sweep(redis, session_factory, settings, now=now)
        assert stats2.unscheduled_retrying == 0
        assert stats2.exhausted_retrying_dead_lettered == 0
    finally:
        await redis.delete(settings.redis_stream_key, settings.redis_retry_zset_key)
        await redis.aclose()
        await _cleanup_user(session_factory, user_id)


async def test_recovery_after_killing_worker_subprocess_mid_delivery(
    async_engine: AsyncEngine,
) -> None:
    suffix = uuid4().hex[:10]
    settings = _make_test_settings(suffix)
    redis = create_redis_client(settings.redis_url, socket_timeout=10.0)
    session_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    user_id, endpoint_id = await _create_user_endpoint(session_factory, settings)
    event_id = await _create_event(session_factory, user_id, endpoint_id)

    # Worker A subprocess claims the event and hangs mid-delivery until killed
    worker_a_code = """
import asyncio, os, sys
import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.core.config import get_settings
from app.core.rate_limit import create_redis_client
from app.db.session import build_async_engine_config
from app.worker.consumer import process_stream_message

async def main():
    stream_key = os.environ["TEST_STREAM_KEY"]
    group = os.environ["TEST_GROUP"]
    zset_key = os.environ["TEST_ZSET_KEY"]
    base = get_settings()
    settings = base.model_copy(update={
        "redis_stream_key": stream_key,
        "redis_consumer_group": group,
        "redis_retry_zset_key": zset_key,
        "worker_claim_timeout_seconds": 1,
    })
    url, connect_args = build_async_engine_config(settings.database_url)
    engine = create_async_engine(url, connect_args=connect_args, pool_pre_ping=True)
    sf = async_sessionmaker(bind=engine, expire_on_commit=False)
    redis = create_redis_client(settings.redis_url, socket_timeout=10.0)
    entries = await redis.xreadgroup(group, "worker-a", {stream_key: ">"}, count=1, block=5000)
    msg_id, fields = entries[0][1][0]

    async def _val(_u, *, allow_http=False):
        return ["93.184.216.34"]

    class _HangingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            print(f"MID_DELIVERY:{fields['event_id']}", flush=True)
            await asyncio.sleep(30.0)
            return httpx.Response(200)

    await process_stream_message(
        redis=redis,
        session_factory=sf,
        settings=settings,
        stream_key=stream_key,
        group_name=group,
        message_id=msg_id,
        fields=fields,
        url_validator=_val,
        transport_factory=lambda _ip: _HangingTransport(),
    )

asyncio.run(main())
"""
    proc: subprocess.Popen[str] | None = None
    try:
        await ensure_consumer_group(redis, settings.redis_stream_key, settings.redis_consumer_group)
        await redis.xadd(settings.redis_stream_key, {"event_id": str(event_id)})

        env = os.environ.copy()
        env["TEST_STREAM_KEY"] = settings.redis_stream_key
        env["TEST_GROUP"] = settings.redis_consumer_group
        env["TEST_ZSET_KEY"] = settings.redis_retry_zset_key

        proc = subprocess.Popen(
            [sys.executable, "-c", worker_a_code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )

        # Wait until Worker A is actively stuck mid-delivery
        assert proc.stdout is not None
        deadline = time.monotonic() + 20.0
        saw_mid_delivery = False
        while time.monotonic() < deadline:
            line = await asyncio.to_thread(proc.stdout.readline)
            if not line:
                break
            if f"MID_DELIVERY:{event_id}" in line:
                saw_mid_delivery = True
                break
        if not saw_mid_delivery:
            stderr_out = proc.stderr.read() if proc.stderr else ""
            raise AssertionError(f"Worker A did not enter mid-delivery: {stderr_out}")

        # Confirm mid-delivery state in Postgres and Redis PEL
        async with session_factory() as db:
            ev = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one()
            assert ev.status == "delivering"
        pending_info = await redis.xpending(
            settings.redis_stream_key, settings.redis_consumer_group
        )
        assert int(pending_info["pending"]) == 1

        # Hard-kill Worker A mid-delivery
        proc.kill()
        await asyncio.to_thread(proc.wait, 5.0)
        proc = None

        # Wait past short test claim timeout (1s) and XAUTOCLAIM min_idle_ms (300ms)
        await asyncio.sleep(1.3)

        # Worker B runs XAUTOCLAIM loop and recovers the orphaned message
        stop_event = asyncio.Event()
        reclaim_task = asyncio.create_task(
            run_xautoclaim_loop(
                redis=redis,
                session_factory=session_factory,
                settings=settings,
                stop_event=stop_event,
                consumer_id="worker-b",
                url_validator=_validator,
                transport_factory=_ok_transport,
            )
        )

        recovered = False
        poll_deadline = time.monotonic() + 10.0
        while time.monotonic() < poll_deadline:
            async with session_factory() as db:
                ev = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one()
                if ev.status == "delivered":
                    recovered = True
                    break
            await asyncio.sleep(0.2)

        stop_event.set()
        await asyncio.wait_for(reclaim_task, timeout=5.0)
        assert recovered, "Worker B failed to recover event after Worker A was killed"

        async with session_factory() as db:
            ev = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one()
            assert ev.status == "delivered"
            assert ev.total_attempts == 1
            attempts = (
                await db.execute(
                    select(DeliveryAttempt).where(DeliveryAttempt.event_id == event_id)
                )
            ).scalars().all()
            assert len(attempts) == 1
            assert attempts[0].attempt_number == 1
            assert attempts[0].response_status == 200

        pending_after = await redis.xpending(
            settings.redis_stream_key, settings.redis_consumer_group
        )
        assert int(pending_after["pending"]) == 0
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
        await redis.delete(settings.redis_stream_key, settings.redis_retry_zset_key)
        await redis.aclose()
        await _cleanup_user(session_factory, user_id)
