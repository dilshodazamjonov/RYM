"""Analysis run model and lifecycle rules."""

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from delever_visitors.core.errors import InvalidRunTransitionError, RunNotWritableError
from delever_visitors.domain.runs import (
    ALLOWED_RUN_TRANSITIONS,
    INGESTIBLE_RUN_STATUSES,
    MAX_RUN_METADATA_BYTES,
    TERMINAL_RUN_STATUSES,
    AnalysisRun,
    NewRun,
    RunMode,
    RunStatus,
    RunUpdate,
    ensure_run_accepts_events,
    plan_run_update,
)

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)


def make_run(status: RunStatus = RunStatus.CREATED, **overrides: Any) -> AnalysisRun:
    data: dict[str, Any] = {
        "run_id": "demo1",
        "mode": "recorded",
        "status": status,
        "created_at": NOW,
        "updated_at": NOW,
    }
    data.update(overrides)
    return AnalysisRun.model_validate(data)


# --- Model validation ---------------------------------------------------------------


def test_new_run_defaults() -> None:
    run = NewRun(run_id="demo1", mode=RunMode.RECORDED)

    assert run.started_at_utc is None
    assert run.duration_ms is None
    assert run.metadata == {}


def test_start_time_is_normalised_to_utc() -> None:
    tashkent = timezone(timedelta(hours=5))
    local_start = datetime(2026, 12, 19, 12, 0, tzinfo=tashkent)

    run = NewRun.model_validate({"run_id": "live1", "mode": "live", "started_at_utc": local_start})

    assert run.started_at_utc == datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    assert run.started_at_utc is not None
    assert run.started_at_utc.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "overrides",
    [
        {"started_at_utc": datetime(2026, 12, 19, 12, 0)},  # naive
        {"mode": "replay"},
        {"run_id": "has space"},
        {"run_id": ""},
        {"duration_ms": -1},
        {"duration_ms": 1.5},
        {"duration_ms": True},
        {"unknown": "field"},
    ],
)
def test_invalid_new_run(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        NewRun.model_validate({"run_id": "demo1", "mode": "recorded", **overrides})


def test_metadata_size_is_bounded() -> None:
    too_big = {"note": "x" * MAX_RUN_METADATA_BYTES}

    with pytest.raises(ValidationError, match="metadata"):
        NewRun.model_validate({"run_id": "demo1", "mode": "recorded", "metadata": too_big})


def test_structured_metadata_is_kept() -> None:
    metadata = {"source_file": "sample.mp4", "cameras": ["hall", "door"], "fps": 25}

    run = NewRun.model_validate({"run_id": "demo1", "mode": "recorded", "metadata": metadata})

    assert run.metadata == metadata


def test_bookkeeping_times_must_be_aware() -> None:
    with pytest.raises(ValidationError):
        make_run(created_at=datetime(2026, 12, 19, 10, 0))


# --- Transitions --------------------------------------------------------------------

ALL_PAIRS = [(current, requested) for current in RunStatus for requested in RunStatus]


@pytest.mark.parametrize(("current", "requested"), ALL_PAIRS)
def test_status_transition_table(current: RunStatus, requested: RunStatus) -> None:
    run = make_run(current)
    update = RunUpdate(status=requested)

    if requested == current:
        assert plan_run_update(run, update).is_empty
    elif requested in ALLOWED_RUN_TRANSITIONS[current]:
        assert plan_run_update(run, update).status is requested
    else:
        with pytest.raises(InvalidRunTransitionError) as excinfo:
            plan_run_update(run, update)
        assert excinfo.value.current == current.value
        assert excinfo.value.requested == requested.value


def test_terminal_statuses_allow_no_transition() -> None:
    for status in TERMINAL_RUN_STATUSES:
        assert ALLOWED_RUN_TRANSITIONS[status] == frozenset()


def test_import_can_complete_without_running_phase() -> None:
    changes = plan_run_update(make_run(), RunUpdate(status=RunStatus.COMPLETED))

    assert changes.status is RunStatus.COMPLETED


def test_completion_with_duration() -> None:
    run = make_run(RunStatus.RUNNING)

    changes = plan_run_update(run, RunUpdate(status=RunStatus.COMPLETED, duration_ms=120_000))

    assert changes.status is RunStatus.COMPLETED
    assert changes.duration_ms == 120_000


def test_unchanged_values_are_not_reported_as_changes() -> None:
    run = make_run(RunStatus.RUNNING, duration_ms=5_000, started_at_utc=NOW)

    changes = plan_run_update(
        run, RunUpdate(status=RunStatus.RUNNING, duration_ms=5_000, started_at_utc=NOW)
    )

    assert changes.is_empty


def test_terminal_run_fields_cannot_change() -> None:
    run = make_run(RunStatus.COMPLETED, duration_ms=5_000)

    with pytest.raises(InvalidRunTransitionError, match="completed"):
        plan_run_update(run, RunUpdate(duration_ms=6_000))


def test_terminal_run_accepts_idempotent_retry() -> None:
    run = make_run(RunStatus.COMPLETED, duration_ms=5_000)

    changes = plan_run_update(run, RunUpdate(status=RunStatus.COMPLETED, duration_ms=5_000))

    assert changes.is_empty


def test_run_update_requires_aware_start() -> None:
    with pytest.raises(ValidationError):
        RunUpdate.model_validate({"started_at_utc": datetime(2026, 12, 19, 10, 0)})


# --- Ingestion permission -------------------------------------------------------------


@pytest.mark.parametrize("status", list(RunStatus))
def test_only_open_runs_accept_events(status: RunStatus) -> None:
    run = make_run(status)

    if status in INGESTIBLE_RUN_STATUSES:
        ensure_run_accepts_events(run)
    else:
        with pytest.raises(RunNotWritableError) as excinfo:
            ensure_run_accepts_events(run)
        assert excinfo.value.status == status.value


def test_ingestible_and_terminal_statuses_partition_all_statuses() -> None:
    assert frozenset(RunStatus) == INGESTIBLE_RUN_STATUSES | TERMINAL_RUN_STATUSES
    assert not INGESTIBLE_RUN_STATUSES & TERMINAL_RUN_STATUSES
