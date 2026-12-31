from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from app.core.rate_limit import check_rate_limit
from app.core.security import decrypt_secret, encrypt_secret, generate_signing_secret


class _FakePipeline:
    def __init__(self, store: dict[str, int]) -> None:
        self._store = store
        self._ops: list[tuple[str, str, int, bool]] = []

    async def __aenter__(self) -> "_FakePipeline":
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    def incr(self, key: str) -> None:
        self._ops.append(("incr", key, 0, False))

    def expire(self, key: str, seconds: int, nx: bool = False) -> None:
        self._ops.append(("expire", key, seconds, nx))

    async def execute(self) -> list[object]:
        results: list[object] = []
        for op, key, seconds, nx in self._ops:
            if op == "incr":
                self._store[key] = self._store.get(key, 0) + 1
                results.append(self._store[key])
            elif op == "expire":
                assert seconds == 60
                assert nx is True
                results.append(True)
        return results


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, int] = {}

    def pipeline(self, transaction: bool = True) -> _FakePipeline:
        assert transaction is True
        return _FakePipeline(self.store)


def test_signing_secret_format_and_fernet_round_trip() -> None:
    key = Fernet.generate_key().decode("ascii")
    raw_secret = generate_signing_secret()

    assert raw_secret.startswith("whsec_")
    assert len(raw_secret) == 38

    encrypted = encrypt_secret(raw_secret, key)
    assert encrypted != raw_secret
    assert raw_secret not in encrypted
    assert decrypt_secret(encrypted, key) == raw_secret


def test_fernet_rejects_invalid_or_wrong_key() -> None:
    key_1 = Fernet.generate_key().decode("ascii")
    key_2 = Fernet.generate_key().decode("ascii")
    encrypted = encrypt_secret("whsec_secret_value", key_1)

    with pytest.raises(ValueError, match="Unable to decrypt"):
        decrypt_secret(encrypted, key_2)

    with pytest.raises(ValueError, match="Invalid FERNET_KEY"):
        encrypt_secret("whsec_secret_value", "not-a-valid-fernet-key")

    with pytest.raises(ValueError, match="Unable to decrypt"):
        decrypt_secret("corrupted-ciphertext", key_1)


async def test_check_rate_limit_enforces_fixed_window_boundary() -> None:
    redis = _FakeRedis()
    key_id = uuid4()

    r1 = await check_rate_limit(redis, key_id, limit_per_min=2, now_epoch=125)
    r2 = await check_rate_limit(redis, key_id, limit_per_min=2, now_epoch=126)
    r3 = await check_rate_limit(redis, key_id, limit_per_min=2, now_epoch=127)
    next_window = await check_rate_limit(redis, key_id, limit_per_min=2, now_epoch=180)

    assert r1.allowed is True and r1.remaining == 1 and r1.retry_after == 55
    assert r2.allowed is True and r2.remaining == 0 and r2.retry_after == 54
    assert r3.allowed is False and r3.remaining == 0 and r3.retry_after == 53
    assert next_window.allowed is True and next_window.remaining == 1
