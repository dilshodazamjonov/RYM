"""Stage 4B stream bundles, media timing and stream analytics (no database).

Positive journey/queue cases use the labelled synthetic fixture
`tests/fixtures/analytics/syn_streams_s5b2/G901/` (see its README); real exports are
read in place when present and only through temporary copies when modified.
"""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.core.errors import ExternalEventFormatError, InvalidQueryError
from delever_visitors.domain.analytics.timeline import resolve_timeline
from delever_visitors.domain.analytics.visitor_streams import (
    StreamAvailability,
    StreamContext,
    StreamCoverage,
    build_journeys,
    build_queue,
    heatmap_cells,
)
from delever_visitors.domain.visitor_records import QueueSample, VisitorSession, ZoneStay
from delever_visitors.integrations.visitor_streams_jsonl import (
    VisitorBundle,
    read_media_report,
    read_visitor_bundle,
)

PROJECT = Path(__file__).resolve().parents[2]
SYN = "analytics/syn_streams_s5b2/G901"
RUN = "syn_streams_s5b2"
REAL = PROJECT / "outputs" / "visitor_events" / "ve3_g421_cal_final_full" / "G421"
DECODER = PROJECT / "outputs" / "reports" / "g421_cal_trk_final_full" / "G421.json"


@pytest.fixture
def syn_dir(tmp_path: Path, fixtures_dir: Path) -> Path:
    target = tmp_path / RUN / "G901"
    shutil.copytree(fixtures_dir / SYN, target)
    return target


def bundle(directory: Path, **kw: Any) -> VisitorBundle:
    return read_visitor_bundle(
        directory / "events.jsonl", expected_run_id=RUN, project_root=PROJECT, **kw
    )


def edit(path: Path, line: int, **changes: Any) -> None:
    lines = path.read_text().splitlines()
    record = json.loads(lines[line - 1])
    record.update(changes)
    lines[line - 1] = json.dumps(record)
    path.write_text("\n".join(lines) + "\n")


# --- Bundle reading -------------------------------------------------------------------------


def test_synthetic_bundle_reads_every_stream(syn_dir: Path) -> None:
    data = bundle(syn_dir)

    assert len(data.events) == 6
    assert {k: len(v.records) for k, v in data.streams.items()} == {
        "sessions": 3,
        "zone_interactions": 4,
        "queue_samples": 43,
        "spatial_observations": 5,
    }
    assert data.missing_streams == ()
    assert data.provenance["config"] == "config/cameras/visitor_events/SYNTHETIC.json"
    # Both samples at 50000 are kept: seq 0 (grid) and seq 1 (closing sample).
    seqs = [seq for r, seq in data.streams["queue_samples"].records if r.ts_ms == 50_000]  # type: ignore[union-attr]
    assert seqs == [0, 1]


def test_event_only_mode_needs_no_streams(syn_dir: Path) -> None:
    data = bundle(syn_dir, include_streams=False)

    assert data.streams == {}
    assert len(data.events) == 6


def test_missing_optional_stream_is_reported(syn_dir: Path) -> None:
    (syn_dir / "spatial_observations.jsonl").unlink()

    data = bundle(syn_dir)

    assert data.missing_streams == ("spatial_observations",)
    assert "sessions" in data.streams


@pytest.mark.parametrize(
    ("stream", "line", "changes", "message"),
    [
        ("sessions.jsonl", 1, {"run_id": "other"}, "expected"),
        ("sessions.jsonl", 2, {"schema_version": "2.0"}, "schema_version"),
        ("sessions.jsonl", 3, {"extra_field": 1}, "extra"),
        ("sessions.jsonl", 3, {"last_observed_ts_ms": 9000}, "precedes"),
        ("zone_interactions.jsonl", 1, {"session_id": "ghost.s1"}, "not in sessions"),
        ("zone_interactions.jsonl", 2, {"end_ts_ms": 60_000}, "coverage end"),
        ("queue_samples.jsonl", 3, {"waiting": 5}, "waiting cannot exceed"),
        ("spatial_observations.jsonl", 1, {"x": 1.2}, "x"),
        ("spatial_observations.jsonl", 2, {"weight_ms": 2500}, "max_weight_ms"),
        ("spatial_observations.jsonl", 3, {"record_type": "queue_sample"}, "record_type"),
    ],
)
def test_invalid_records_fail_with_file_and_line(
    syn_dir: Path, stream: str, line: int, changes: dict[str, Any], message: str
) -> None:
    edit(syn_dir / stream, line, **changes)

    with pytest.raises(ExternalEventFormatError, match=message) as caught:
        bundle(syn_dir)
    assert stream in str(caught.value)


def test_conflicting_duplicate_key_is_rejected_identical_one_ignored(syn_dir: Path) -> None:
    path = syn_dir / "sessions.jsonl"
    lines = path.read_text().splitlines()
    path.write_text("\n".join([*lines, lines[0]]) + "\n")
    assert len(bundle(syn_dir).streams["sessions"].records) == 3

    changed = json.loads(lines[0]) | {"journey": "entry>exit"}
    path.write_text("\n".join([*lines, json.dumps(changed)]) + "\n")
    with pytest.raises(ExternalEventFormatError, match="different content"):
        bundle(syn_dir)


def test_malformed_json_line(syn_dir: Path) -> None:
    path = syn_dir / "queue_samples.jsonl"
    path.write_text(path.read_text() + '{"broken": \n')

    with pytest.raises(ExternalEventFormatError, match=r"queue_samples\.jsonl:44"):
        bundle(syn_dir)


def test_streams_need_a_completed_report(syn_dir: Path) -> None:
    report = json.loads((syn_dir / "report.json").read_text())
    (syn_dir / "report.json").write_text(json.dumps({**report, "status": "failed"}))

    with pytest.raises(ExternalEventFormatError):
        bundle(syn_dir)


@pytest.mark.skipif(not REAL.is_dir(), reason="Stage 4B export not present")
def test_real_export_reads_completely_with_sanitised_provenance() -> None:
    data = read_visitor_bundle(
        REAL / "events.jsonl", expected_run_id="ve3_g421_cal_final_full", project_root=PROJECT
    )

    assert {k: v.received for k, v in data.streams.items()} == {
        "sessions": 165,
        "zone_interactions": 129,
        "queue_samples": 302,
        "spatial_observations": 2924,
    }
    # report.json records the producer's absolute paths. Provenance keeps a path only relative
    # to the project root it was produced under; from any other checkout it keeps the file name.
    produced_at = json.loads((REAL / "report.json").read_text())["input"]["config_path"]
    assert Path(produced_at).is_absolute()
    expected = (
        "config/cameras/visitor_events/G421.json"
        if Path(produced_at).resolve().is_relative_to(PROJECT.resolve())
        else "G421.json"
    )
    assert data.provenance["config"] == expected
    encoded = json.dumps(data.provenance)
    assert "/home/" not in encoded
    assert str(Path(produced_at).parent) not in encoded
    assert not any(isinstance(v, str) and v.startswith("/") for v in _strings(data.provenance))


def _strings(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list | tuple):
        return [s for v in value for s in _strings(v)]
    return [value]


@pytest.mark.parametrize("inside", [True, False])
def test_provenance_never_carries_absolute_paths(
    syn_dir: Path, tmp_path: Path, inside: bool
) -> None:
    """Portable twin of the real-export check: works from any checkout location."""
    root = tmp_path / "checkout"
    config = (root if inside else tmp_path / "elsewhere") / "config" / "cameras" / "G901.json"
    report = json.loads((syn_dir / "report.json").read_text())
    report["input"] = {**report["input"], "config_path": str(config)}
    (syn_dir / "report.json").write_text(json.dumps(report))

    data = read_visitor_bundle(syn_dir / "events.jsonl", expected_run_id=RUN, project_root=root)

    assert data.provenance["config"] == ("config/cameras/G901.json" if inside else "G901.json")
    encoded = json.dumps(data.provenance)
    assert str(tmp_path) not in encoded
    assert not any(isinstance(v, str) and v.startswith("/") for v in _strings(data.provenance))


# --- Media report -----------------------------------------------------------------------------


@pytest.mark.skipif(not DECODER.is_file(), reason="decoder report not present")
def test_verified_media_from_full_decode() -> None:
    media = read_media_report(
        DECODER, camera_id="G421", expected_report_run_id="g421_cal_trk_final_full"
    )

    assert (media.duration_ms, media.duration_verified, media.offset_ms) == (300_033, True, 0)
    assert (media.coverage_start_ms, media.coverage_end_ms, media.frame_count) == (0, 300_000, 9002)
    assert "/" not in media.media_id


def decoder_report(**changes: Any) -> dict[str, Any]:
    report: dict[str, Any] = {
        "run_id": "trk",
        "camera_id": "G421",
        "status": "completed",
        "end_reason": "eof",
        "source": {
            "source_type": "file",
            "source_label": "/private/x/clip.avi",
            "nominal_fps": 30.0,
        },
        "metadata_check": {
            "reached_end_of_stream": True,
            "frame_count_status": "consistent",
            "decoded_span_ms": 60_000,
            "frames_decoded": 1801,
        },
        "timeline": {
            "first_decoded_ts_ms": 0,
            "last_decoded_ts_ms": 60_000,
            "first_processed_ts_ms": 0,
            "last_processed_ts_ms": 59_900,
        },
        "timing": {"quality": "exact"},
    }
    for key, value in changes.items():
        if isinstance(value, dict):
            report[key] = {**report[key], **value}
        else:
            report[key] = value
    return report


def media_from(tmp_path: Path, **changes: Any) -> Any:
    path = tmp_path / "G421.json"
    path.write_text(json.dumps(decoder_report(**changes)))
    return read_media_report(path, camera_id="G421", expected_report_run_id="trk")


def test_partial_decode_has_no_verified_duration(tmp_path: Path) -> None:
    media = media_from(
        tmp_path,
        end_reason="ended_early",
        metadata_check={"reached_end_of_stream": False, "frame_count_status": "not_comparable"},
    )

    assert (media.duration_ms, media.duration_verified, media.media_id) == (None, False, "clip.avi")
    assert media.coverage_end_ms == 59_900


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"camera_id": "G420"}, "camera"),
        ({"run_id": "other"}, "tracking run"),
        ({"status": "failed"}, "not completed"),
        ({"timeline": {"first_decoded_ts_ms": 40}}, "offset"),
        ({"metadata_check": {"decoded_span_ms": 59_000}}, "disagree"),
        ({"source": {"source_type": "rtsp"}}, "recorded files"),
    ],
)
def test_untrustworthy_decoder_reports_are_refused(
    tmp_path: Path, changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(ExternalEventFormatError, match=message):
        media_from(tmp_path, **changes)


# --- Analytics on the synthetic fixture -----------------------------------------------------


@pytest.fixture
def syn(fixtures_dir: Path) -> VisitorBundle:
    return bundle(fixtures_dir / SYN)


def records(data: VisitorBundle, stream: str) -> list[Any]:
    return [r for r, _ in data.streams[stream].records]


def coverage(as_of: int) -> StreamCoverage:
    return StreamCoverage(
        processed_start_ms=0,
        processed_end_ms=50_000,
        observed_until_ms=min(as_of, 50_000),
        config=None,
        config_status=None,
        export_run_id=RUN,
    )


def queue_at(data: VisitorBundle, as_of: int, bucket: int = 10_000) -> Any:
    rows = [
        (r.zone_id, r.ts_ms, seq, r.candidates, r.waiting)
        for r, seq in data.streams["queue_samples"].records
        if isinstance(r, QueueSample) and r.ts_ms <= as_of
    ]
    stays = [s for s in records(data, "zone_interactions") if s.start_ts_ms <= as_of]
    timeline = resolve_timeline(as_of, run_duration_ms=50_000, latest_event_ms=None)
    result = build_queue(
        run_id=RUN,
        camera_id="G901",
        timeline=timeline,
        context=StreamContext(data.provenance),
        samples=sorted(rows),
        stays=stays,
        bucket_ms=bucket,
        availability=[],
        coverage=coverage(as_of),
    )
    return result.zones[0]


def journeys_at(data: VisitorBundle, as_of: int) -> Any:
    timeline = resolve_timeline(as_of, run_duration_ms=50_000, latest_event_ms=None)
    return build_journeys(
        run_id=RUN,
        camera_id="G901",
        timeline=timeline,
        context=StreamContext(data.provenance),
        sessions=[s for s in records(data, "sessions") if s.first_observed_ts_ms <= as_of],
        stays=[s for s in records(data, "zone_interactions") if s.start_ts_ms <= as_of],
        availability=[
            StreamAvailability(
                stream="sessions", available=True, record_count=3, source_name="s", reason=None
            )
        ],
        coverage=coverage(as_of),
    )


def test_queue_gap_is_not_counted_as_zero(syn: VisitorBundle) -> None:
    zone = queue_at(syn, 50_000)

    assert zone.gap_ms == 9_000  # 26000-35000 has no sample (25000 covers 25000-26000)
    assert zone.covered_ms == 41_000
    assert zone.mean_waiting == round(10_000 / 41_000, 3)
    assert zone.closing_samples_ignored == 1
    in_gap = queue_at(syn, 30_000)
    assert in_gap.current_waiting is None
    assert in_gap.current_reason is not None
    assert "gap" in in_gap.current_reason
    gap_bucket = next(b for b in queue_at(syn, 50_000).buckets if b.start_ms == 30_000)
    assert (gap_bucket.covered_ms, gap_bucket.mean_waiting) == (5_000, 0.0)


def test_queue_current_peak_and_final_bucket(syn: VisitorBundle) -> None:
    zone = queue_at(syn, 15_500, bucket=5_000)

    assert (zone.current_waiting, zone.current_candidates) == (1, 2)
    assert (zone.peak_waiting, zone.peak_waiting_at_ms) == (1, 11_000)
    last = zone.buckets[-1]
    assert (last.start_ms, last.end_ms) == (15_000, 15_500)
    assert last.covered_ms == 500


def test_completed_wait_counts_only_after_its_end_is_decided(syn: VisitorBundle) -> None:
    early = queue_at(syn, 20_500)  # stay ended at 20000, exit hold 1000 not over yet
    later = queue_at(syn, 21_000)

    assert (early.completed_waits.count, early.wait_exclusions.in_progress) == (0, 1)
    assert later.completed_waits.count == 1
    assert later.completed_waits.max_ms == 14_000
    # Outcome reached_service is decided only after service_link_ms (5000).
    assert queue_at(syn, 24_999).queue_to_counter_transitions == 0
    assert queue_at(syn, 25_000).queue_to_counter_transitions == 1


def test_journeys_complete_only_when_the_exit_is_decided(syn: VisitorBundle) -> None:
    at_39 = journeys_at(syn, 39_999).journeys
    at_40 = journeys_at(syn, 40_000).journeys
    at_end = journeys_at(syn, 50_000)

    assert at_39.completed_journeys == 0  # G901-2 exit 30000 + max_completion 10000
    assert at_39.counter_interaction_rate is None
    assert at_39.counter_interaction_rate_reason
    assert at_40.completed_journeys == 1
    assert at_40.completed_journey_duration.max_ms == 25_000
    assert at_40.without_counter_interaction == 1
    assert at_end.journeys is not None
    assert at_end.journeys.completed_journeys == 2
    assert at_end.journeys.counter_interaction_rate == 0.5
    assert at_end.journeys.sessions_ended_by_reason == {"confirmed_exit": 2, "track_lost": 1}
    assert at_end.journey_patterns == {
        "appeared>lost": 1,
        "entry>lounge>exit": 1,
        "entry>queue>counter>exit": 1,
    }


def test_zone_stays_count_from_qualification_and_clip_dwell(syn: VisitorBundle) -> None:
    before = journeys_at(syn, 23_999)  # counter stay 21000 + min_dwell 3000
    after = journeys_at(syn, 24_000)

    assert before.counter_interactions == 0
    assert after.counter_interactions == 1
    counter = next(z for z in after.zones if z.zone_id == "counter")
    assert (counter.dwell_ms_total, counter.active_stays) == (3_000, 1)
    assert counter.completed_stays.count == 0


def test_lost_track_is_not_an_exit_and_origins_wait_for_entry(syn: VisitorBundle) -> None:
    early = journeys_at(syn, 1_600).journeys  # G901-1 observed from 1500, entry at 2000
    late = journeys_at(syn, 26_000).journeys

    assert early.origins == {"not_yet_established": 1}
    assert late.sessions_ended_by_reason == {"track_lost": 1}  # 20000 + retention 5000
    assert "exited" not in late.sessions_ended_by_reason


def test_no_leakage_journey_patterns_before_the_end(syn: VisitorBundle) -> None:
    result = journeys_at(syn, 49_999)

    assert result.journey_patterns is None
    assert "journey_patterns" in {m.metric for m in result.unavailable_metrics}


def test_missing_streams_make_only_dependent_metrics_unavailable(syn: VisitorBundle) -> None:
    timeline = resolve_timeline(50_000, run_duration_ms=50_000, latest_event_ms=None)
    result = build_journeys(
        run_id=RUN,
        camera_id="G901",
        timeline=timeline,
        context=StreamContext(syn.provenance),
        sessions=None,
        stays=records(syn, "zone_interactions"),
        availability=[],
        coverage=coverage(50_000),
    )

    assert result.journeys is None
    assert result.counter_interactions == 1
    assert {m.metric for m in result.unavailable_metrics} == {"journeys"}


def test_zero_eligible_journeys_give_zero_and_null_rate() -> None:
    session = VisitorSession.model_validate(
        json.loads(
            (PROJECT / "tests/fixtures" / SYN / "sessions.jsonl").read_text().splitlines()[2]
        )
    )
    timeline = resolve_timeline(50_000, run_duration_ms=50_000, latest_event_ms=None)
    result = build_journeys(
        run_id=RUN,
        camera_id="G901",
        timeline=timeline,
        context=StreamContext({"thresholds": {"sessions": {"track_retention_ms": 5000}}}),
        sessions=[session],
        stays=[],
        availability=[],
        coverage=coverage(50_000),
    ).journeys

    assert result is not None
    assert (result.completed_journeys, result.counter_interaction_rate) == (0, None)
    assert result.completed_journey_duration.mean_ms is None


def test_unknown_thresholds_make_metrics_unavailable_not_guessed(syn: VisitorBundle) -> None:
    stay = records(syn, "zone_interactions")[1]
    assert isinstance(stay, ZoneStay)
    context = StreamContext({})

    assert context.stay_decided_at(stay) is None
    assert context.min_dwell_ms("counter") is None


def test_heatmap_grid_layout() -> None:
    grid = heatmap_cells(4, 2, [(3, 1, 900, 1), (0, 0, 1500, 2)])

    assert grid == [[1.5, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 0.9]]


def test_bucket_validation_applies_to_queue(syn: VisitorBundle) -> None:
    with pytest.raises(InvalidQueryError):
        queue_at(syn, 50_000, bucket=7_000)
