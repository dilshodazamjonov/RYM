"""Event and run query validation, filters, ordering and keyset pagination (no database)."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from delever_visitors.core.errors import InvalidQueryError
from delever_visitors.domain.events import Event, parse_event
from delever_visitors.domain.queries import (
    DEFAULT_EVENT_PAGE_SIZE,
    KNOWN_EVENT_TYPES,
    MAX_EVENT_PAGE_SIZE,
    MAX_RUN_PAGE_SIZE,
    EventPosition,
    EventQuery,
    RunListQuery,
    RunPosition,
    event_sort_key,
    make_event_page,
    make_run_page,
)
from delever_visitors.domain.runs import AnalysisRun, RunStatus

BASE: dict[str, Any] = {"run_id": "demo1", "camera_id": "hall"}


def table_event(event_id: str, ts_ms: int, **fields: Any) -> Event:
    data: dict[str, Any] = {
        **BASE,
        "event_id": event_id,
        "ts_ms": ts_ms,
        "type": "table_state",
        "table_id": "T04",
        "state": "dirty",
        **fields,
    }
    return parse_event(data)


def visitor_event(event_id: str, ts_ms: int, **fields: Any) -> Event:
    data: dict[str, Any] = {
        **BASE,
        "camera_id": "door",
        "event_id": event_id,
        "ts_ms": ts_ms,
        "type": "entered",
        "track_id": "P03",
        **fields,
    }
    return parse_event(data)


def cleaning_event(event_id: str, ts_ms: int, event_type: str = "cleaning_opened") -> Event:
    data: dict[str, Any] = {
        **BASE,
        "event_id": event_id,
        "ts_ms": ts_ms,
        "type": event_type,
        "table_id": "T04",
        "incident_id": "inc_T04_76000_d086020f",
        "duration_ms": 60_000,
    }
    return parse_event(data)


TIMELINE: tuple[Event, ...] = (
    table_event("t_T01_2000_a", 2000, table_id="T01", state="clear"),
    table_event("t_T02_2000_b", 2000, table_id="T02", state="clear"),
    table_event("t_T04_2000_c", 2000, state="occupied"),
    table_event("t_T04_31000_d", 31_000, prev_state="occupied"),
    cleaning_event("c_T04_76000_e", 76_000),
    visitor_event("v_P03_76000_f", 76_000),
    cleaning_event("c_T04_119000_g", 119_000, "cleaning_resolved"),
    table_event("t_T04_119000_h", 119_000, state="clear", prev_state="dirty"),
)


def ids(events: Sequence[Event]) -> list[str]:
    return [event.event_id for event in events]


def run_query(query: EventQuery, events: Sequence[Event] = TIMELINE) -> list[Event]:
    """Reference execution: filter, order, then fetch limit + 1 (like the SQL)."""
    ordered = sorted(events, key=event_sort_key)
    return [event for event in ordered if query.matches(event)][: query.limit + 1]


# --- Validation -------------------------------------------------------------------------


def test_known_event_types_cover_every_contract_type() -> None:
    assert {
        "entered",
        "exited",
        "cashier_visited",
        "track_lost",
        "table_state",
        "cleaning_opened",
        "cleaning_resolved",
        "review_needed",
        "cleaning_dismissed",
        "potential_location_issue",
    } == KNOWN_EVENT_TYPES


def test_default_query() -> None:
    query = EventQuery()

    assert query.limit == DEFAULT_EVENT_PAGE_SIZE
    assert query.event_types == frozenset()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": MAX_EVENT_PAGE_SIZE + 1}, "limit"),
        ({"limit": True}, "limit"),
        ({"from_ts_ms": -1}, "from_ts_ms"),
        ({"to_ts_ms": -5}, "to_ts_ms"),
        ({"from_ts_ms": True}, "from_ts_ms"),
        ({"from_ts_ms": 5000, "to_ts_ms": 4999}, "from_ts_ms must be less"),
        ({"event_types": frozenset({"entered", "walkout"})}, "walkout"),
        ({"camera_id": ""}, "camera_id"),
        ({"table_id": "T 04"}, "table_id"),
        ({"track_id": "x" * 257}, "track_id"),
    ],
)
def test_invalid_event_queries(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(InvalidQueryError, match=message):
        EventQuery(**kwargs)


def test_single_instant_range_is_valid() -> None:
    query = EventQuery(from_ts_ms=76_000, to_ts_ms=76_000)

    assert ids(run_query(query)) == ["c_T04_76000_e", "v_P03_76000_f"]


@pytest.mark.parametrize(("ts_ms", "event_id"), [(-1, "x"), (0, ""), (0, "a b")])
def test_invalid_positions(ts_ms: int, event_id: str) -> None:
    with pytest.raises(InvalidQueryError):
        EventPosition(ts_ms=ts_ms, event_id=event_id)


# --- Filters ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (EventQuery(camera_id="door"), ["v_P03_76000_f"]),
        (
            EventQuery(event_types=frozenset({"cleaning_opened", "cleaning_resolved"})),
            ["c_T04_76000_e", "c_T04_119000_g"],
        ),
        (EventQuery(track_id="P03"), ["v_P03_76000_f"]),
        (EventQuery(table_id="T01"), ["t_T01_2000_a"]),
        (EventQuery(incident_id="inc_T04_76000_d086020f"), ["c_T04_76000_e", "c_T04_119000_g"]),
        (
            EventQuery(table_id="T04", event_types=frozenset({"table_state"})),
            ["t_T04_2000_c", "t_T04_31000_d", "t_T04_119000_h"],
        ),
    ],
)
def test_filters(query: EventQuery, expected: list[str]) -> None:
    assert ids(run_query(query)) == expected


def test_time_range_bounds_are_inclusive() -> None:
    query = EventQuery(from_ts_ms=31_000, to_ts_ms=76_000)

    assert ids(run_query(query)) == ["t_T04_31000_d", "c_T04_76000_e", "v_P03_76000_f"]


def test_playback_position_returns_everything_up_to_the_playhead() -> None:
    query = EventQuery(to_ts_ms=76_000)

    result = run_query(query)

    assert ids(result)[-2:] == ["c_T04_76000_e", "v_P03_76000_f"]
    assert all(event.ts_ms <= 76_000 for event in result)
    assert len(result) == 6


def test_filters_never_rescale_timestamps() -> None:
    # The same query returns the same ts_ms values whatever the playback speed.
    query = EventQuery(from_ts_ms=76_000, to_ts_ms=76_000)

    assert {event.ts_ms for event in run_query(query)} == {76_000}


# --- Ordering and pagination ----------------------------------------------------------------


def test_order_is_ts_then_event_id_independent_of_input_order() -> None:
    expected = sorted(TIMELINE, key=event_sort_key)

    assert run_query(EventQuery(), list(reversed(TIMELINE))) == expected
    assert ids(expected)[:3] == ["t_T01_2000_a", "t_T02_2000_b", "t_T04_2000_c"]
    assert ids(expected)[-2:] == ["c_T04_119000_g", "t_T04_119000_h"]


def test_page_without_more_results_has_no_next_position() -> None:
    page = make_event_page(TIMELINE[:3], limit=3)

    assert len(page.events) == 3
    assert page.next_position is None


def test_extra_row_signals_next_page() -> None:
    page = make_event_page(TIMELINE[:4], limit=3)

    assert ids(page.events) == ids(TIMELINE[:3])
    assert page.next_position == EventPosition(ts_ms=2000, event_id="t_T04_2000_c")


@pytest.mark.parametrize("limit", [1, 2, 3, 5, 8, 50])
def test_keyset_pages_neither_skip_nor_repeat_equal_timestamps(limit: int) -> None:
    collected: list[str] = []
    after: EventPosition | None = None
    for _ in range(len(TIMELINE) + 1):
        query = EventQuery(after=after, limit=limit)
        page = make_event_page(run_query(query), query.limit)
        collected.extend(ids(page.events))
        if page.next_position is None:
            break
        after = page.next_position

    assert collected == ids(sorted(TIMELINE, key=event_sort_key))
    assert len(collected) == len(set(collected))


def test_cursor_combines_with_filters() -> None:
    query = EventQuery(table_id="T04", after=EventPosition(ts_ms=76_000, event_id="c_T04_76000_e"))

    assert ids(run_query(query)) == ["c_T04_119000_g", "t_T04_119000_h"]


# --- Runs ---------------------------------------------------------------------------------

T0 = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)


def make_run(run_id: str, minutes: int, status: RunStatus = RunStatus.CREATED) -> AnalysisRun:
    created = T0 + timedelta(minutes=minutes)
    return AnalysisRun.model_validate(
        {
            "run_id": run_id,
            "mode": "recorded",
            "status": status,
            "created_at": created,
            "updated_at": created,
        }
    )


def test_run_query_limits() -> None:
    with pytest.raises(InvalidQueryError):
        RunListQuery(limit=0)
    with pytest.raises(InvalidQueryError):
        RunListQuery(limit=MAX_RUN_PAGE_SIZE + 1)


def test_run_position_requires_aware_time() -> None:
    with pytest.raises(InvalidQueryError):
        RunPosition(created_at=datetime(2026, 12, 19, 9, 0), run_id="demo1")


def test_runs_paginate_newest_first_with_run_id_tie_break() -> None:
    runs = [make_run("a", 0), make_run("b", 1), make_run("c", 1), make_run("d", 2)]
    ordered = sorted(runs, key=lambda run: (run.created_at, run.run_id), reverse=True)

    first = make_run_page([r for r in ordered if RunListQuery(limit=2).matches(r)][:3], 2)
    assert [run.run_id for run in first.runs] == ["d", "c"]
    assert first.next_position is not None

    second_query = RunListQuery(after=first.next_position, limit=2)
    second = make_run_page([r for r in ordered if second_query.matches(r)][:3], 2)
    assert [run.run_id for run in second.runs] == ["b", "a"]
    assert second.next_position is None


def test_run_status_filter() -> None:
    query = RunListQuery(status=RunStatus.COMPLETED)

    assert query.matches(make_run("a", 0, RunStatus.COMPLETED))
    assert not query.matches(make_run("b", 0, RunStatus.RUNNING))
