"""Import boundaries, checked in fresh interpreters.

* Domain modules never pull in FastAPI, SQLAlchemy or database drivers.
* Importing the API, persistence or CLI modules loads no database driver
  (psycopg), opens no connection and touches no GPU / vision library.
"""

import subprocess
import sys

import pytest

FORBIDDEN_IN_DOMAIN = ("fastapi", "sqlalchemy", "psycopg", "alembic", "starlette")
HEAVY_LIBRARIES = ("psycopg", "torch", "cv2", "ultralytics", "numpy")


def imported_modules(module: str) -> set[str]:
    code = f"import sys, {module}; print('\\n'.join(sorted(sys.modules)))"
    completed = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    )
    return set(completed.stdout.split())


@pytest.mark.parametrize(
    "module",
    [
        "delever_visitors.domain.events",
        "delever_visitors.domain.runs",
        "delever_visitors.domain.queries",
        "delever_visitors.domain.event_batches",
        "delever_visitors.domain.analytics.projection",
        "delever_visitors.domain.analytics.timeseries",
        "delever_visitors.domain.analytics.scope",
        "delever_visitors.domain.actions",
        "delever_visitors.domain.media",
        "delever_visitors.domain.visitor_records",
        "delever_visitors.domain.analytics.visitor_streams",
        "delever_visitors.domain.analytics.session_board",
    ],
)
def test_domain_is_framework_independent(module: str) -> None:
    loaded = imported_modules(module)

    assert not {name for name in loaded if name.split(".")[0] in FORBIDDEN_IN_DOMAIN}


@pytest.mark.parametrize(
    "module",
    [
        "delever_visitors.api.app",
        "delever_visitors.infrastructure.database.repositories",
        "delever_visitors.cli.import_table_events",
        "delever_visitors.cli.import_visitor_events",
        "delever_visitors.application.analytics",
        "delever_visitors.application.replay",
        "delever_visitors.application.visitor_analytics",
    ],
)
def test_backend_imports_load_no_driver_or_gpu_library(module: str) -> None:
    loaded = imported_modules(module)

    assert not {name for name in loaded if name.split(".")[0] in HEAVY_LIBRARIES}


def test_event_mapping_needs_no_sqlalchemy() -> None:
    loaded = imported_modules("delever_visitors.infrastructure.database.event_mapping")

    assert "sqlalchemy" not in loaded
