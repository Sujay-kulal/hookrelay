import hashlib
from datetime import timedelta
from uuid import uuid4

import pytest

from app.core.security import (
    TokenError,
    create_access_token,
    decode_access_token,
    generate_api_key,
    hash_api_key,
    hash_password,
    verify_password,
)

TEST_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


def test_password_hashing_uses_argon2id_and_verifies() -> None:
    hashed = hash_password("strong-password-123")

    assert hashed.startswith("$argon2id$")
    assert verify_password("strong-password-123", hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password("strong-password-123", "not-a-valid-hash") is False


def test_jwt_create_and_decode_round_trip() -> None:
    user_id = uuid4()
    token = create_access_token(
        subject=str(user_id),
        secret_key=TEST_SECRET,
        algorithm="HS256",
        expires_delta=timedelta(minutes=30),
    )

    payload = decode_access_token(token, secret_key=TEST_SECRET, algorithm="HS256")
    assert payload["sub"] == str(user_id)
    assert "exp" in payload


def test_jwt_rejects_expired_or_tampered_tokens() -> None:
    user_id = uuid4()
    expired = create_access_token(
        subject=str(user_id),
        secret_key=TEST_SECRET,
        algorithm="HS256",
        expires_delta=timedelta(seconds=-5),
    )

    with pytest.raises(TokenError):
        decode_access_token(expired, secret_key=TEST_SECRET, algorithm="HS256")

    valid = create_access_token(
        subject=str(user_id),
        secret_key=TEST_SECRET,
        algorithm="HS256",
        expires_delta=timedelta(minutes=5),
    )
    with pytest.raises(TokenError):
        decode_access_token(
            valid,
            secret_key="wrong-secret-0123456789abcdef012345",
            algorithm="HS256",
        )


def test_generate_api_key_format_prefix_and_sha256_hash() -> None:
    raw_1, prefix_1, hash_1 = generate_api_key()
    raw_2, prefix_2, hash_2 = generate_api_key()

    assert raw_1.startswith("hr_live_")
    assert len(raw_1) == 40
    assert prefix_1 == raw_1[:12]
    assert len(prefix_1) == 12
    assert hash_1 == hashlib.sha256(raw_1.encode("utf-8")).hexdigest()
    assert hash_api_key(raw_1) == hash_1
    assert len(hash_1) == 64
    assert raw_1 != raw_2
    assert hash_1 != hash_2
