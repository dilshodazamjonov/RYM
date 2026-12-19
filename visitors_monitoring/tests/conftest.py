"""Shared test fixtures. Tests need no GPU, database, network, footage or weights."""

import os
from pathlib import Path

import pytest

from delever_visitors.core.settings import ENV_PREFIX

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(autouse=True)
def _isolate_settings_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the developer's DELEVER_VISITORS_* variables from every test."""
    for name in list(os.environ):
        if name.upper().startswith(ENV_PREFIX):
            monkeypatch.delenv(name)


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR
