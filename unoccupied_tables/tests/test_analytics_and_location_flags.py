"""Tests for table analytics, seating utilization heatmap, and location-issue flagging."""

from __future__ import annotations

from pathlib import Path

import cv2

from delever_vision.analytics import (
    AnalyticsConfig,
    compute_multi_run_analytics,
    compute_table_analytics,
    render_seating_heatmap_png,
)
from delever_vision.config import CameraConfig, Resolution, SeatZone, TableConfig
from delever_vision.events import TableEvent, TableState, make_deterministic_event_id


def _make_room_config() -> CameraConfig:
    return CameraConfig(
        camera_id="hall",
        clip_id="analytics_test",
        resolution=Resolution(width=640, height=360),
        tables=[
            TableConfig(
                table_id="T01",
                zone="window",
                seat_count=4,
                table_outline=[[0.1, 0.2], [0.3, 0.2], [0.3, 0.4], [0.1, 0.4]],
                seat_zones=[SeatZone(seat_id="T01_S", polygon=[[0.08, 0.15], [0.32, 0.15], [0.32, 0.45], [0.08, 0.45]])],
            ),
            TableConfig(
                table_id="T02",
                zone="center",
                seat_count=4,
                table_outline=[[0.4, 0.2], [0.6, 0.2], [0.6, 0.4], [0.4, 0.4]],
                seat_zones=[SeatZone(seat_id="T02_S", polygon=[[0.38, 0.15], [0.62, 0.15], [0.62, 0.45], [0.38, 0.45]])],
            ),
            TableConfig(
                table_id="T03",
                zone="corner_glare",
                seat_count=4,
                table_outline=[[0.7, 0.2], [0.9, 0.2], [0.9, 0.4], [0.7, 0.4]],
                seat_zones=[SeatZone(seat_id="T03_S", polygon=[[0.68, 0.15], [0.92, 0.15], [0.92, 0.45], [0.68, 0.45]])],
            ),
            TableConfig(
                table_id="T04",
                zone="back_dirty",
                seat_count=4,
                table_outline=[[0.4, 0.6], [0.6, 0.6], [0.6, 0.8], [0.4, 0.8]],
                seat_zones=[SeatZone(seat_id="T04_S", polygon=[[0.38, 0.55], [0.62, 0.55], [0.62, 0.85], [0.38, 0.85]])],
            ),
        ],
    )


def _ev(
    table_id: str,
    ts_ms: int,
    state: TableState | None = None,
    *,
    event_type: str = "table_state",
    reason: str = "transition",
    incident_id: str | None = None,
    duration_ms: int | None = None,
) -> TableEvent:
    return TableEvent(
        run_id="r1",
        event_id=make_deterministic_event_id("r1", "hall", table_id, event_type, ts_ms, reason),
        ts_ms=ts_ms,
        camera_id="hall",
        type=event_type,  # type: ignore[arg-type]
        table_id=table_id,
        state=state,
        incident_id=incident_id,
        duration_ms=duration_ms,
        reason=reason,
    )


def test_clean_unselected_table_gets_flagged_while_dirty_table_does_not(tmp_path: Path) -> None:
    """T03 sits clean & unchosen while T01/T02 get picked repeatedly -> flagged for location inspection.
    T04 sits dirty for most of the shift -> NOT falsely blamed on location."""
    cfg = _make_room_config()
    events: list[TableEvent] = [
        _ev("T01", 0, TableState.CLEAR, reason="initial_observation"),
        _ev("T02", 0, TableState.CLEAR, reason="initial_observation"),
        _ev("T03", 0, TableState.CLEAR, reason="initial_observation"),
        _ev("T04", 0, TableState.DIRTY, reason="initial_observation"),
        _ev("T04", 60_000, None, event_type="cleaning_opened", incident_id="inc_T04_1", duration_ms=60_000),
    ]

    # 10 consecutive seating rounds where T01 or T02 is chosen while T03 is clean & available
    for i in range(10):
        t_sit = (i + 1) * 100_000
        t_leave = t_sit + 40_000
        chosen = "T01" if i % 2 == 0 else "T02"
        events.append(_ev(chosen, t_sit, TableState.OCCUPIED, reason="guests_seated"))
        events.append(_ev(chosen, t_leave, TableState.CLEAR, reason="departure_clear"))

    report = compute_table_analytics(
        cfg,
        events,
        window_start_ms=0,
        window_end_ms=1_200_000,
        analytics_config=AnalyticsConfig(
            min_seating_visit_ms=30_000, min_choice_opportunities=10
        ),
    )

    by_id = {t.table_id: t for t in report.tables}

    # T03 had 10 comparable opportunities among clean 4-seat tables and was chosen 0 times -> FLAGGED!
    assert by_id["T03"].choice_opportunities == 10
    assert by_id["T03"].choice_selected == 0
    assert by_id["T03"].location_observation_status == "flag_for_location_inspection"
    assert "T03" in report.flagged_for_location_inspection

    # T04 was dirty the whole time -> must NOT be falsely flagged for location!
    assert by_id["T04"].uncleared_ms == 1_200_000
    assert by_id["T04"].available_idle_ms == 0
    assert by_id["T04"].incidents_unresolved == 1
    assert by_id["T04"].location_observation_status == "normal"
    assert "T04" not in report.flagged_for_location_inspection

    # T01 and T02 each completed 5 uninterrupted 40s visits
    assert by_id["T01"].turnover_count == 5
    assert by_id["T01"].avg_complete_visit_ms == 40_000
    assert by_id["T02"].turnover_count == 5

    # Render heatmap PNG and verify it writes a valid image
    out_png = render_seating_heatmap_png(report, tmp_path / "heatmap.png")
    assert out_png.exists()
    img = cv2.imread(str(out_png))
    assert img is not None and img.shape[0] > 0


def test_observing_status_before_min_opportunities_and_unknown_excluded() -> None:
    """Before reaching min_choice_opportunities, clean bypassed table is marked observing_clean_idle;
    unknown time is excluded from observed_open_ms and interrupted visits are excluded from avg visit."""
    cfg = _make_room_config()
    events = [
        _ev("T01", 0, TableState.CLEAR, reason="initial_observation"),
        _ev("T02", 0, TableState.CLEAR, reason="initial_observation"),
        _ev("T03", 0, TableState.CLEAR, reason="initial_observation"),
        _ev("T04", 0, TableState.CLEAR, reason="initial_observation"),
        # Only 3 rounds (< min_choice_opportunities=10) where T01 is chosen and T03 stays clean
        _ev("T01", 10_000, TableState.OCCUPIED, reason="guests_seated"),
        _ev("T01", 40_000, TableState.CLEAR, reason="departure_clear"),
        _ev("T01", 50_000, TableState.OCCUPIED, reason="guests_seated"),
        # Visit 2 on T01 gets interrupted by unknown -> must NOT count in complete visits!
        _ev("T01", 70_000, TableState.UNKNOWN, reason="camera_dropout"),
        _ev("T01", 90_000, TableState.OCCUPIED, reason="visibility_restored"),
        _ev("T01", 100_000, TableState.CLEAR, reason="departure_clear"),
        _ev("T01", 110_000, TableState.OCCUPIED, reason="guests_seated"),
        _ev("T01", 140_000, TableState.CLEAR, reason="departure_clear"),
    ]

    report = compute_table_analytics(
        cfg,
        events,
        window_start_ms=0,
        window_end_ms=200_000,
        analytics_config=AnalyticsConfig(
            min_seating_visit_ms=25_000, min_choice_opportunities=10
        ),
    )
    by_id = {t.table_id: t for t in report.tables}

    # T01 unknown=20s excluded from observed_open_ms (200s - 20s = 180s)
    assert by_id["T01"].unknown_ms == 20_000
    assert by_id["T01"].observed_open_ms == 180_000
    # Only the 2 uninterrupted 30s visits count (not the interrupted middle visit!)
    assert by_id["T01"].turnover_count == 2
    assert by_id["T01"].avg_complete_visit_ms == 30_000

    # T03 was bypassed 3/3 times (below 10 threshold) -> observing_clean_idle (not confirmed flag yet)
    assert by_id["T03"].choice_opportunities == 3
    assert by_id["T03"].choice_selected == 0
    assert by_id["T03"].location_observation_status == "observing_clean_idle"
    assert "T03" in report.observing_for_location_issues
    assert "T03" not in report.flagged_for_location_inspection


def test_lingering_waiters_and_passersby_do_not_corrupt_location_flagging() -> None:
    """Waiters/passersby pausing at an unpopular clean table for 15-25s (<60s min visit)
    must be ignored so they neither fake-select the table nor suppress its location flag."""
    cfg = _make_room_config()
    events: list[TableEvent] = [
        _ev("T01", 0, TableState.CLEAR, reason="initial_observation"),
        _ev("T02", 0, TableState.CLEAR, reason="initial_observation"),
        _ev("T03", 0, TableState.CLEAR, reason="initial_observation"),
        _ev("T04", 0, TableState.CLEAR, reason="initial_observation"),
    ]

    # 10 real 2-minute visits on T01/T02 while T03 stays clean
    for i in range(10):
        t_sit = (i + 1) * 300_000
        t_leave = t_sit + 120_000
        chosen = "T01" if i % 2 == 0 else "T02"
        events.append(_ev(chosen, t_sit, TableState.OCCUPIED, reason="guests_seated"))
        events.append(_ev(chosen, t_leave, TableState.CLEAR, reason="departure_clear"))

    # Inject 5 brief 20-second waiter/passerby interruptions right on T03 (between real visits)
    for j in range(5):
        t_blip = (j + 1) * 300_000 + 160_000
        events.append(_ev("T03", t_blip, TableState.OCCUPIED, reason="guests_seated"))
        events.append(_ev("T03", t_blip + 20_000, TableState.CLEAR, reason="departure_clear"))

    report = compute_table_analytics(
        cfg,
        events,
        window_start_ms=0,
        window_end_ms=3_600_000,
        analytics_config=AnalyticsConfig(
            min_seating_visit_ms=60_000, min_choice_opportunities=10
        ),
    )
    by_id = {t.table_id: t for t in report.tables}

    assert by_id["T03"].brief_interruptions_ignored == 5
    assert by_id["T03"].turnover_count == 0
    assert by_id["T03"].choice_selected == 0
    assert by_id["T03"].choice_opportunities == 10
    assert by_id["T03"].location_observation_status == "flag_for_location_inspection"
    assert "T03" in report.flagged_for_location_inspection


def test_multi_case_location_comparison_requires_repeated_underuse() -> None:
    """Compare multiple shifts/cases: underused in 1 case -> observing;
    underused across 2 comparable cases -> confirmed flag_for_location_inspection."""
    cfg = _make_room_config()

    def _make_shift(run_id: str, t03_underused: bool) -> list[TableEvent]:
        evs = [
            _ev("T01", 0, TableState.CLEAR, reason="initial_observation"),
            _ev("T02", 0, TableState.CLEAR, reason="initial_observation"),
            _ev("T03", 0, TableState.CLEAR, reason="initial_observation"),
            _ev("T04", 0, TableState.CLEAR, reason="initial_observation"),
        ]
        for i in range(6):
            t_sit = (i + 1) * 200_000
            t_leave = t_sit + 90_000
            if t03_underused:
                chosen = "T01" if i % 2 == 0 else "T02"
            else:
                chosen = ["T01", "T02", "T03"][i % 3]
            evs.append(_ev(chosen, t_sit, TableState.OCCUPIED, reason="guests_seated"))
            evs.append(_ev(chosen, t_leave, TableState.CLEAR, reason="departure_clear"))
        return [e.model_copy(update={"run_id": run_id}) for e in evs]

    acfg = AnalyticsConfig(
        min_seating_visit_ms=60_000,
        min_choice_opportunities=10,
        min_comparable_cases=2,
    )

    # Case A: T03 underused in shift1 ONLY (normal in shift2) -> stays observing, NOT confirmed flag
    rep_mixed = compute_multi_run_analytics(
        cfg,
        [("shift1", _make_shift("shift1", True), 1_500_000), ("shift2", _make_shift("shift2", False), 1_500_000)],
        analytics_config=acfg,
    )
    by_mixed = {t.table_id: t for t in rep_mixed.tables}
    assert rep_mixed.cases_compared == 2
    assert by_mixed["T03"].cases_underused == 1
    assert by_mixed["T03"].location_observation_status == "observing_clean_idle"
    assert "T03" not in rep_mixed.flagged_for_location_inspection

    # Case B: T03 underused across BOTH shift1 AND shift2 (12 opps, 0 chosen, 2/2 cases) -> FLAGGED!
    rep_confirmed = compute_multi_run_analytics(
        cfg,
        [("shift1", _make_shift("shift1", True), 1_500_000), ("shift2", _make_shift("shift2", True), 1_500_000)],
        analytics_config=acfg,
    )
    by_conf = {t.table_id: t for t in rep_confirmed.tables}
    assert by_conf["T03"].cases_observed == 2
    assert by_conf["T03"].cases_underused == 2
    assert by_conf["T03"].choice_opportunities == 12
    assert by_conf["T03"].choice_selected == 0
    assert by_conf["T03"].location_observation_status == "flag_for_location_inspection"
    assert "T03" in rep_confirmed.flagged_for_location_inspection


