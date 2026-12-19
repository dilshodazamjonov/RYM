"""Stage 2 database settings (pool and timeout options)."""

import pytest
from pydantic import ValidationError

from delever_visitors.core.settings import ENV_PREFIX, Settings


def test_database_defaults() -> None:
    settings = Settings()

    assert settings.database_url is None
    assert settings.database_pool_size == 5
    assert settings.database_max_overflow == 5
    assert settings.database_connect_timeout_s == 5


def test_database_options_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(f"{ENV_PREFIX}DATABASE_POOL_SIZE", "10")
    monkeypatch.setenv(f"{ENV_PREFIX}DATABASE_MAX_OVERFLOW", "0")
    monkeypatch.setenv(f"{ENV_PREFIX}DATABASE_CONNECT_TIMEOUT_S", "15")

    settings = Settings()

    assert settings.database_pool_size == 10
    assert settings.database_max_overflow == 0
    assert settings.database_connect_timeout_s == 15


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_pool_size", 0),
        ("database_pool_size", 51),
        ("database_max_overflow", -1),
        ("database_connect_timeout_s", 0),
        ("database_connect_timeout_s", 61),
    ],
)
def test_invalid_database_options(field: str, value: int) -> None:
    with pytest.raises(ValidationError, match=field):
        Settings.model_validate({field: value})


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://delever:pw@localhost:5432/delever_visitors",
        "postgresql+psycopg://delever:pw@localhost:5432/delever_visitors",
    ],
)
def test_postgres_urls_are_accepted(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(f"{ENV_PREFIX}DATABASE_URL", url)

    settings = Settings()

    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == url
