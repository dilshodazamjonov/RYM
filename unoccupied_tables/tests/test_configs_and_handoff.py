"""Validate all clip camera configs, manifest, and Dilshod handoff JSONL events."""

from __future__ import annotations

import json
from pathlib import Path

from delever_vision.config import CameraConfig
from delever_vision.events import read_events_jsonl


def test_all_clip_configs_are_valid() -> None:
    cfg_dir = Path("configs/clips")
    cfg_files = sorted(cfg_dir.glob("*.json"))
    assert len(cfg_files) >= 5

    eval_count = 0
    for path in cfg_files:
        cfg = CameraConfig.from_json_file(path)
        assert len(cfg.tables) >= 2
        for table in cfg.tables:
            assert table.seat_count >= 1
            assert len(table.table_outline) >= 3
            assert len(table.seat_zones) >= 1
        if cfg.split == "eval":
            eval_count += 1

    assert 2 <= eval_count <= 3


def test_clips_manifest_records_source_and_license() -> None:
    manifest = json.loads(Path("configs/clips_manifest.json").read_text(encoding="utf-8"))
    clips = manifest["clips"]
    assert 5 <= len(clips) <= 10
    eval_clips = [c for c in clips if c["split"] == "eval"]
    assert 2 <= len(eval_clips) <= 3
    for clip in clips:
        assert clip["source_url"].startswith("https://")
        assert clip["license"]
        assert clip["author"]


def test_handoff_sample_events_parse_cleanly() -> None:
    events = read_events_jsonl(Path("handoff/sample_table_events.jsonl"))
    assert len(events) == 11
    types = {e.type for e in events}
    assert {"table_state", "cleaning_opened", "cleaning_resolved"}.issubset(types)

    dirty = next(e for e in events if e.type == "table_state" and e.state and e.state.value == "dirty")
    opened = [e for e in events if e.type == "cleaning_opened"]
    resolved = [e for e in events if e.type == "cleaning_resolved"]
    assert len(opened) == 1 and len(resolved) == 1
    assert (dirty.table_id, dirty.ts_ms) == ("T04", 31_000)
    assert (opened[0].ts_ms, opened[0].duration_ms) == (76_000, 60_000)
    assert (resolved[0].ts_ms, resolved[0].duration_ms) == (119_000, 98_000)
    assert opened[0].incident_id == resolved[0].incident_id == "inc_T04_76000_d086020f"
    assert opened[0].table_id == resolved[0].table_id == "T04"
