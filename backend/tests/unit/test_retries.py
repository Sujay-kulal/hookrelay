import random
from typing import Any

import pytest

from app.core.config import Settings
from app.worker.retry_scheduler import (
    calculate_backoff_seconds,
    move_due_retries,
    reclaim_pending_messages,
)


def test_calculate_backoff_progression_and_cap() -> None:
    expected_caps = {
        1: 60.0,
        2: 120.0,
        3: 240.0,
        4: 480.0,
        5: 960.0,
        6: 1920.0,
        7: 3600.0,  # Capped from raw 60 * 64 = 3840s
        8: 3600.0,
    }
    rng = random.Random(42)
    for attempt, expected_max in expected_caps.items():
        samples = [
            calculate_backoff_seconds(
                attempt,
                base_seconds=60.0,
                cap_seconds=3600.0,
                rng=rng,
            )
            for _ in range(50)
        ]
        assert all(0.0 <= s <= expected_max for s in samples)
        assert max(samples) > expected_max * 0.5


def test_calculate_backoff_full_jitter_deterministic_and_short_delays() -> None:
    rng1 = random.Random(123)
    rng2 = random.Random(123)
    delay = calculate_backoff_seconds(2, base_seconds=0.05, cap_seconds=0.2, rng=rng1)
    assert delay == pytest.approx(rng2.uniform(0.0, 0.1))
    assert 0.0 <= delay <= 0.1


def test_calculate_backoff_zero_or_invalid_inputs() -> None:
    assert calculate_backoff_seconds(1, base_seconds=0.0, cap_seconds=10.0) == 0.0
    assert calculate_backoff_seconds(1, base_seconds=60.0, cap_seconds=0.0) == 0.0
    with pytest.raises(ValueError, match="retry_count"):
        calculate_backoff_seconds(0)
    with pytest.raises(ValueError, match="base_seconds"):
        calculate_backoff_seconds(1, base_seconds=-1.0)
    with pytest.raises(ValueError, match="cap_seconds"):
        calculate_backoff_seconds(1, cap_seconds=-1.0)


def test_phase_4_production_defaults() -> None:
    settings = Settings(
        database_url="postgresql://user:pass@localhost/db",
        redis_url="redis://localhost:6379",
        jwt_secret_key="x" * 32,
        fernet_key="fake-key",
    )
    assert settings.redis_retry_zset_key == "hookrelay:retries"
    assert settings.redis_stream_maxlen == 10_000
    assert settings.retry_base_seconds == 60.0
    assert settings.retry_cap_seconds == 3600.0
    assert settings.retry_check_interval_seconds == 15.0
    assert settings.xautoclaim_interval_seconds == 60.0
    assert settings.xautoclaim_idle_ms == 60_000
    assert settings.recovery_sweep_interval_seconds == 900.0
    assert settings.worker_claim_timeout_seconds == 60


class _FakeScript:
    def __init__(self, calls: list[dict[str, Any]], return_value: int) -> None:
        self.calls = calls
        self.return_value = return_value

    async def __call__(self, *, keys: list[str], args: list[str]) -> int:
        self.calls.append({"keys": keys, "args": args})
        return self.return_value


class _FakeRedisMover:
    def __init__(self, due_ids: list[str], moved_count: int = 0) -> None:
        self.due_ids = due_ids
        self.moved_count = moved_count
        self.zrange_calls = 0
        self.script_calls: list[dict[str, Any]] = []
        self.xautoclaim_response: tuple[Any, ...] = ("0-0", [], [])

    async def zrangebyscore(
        self,
        key: str,
        min: str,  # noqa: A002
        max: float,  # noqa: A002
        start: int = 0,
        num: int = 50,
    ) -> list[str]:
        self.zrange_calls += 1
        return list(self.due_ids)

    def register_script(self, _lua: str) -> _FakeScript:
        return _FakeScript(self.script_calls, self.moved_count)

    async def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int = 10,
    ) -> tuple[Any, ...]:
        return self.xautoclaim_response


async def test_move_due_retries_skips_lua_when_empty() -> None:
    redis = _FakeRedisMover(due_ids=[])
    moved = await move_due_retries(
        redis,
        "hookrelay:retries",
        "hookrelay:deliveries",
        now_epoch=1000.0,
    )
    assert moved == 0
    assert redis.zrange_calls == 1
    assert redis.script_calls == []


async def test_move_due_retries_invokes_lua_when_due() -> None:
    redis = _FakeRedisMover(due_ids=["evt-1", "evt-2"], moved_count=2)
    moved = await move_due_retries(
        redis,
        "hookrelay:retries",
        "hookrelay:deliveries",
        now_epoch=1000.0,
        maxlen=10_000,
    )
    assert moved == 2
    assert redis.zrange_calls == 1
    assert redis.script_calls == [
        {
            "keys": ["hookrelay:retries", "hookrelay:deliveries"],
            "args": ["10000", "evt-1", "evt-2"],
        }
    ]


async def test_reclaim_pending_messages_handles_2_and_3_tuples() -> None:
    redis = _FakeRedisMover(due_ids=[])
    redis.xautoclaim_response = ("0-0", [("1-0", {"event_id": "a"})], ["0-9"])
    msgs = await reclaim_pending_messages(
        redis,
        stream_key="s",
        group_name="g",
        consumer_id="c1",
        min_idle_ms=500,
    )
    assert msgs == [("1-0", {"event_id": "a"})]

    redis.xautoclaim_response = ("0-0", [("2-0", {"event_id": "b"})])
    msgs2 = await reclaim_pending_messages(
        redis,
        stream_key="s",
        group_name="g",
        consumer_id="c1",
        min_idle_ms=500,
    )
    assert msgs2 == [("2-0", {"event_id": "b"})]
