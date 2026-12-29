import ssl

import pytest

from app.db.session import build_async_engine_config


def test_converts_plain_postgresql_url_with_ssl() -> None:
    url, connect_args = build_async_engine_config(
        "postgresql://user:secret@ep-cool-123.us-east-2.aws.neon.tech/hookrelay"
    )

    assert url == "postgresql+asyncpg://user:secret@ep-cool-123.us-east-2.aws.neon.tech/hookrelay"
    assert isinstance(connect_args["ssl"], ssl.SSLContext)


def test_converts_postgres_alias_url_with_ssl() -> None:
    url, connect_args = build_async_engine_config(
        "postgres://user:secret@ep-cool-123.us-east-2.aws.neon.tech/hookrelay"
    )

    assert url == "postgresql+asyncpg://user:secret@ep-cool-123.us-east-2.aws.neon.tech/hookrelay"
    assert isinstance(connect_args["ssl"], ssl.SSLContext)


def test_strips_sslmode_and_channel_binding_while_preserving_other_params() -> None:
    url, connect_args = build_async_engine_config(
        "postgresql://user:secret@ep-cool-123.neon.tech/hookrelay"
        "?sslmode=require&channel_binding=require&application_name=hookrelay"
    )

    assert url == (
        "postgresql+asyncpg://user:secret@ep-cool-123.neon.tech/hookrelay"
        "?application_name=hookrelay"
    )
    assert isinstance(connect_args["ssl"], ssl.SSLContext)


def test_allows_explicit_sslmode_disable() -> None:
    url, connect_args = build_async_engine_config(
        "postgresql://postgres:postgres@localhost:5432/hookrelay_test?sslmode=disable"
    )

    assert url == "postgresql+asyncpg://postgres:postgres@localhost:5432/hookrelay_test"
    assert connect_args["ssl"] is False


def test_preserves_asyncpg_scheme_with_ssl() -> None:
    url, connect_args = build_async_engine_config(
        "postgresql+asyncpg://user:secret@ep-cool-123.neon.tech/hookrelay"
    )

    assert url == "postgresql+asyncpg://user:secret@ep-cool-123.neon.tech/hookrelay"
    assert isinstance(connect_args["ssl"], ssl.SSLContext)


def test_maps_verify_ca_sslmode_without_disabling_hostname_verification() -> None:
    url, connect_args = build_async_engine_config(
        "postgresql://user:secret@ep-cool-123.neon.tech/hookrelay?sslmode=verify-ca"
    )

    assert url == "postgresql+asyncpg://user:secret@ep-cool-123.neon.tech/hookrelay"
    assert connect_args["ssl"] == "verify-ca"


def test_rejects_unsupported_database_scheme() -> None:
    with pytest.raises(ValueError, match="Unsupported database URL scheme"):
        build_async_engine_config("mysql://user:pass@localhost/db")
