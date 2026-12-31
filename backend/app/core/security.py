import hashlib
import hmac
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from cryptography.fernet import Fernet, InvalidToken
from jwt.exceptions import InvalidTokenError
from pwdlib import PasswordHash
from pwdlib.exceptions import PwdlibError
from pwdlib.hashers.argon2 import Argon2Hasher

API_KEY_PREFIX = "hr_live_"
KEY_PREFIX_LENGTH = 12
WEBHOOK_SECRET_PREFIX = "whsec_"

_password_hash = PasswordHash((Argon2Hasher(),))
_DUMMY_HASH = _password_hash.hash("hookrelay-dummy-password-for-timing-mitigation")


class TokenError(Exception):
    """Raised when a JWT access token cannot be verified or decoded."""


def hash_password(password: str) -> str:
    """Hash a plaintext password with Argon2id."""
    return _password_hash.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hash.verify(plain_password, hashed_password)
    except PwdlibError:
        return False


def verify_dummy_password(plain_password: str) -> None:
    """Run constant-cost verification when an email lookup misses to reduce timing leaks."""
    verify_password(plain_password, _DUMMY_HASH)


def create_access_token(
    subject: str,
    secret_key: str,
    algorithm: str = "HS256",
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed JWT access token for the given subject."""
    now = datetime.now(UTC)
    expire = now + (expires_delta if expires_delta is not None else timedelta(minutes=30))
    payload: dict[str, Any] = {
        "sub": subject,
        "iat": now,
        "exp": expire,
    }
    return jwt.encode(payload, secret_key, algorithm=algorithm)


def decode_access_token(
    token: str,
    secret_key: str,
    algorithm: str = "HS256",
) -> dict[str, Any]:
    """Decode and validate a signed JWT access token."""
    try:
        return jwt.decode(
            token,
            secret_key,
            algorithms=[algorithm],
            options={"require": ["sub", "exp"]},
        )
    except InvalidTokenError as exc:
        raise TokenError("Invalid or expired access token") from exc


def hash_api_key(raw_key: str) -> str:
    """Compute the SHA-256 hex digest of a raw API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    """Generate a new API key and return (raw_key, key_prefix, key_hash)."""
    raw_key = f"{API_KEY_PREFIX}{secrets.token_hex(16)}"
    key_prefix = raw_key[:KEY_PREFIX_LENGTH]
    key_hash = hash_api_key(raw_key)
    return raw_key, key_prefix, key_hash


def generate_signing_secret() -> str:
    """Generate a new webhook endpoint HMAC signing secret."""
    return f"{WEBHOOK_SECRET_PREFIX}{secrets.token_hex(16)}"


def _build_fernet(fernet_key: str) -> Fernet:
    try:
        return Fernet(fernet_key.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise ValueError("Invalid FERNET_KEY format") from exc


def encrypt_secret(plaintext: str, fernet_key: str) -> str:
    """Encrypt a webhook signing secret with Fernet for storage at rest."""
    fernet = _build_fernet(fernet_key)
    return fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str, fernet_key: str) -> str:
    """Decrypt a Fernet-encrypted webhook signing secret."""
    fernet = _build_fernet(fernet_key)
    try:
        return fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeEncodeError, UnicodeDecodeError) as exc:
        raise ValueError("Unable to decrypt signing secret") from exc


def sign_webhook_payload(
    raw_body: bytes,
    secret: str,
    *,
    timestamp: int | None = None,
) -> tuple[int, str]:
    """Compute HMAC-SHA256 webhook signature header value (t=<ts>,v1=<hex>)."""
    ts = int(time.time()) if timestamp is None else timestamp
    signed_content = f"{ts}.".encode("ascii") + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed_content, hashlib.sha256).hexdigest()
    return ts, f"t={ts},v1={digest}"


def verify_webhook_signature(
    raw_body: bytes,
    secret: str,
    signature_header: str,
    *,
    tolerance_seconds: int = 300,
    now_epoch: int | None = None,
) -> bool:
    """Verify an X-HookRelay-Signature header using constant-time comparison."""
    parts: dict[str, str] = {}
    for item in signature_header.split(","):
        if "=" not in item:
            return False
        key, value = item.split("=", 1)
        parts[key.strip()] = value.strip()

    ts_raw = parts.get("t")
    sig = parts.get("v1")
    if not ts_raw or not sig:
        return False

    try:
        ts = int(ts_raw)
    except ValueError:
        return False

    current = int(time.time()) if now_epoch is None else now_epoch
    if abs(current - ts) > tolerance_seconds:
        return False

    _, expected = sign_webhook_payload(raw_body, secret, timestamp=ts)
    expected_sig = expected.split("v1=", 1)[1]
    return hmac.compare_digest(sig, expected_sig)
