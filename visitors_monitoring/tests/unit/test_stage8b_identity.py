"""Stage 8B: camera identity, recording identity and inventory compatibility (pure).

The database path is covered in tests/integration/test_stage8b_postgres.py.
"""

import json
from typing import Any

import pytest

from delever_visitors.application.table_import import (
    LegacyCameraIdError,
    LegacyTimelineError,
    RecordingMismatchError,
    apply_camera_aliases,
    check_manifest_matches_events,
    check_recording_identity,
    correct_legacy_opencv_timeline,
    parse_camera_alias,
    stored_table_recording,
    table_recordings_metadata,
)
from delever_visitors.core.errors import ExternalEventFormatError
from delever_visitors.domain.analytics.inventory import CameraInventory, InventoryTable
from delever_visitors.domain.media import RunMedia
from delever_visitors.integrations.table_pipeline_jsonl import parse_table_event_line
from delever_visitors.integrations.table_run_manifest import parse_table_run_manifest

MAIN = "2018-03-07.17-20-00.17-25-00.school.G421.r13.avi"
CAL = "2018-03-07.16-50-00.16-55-00.school.G421.r13.avi"
SHA_MAIN = "722ab1b4873deda11731e6b4680a2daa2f5fb58a33cf5efe69f72bffc4e01576"
SHA_CAL = "88b21714a672c9a9355ef79b311024b5e2dc5ba0ce9635c6d1dc25b53a726786"


def line(camera: str = "cam_g421", ts: int = 2067, **extra: Any) -> str:
    data = {
        "run_id": "tbl_r",
        "event_id": f"t_T01_{ts}_9abcf7f2f5",
        "ts_ms": ts,
        "camera_id": camera,
        "type": "table_state",
        "table_id": "T01",
        "state": "clear",
        "prev_state": "unknown",
        "confidence": 0.85,
        "reason": "initial_observation",
        **extra,
    }
    return json.dumps(data, separators=(",", ":"))


def manifest(**changes: Any) -> Any:
    document: dict[str, Any] = {
        "manifest_version": "1.1",
        "run_id": "tbl_r",
        "camera_id": "G421",
        "clip_id": "g421_1720_cafe_lobby",
        "recording": {
            "media_id": MAIN,
            "sha256": SHA_MAIN,
            "frame_count": 9001,
            "fps": 30.0,
            "width": 1920,
            "height": 1072,
            "duration_ms": 300_000,
        },
        "timeline": {"ts_convention": "frame_index", "offset_ms": 0, "sample_fps": 2.0},
        "producer": {"package": "delever-vision", "contract_version": "1.1"},
    }
    document.update(changes)
    return parse_table_run_manifest(json.dumps(document), source_name="m.json")


def media(media_id: str = MAIN, **changes: Any) -> RunMedia:
    data: dict[str, Any] = {
        "camera_id": "G421",
        "media_id": media_id,
        "duration_ms": 300_000,
        "duration_verified": True,
        "offset_ms": 0,
        "coverage_start_ms": 0,
        "coverage_end_ms": 300_000,
        "frame_count": 9001,
        "nominal_fps": 30.0,
        "source": {"kind": "decoder_report"},
        **changes,
    }
    return RunMedia.model_validate(data)


# --- Camera identity -------------------------------------------------------------------------


def test_legacy_camera_id_is_refused_without_an_explicit_alias() -> None:
    events = [parse_table_event_line(line())]
    with pytest.raises(LegacyCameraIdError, match="--camera-alias cam_g421=G421"):
        apply_camera_aliases(events, {})


def test_alias_maps_the_camera_and_keeps_ids_and_the_original_value() -> None:
    original = parse_table_event_line(line())
    (mapped,) = apply_camera_aliases([original], {"cam_g421": "G421"})

    assert mapped.camera_id == "G421"
    assert mapped.producer_camera_id == "cam_g421"
    assert (mapped.event_id, mapped.run_id, mapped.ts_ms) == (
        original.event_id,
        original.run_id,
        original.ts_ms,
    )


def test_canonical_and_unrelated_cameras_pass_unchanged() -> None:
    events = [parse_table_event_line(line("G421")), parse_table_event_line(line("hall"))]
    assert apply_camera_aliases(events, {}) == events


@pytest.mark.parametrize("text", ["cam_g421", "=G421", "cam_g421=", "a=a", "cam g421=G421"])
def test_malformed_aliases_are_rejected(text: str) -> None:
    with pytest.raises(ValueError, match="alias"):
        parse_camera_alias(text)


# --- Recording identity ---------------------------------------------------------------------


def test_manifest_must_describe_the_run_and_the_events_camera() -> None:
    events = [parse_table_event_line(line("G421"))]
    check_manifest_matches_events(manifest(), "tbl_r", events, "e.jsonl")
    with pytest.raises(ExternalEventFormatError, match="run_id"):
        check_manifest_matches_events(manifest(), "other", events, "e.jsonl")
    with pytest.raises(ExternalEventFormatError, match="camera_id"):
        check_manifest_matches_events(manifest(camera_id="G420"), "tbl_r", events, "e.jsonl")
    late = [parse_table_event_line(line("G421", ts=300_001))]
    with pytest.raises(ExternalEventFormatError, match="duration_ms"):
        check_manifest_matches_events(manifest(), "tbl_r", late, "e.jsonl")


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ({"timeline": {"ts_convention": "opencv_pos_msec", "offset_ms": 0}}, "ts_convention"),
        ({"timeline": {"ts_convention": "frame_index", "offset_ms": 67}}, "offset_ms"),
        ({"manifest_version": "1.0"}, "manifest_version"),
    ],
)
def test_manifests_with_unsupported_timelines_are_refused(
    bad: dict[str, Any], message: str
) -> None:
    with pytest.raises(ExternalEventFormatError, match=message):
        manifest(**bad)


def test_same_recording_is_accepted() -> None:
    check_recording_identity("r", "G421", manifest(), media(), None)
    check_recording_identity("r", "G421", None, None, None)  # nothing stored, nothing to prove


def test_another_recording_of_the_same_camera_is_refused() -> None:
    cal = manifest(recording={"media_id": CAL, "sha256": SHA_CAL, "frame_count": 9002, "fps": 30.0})
    with pytest.raises(RecordingMismatchError, match="is not the run's media"):
        check_recording_identity("r", "G421", cal, media(), None)


def test_a_manifest_is_required_when_the_run_already_holds_media() -> None:
    with pytest.raises(RecordingMismatchError, match="--manifest"):
        check_recording_identity("r", "G421", None, media(), None)


def test_frame_count_fps_and_sha_must_agree() -> None:
    with pytest.raises(RecordingMismatchError, match="frame_count"):
        check_recording_identity("r", "G421", manifest(), media(frame_count=9000), None)
    with pytest.raises(RecordingMismatchError, match="frame rate"):
        check_recording_identity("r", "G421", manifest(), media(nominal_fps=25.0), None)
    with pytest.raises(RecordingMismatchError, match="SHA-256"):
        check_recording_identity("r", "G421", manifest(), media(source={"sha256": SHA_CAL}), None)


def test_table_recording_metadata_round_trip() -> None:
    metadata = table_recordings_metadata(manifest())
    stored = stored_table_recording(metadata, "G421")
    assert stored is not None
    assert stored["sha256"] == SHA_MAIN
    assert stored["ts_convention"] == "frame_index"
    check_recording_identity("r", "G421", manifest(), None, stored)
    other = manifest(recording={"media_id": MAIN, "sha256": SHA_CAL})
    with pytest.raises(RecordingMismatchError, match="SHA-256"):
        check_recording_identity("r", "G421", other, None, stored)


# --- Inventory compatibility with runs stored before Stage 8B --------------------------------


def _inventory(**t01: Any) -> CameraInventory:
    return CameraInventory(
        camera_id="hall",
        source="sample_camera_hall.json",
        tables=(InventoryTable(table_id="T01", zone="window", seat_count=4, **t01),),
    )


def test_a_pre_8b_inventory_matches_the_same_config_with_geometry() -> None:
    legacy = _inventory()
    current = _inventory(table_outline=((0.1, 0.1), (0.2, 0.1), (0.2, 0.2)))
    assert legacy.compatible_with(current)
    assert current.compatible_with(legacy)


def test_different_core_fields_or_monitoring_are_still_a_mismatch() -> None:
    legacy = _inventory()
    assert not legacy.compatible_with(_inventory(excluded=True))
    occupancy_only = _inventory(
        monitor_dirty=False, table_outline=((0.1, 0.1), (0.2, 0.1), (0.2, 0.2))
    )
    assert legacy.compatible_with(occupancy_only) is True  # legacy never stored monitoring
    assert not _inventory(table_outline=((0.1, 0.1), (0.2, 0.1), (0.2, 0.2))).compatible_with(
        occupancy_only
    )


# --- Verified pre-1.1 timeline correction ----------------------------------------------------


def test_legacy_opencv_timeline_is_moved_to_the_frame_grid() -> None:
    # Pre-1.1 producer at 30 fps: frame k was stamped round((k + 2) * 1000 / 30).
    events = [parse_table_event_line(line("G421", ts)) for ts in (67, 2067, 6067, 8567, 300_000)]
    for raw, k in zip(events, (0, 60, 180, 255, 8998), strict=True):
        assert raw.ts_ms == round((k + 2) * 1000 / 30)
    corrected = correct_legacy_opencv_timeline(events, 30.0)
    assert [e.ts_ms for e in corrected] == [0, 2000, 6000, 8500, 299_933]
    assert [e.producer_ts_ms for e in corrected] == [67, 2067, 6067, 8567, 300_000]
    assert [e.event_id for e in corrected] == [e.event_id for e in events]


@pytest.mark.parametrize("ts", [0, 33, 2080])
def test_off_grid_or_impossible_legacy_times_are_refused(ts: int) -> None:
    with pytest.raises(LegacyTimelineError):
        correct_legacy_opencv_timeline([parse_table_event_line(line("G421", ts))], 30.0)


def test_contract_1_1_files_are_never_shifted() -> None:
    record = line("G421", 66_000, state="dirty", prev_state="occupied", departure_ms=41_000)
    with pytest.raises(LegacyTimelineError):
        correct_legacy_opencv_timeline([parse_table_event_line(record)], 30.0)


def test_camera_metadata_is_kept_from_the_config() -> None:
    from delever_visitors.integrations.table_camera_config import parse_camera_config

    text = json.dumps(
        {
            "camera_id": "G421",
            "clip_id": "g421_1650_cafe_lobby",
            "resolution": {"width": 1920, "height": 1072},
            "fps_hint": 30.0,
            "sample_fps": 2.0,
            "tables": [{"table_id": "T01", "seat_count": 4}],
        }
    )
    inventory = parse_camera_config(text, source_name="g421.json")
    assert inventory.resolution is not None
    assert (inventory.resolution.width, inventory.resolution.height) == (1920, 1072)
    assert (inventory.clip_id, inventory.fps_hint, inventory.sample_fps) == (
        "g421_1650_cafe_lobby",
        30.0,
        2.0,
    )
