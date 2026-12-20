"""Stage 8B: the consumer reads both producer versions' real output the same way.

Fixtures (tests/fixtures/stage8b/README.md) were written by Otabek's state machine on
scripted observations: the contract 1.1 producer and the pre-1.1 producer (e128e89),
whose dirty-monitoring switch-off emitted a cleaning_resolved. Both must yield one
resolution (T03), one dismissal (T04) and one review (T05).
"""

from pathlib import Path

import pytest

from delever_visitors.domain.analytics.models import CleaningIncident
from delever_visitors.domain.analytics.projection import project
from delever_visitors.domain.analytics.timeline import resolve_timeline
from delever_visitors.integrations.table_pipeline_jsonl import read_table_events_jsonl

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "stage8b"


def incidents(name: str) -> dict[str, CleaningIncident]:
    events = read_table_events_jsonl(FIXTURES / f"{name}.jsonl")
    timeline = resolve_timeline(200_000, run_duration_ms=None, latest_event_ms=None)
    projection = project(events, run_id=name, timeline=timeline, inventories={})
    return {i.table_id: i for i in projection.incidents}


@pytest.mark.parametrize("name", ["syn_s8b_producer_v1_1", "syn_s8b_producer_e128e89"])
def test_both_producer_versions_give_the_same_outcomes(name: str) -> None:
    found = incidents(name)

    assert {t: i.status for t, i in found.items()} == {
        "T03": "resolved",
        "T04": "dismissed",
        "T05": "review",
    }
    assert [t for t, i in found.items() if i.camera_verified] == ["T03"]
    assert found["T04"].alert_to_resolution_ms is None
    assert found["T04"].dismissed_at_ms == 130_000
    for incident in found.values():
        assert incident.dirty_since_ms is not None
        assert incident.opened_at_ms is not None
        # The producer's own durations never raise a consistency diagnostic.
        assert not [c for c in incident.diagnostic_codes if "inconsistent" in c]


def test_contract_1_1_reports_departure_and_clear_start() -> None:
    t03 = incidents("syn_s8b_producer_v1_1")["T03"]

    assert t03.departure_at_ms is not None
    assert t03.departure_to_dirty_ms == 25_000  # the producer's absence grace
    assert t03.producer_dirty_since_ms == t03.departure_at_ms
    assert t03.camera_clear_since_ms is not None
    assert t03.resolved_at_ms is not None
    assert t03.resolved_at_ms - t03.camera_clear_since_ms == 6_000  # clear confirmation
    assert t03.producer_resolution_duration_ms == (t03.camera_clear_since_ms - t03.departure_at_ms)


def test_pre_1_1_output_has_no_departure_instant() -> None:
    found = incidents("syn_s8b_producer_e128e89")

    assert found["T03"].departure_at_ms is None
    assert found["T03"].camera_clear_since_ms is None
    assert "legacy_dismissal_as_resolution" in found["T04"].diagnostic_codes


def test_contract_1_1_gives_occupancy_dirty_duration_and_turnaround() -> None:
    found = incidents("syn_s8b_producer_v1_1")
    t03 = found["T03"]
    assert (t03.arrival_at_ms, t03.departure_at_ms) == (6_000, 41_000)
    assert t03.occupancy_duration_ms == 35_000
    assert t03.dirty_duration_ms == 110_000  # departure -> first clear frame (151 s)
    assert t03.turnaround_ms == 116_000  # departure -> camera confirmation (157 s)
    # Dismissed and reoccupied incidents never get a dirty duration or a turnaround.
    for table in ("T04", "T05"):
        assert found[table].occupancy_duration_ms == 35_000
        assert (found[table].dirty_duration_ms, found[table].turnaround_ms) == (None, None)


def test_stage7_synthetic_resolution_reason_is_not_a_camera_confirmation() -> None:
    """The Stage 7 synthetic fixture closes T22 with reason synthetic_clear_verified. Only the
    producer's sustained_clear_verified is a confirmation, so T22 is unconfirmed (8B)."""
    events = read_table_events_jsonl(
        Path(__file__).resolve().parents[1] / "fixtures" / "stage7" / "syn_s7_workflow_hall.jsonl"
    )
    timeline = resolve_timeline(200_000, run_duration_ms=None, latest_event_ms=None)
    projection = project(events, run_id="syn_s7_workflow", timeline=timeline, inventories={})
    t22 = next(i for i in projection.incidents if i.table_id == "T22")
    assert (t22.status, t22.camera_verified, t22.resolved_at_ms) == ("unconfirmed", False, None)
