"""Generate camera_config.schema.json, sample_camera_hall.json, and sample_table_events.jsonl for Dilshod."""

from __future__ import annotations

from pathlib import Path

from delever_vision.config import (
    CameraConfig,
    Resolution,
    SeatZone,
    StateMachineConfig,
    TableConfig,
    export_camera_config_schema,
)
from delever_vision.events import TableState, write_events_jsonl
from delever_vision.state_machine import TableObservation, TableStateMachine


def build_sample_camera_config() -> CameraConfig:
    return CameraConfig(
        camera_id="hall",
        clip_id="sample_cafe_hall",
        video_path="data/clips/sample_cafe_hall.mp4",
        split="demo",
        resolution=Resolution(width=1280, height=720),
        fps_hint=30.0,
        sample_fps=2.0,
        tables=[
            TableConfig(
                table_id="T01",
                zone="window",
                seat_count=4,
                table_outline=[[0.10, 0.48], [0.28, 0.48], [0.30, 0.64], [0.08, 0.64]],
                seat_zones=[
                    SeatZone(
                        seat_id="T01_N",
                        polygon=[[0.09, 0.36], [0.29, 0.36], [0.28, 0.48], [0.10, 0.48]],
                    ),
                    SeatZone(
                        seat_id="T01_S",
                        polygon=[[0.07, 0.64], [0.31, 0.64], [0.32, 0.78], [0.06, 0.78]],
                    ),
                ],
            ),
            TableConfig(
                table_id="T02",
                zone="center",
                seat_count=2,
                table_outline=[[0.44, 0.46], [0.58, 0.46], [0.59, 0.60], [0.43, 0.60]],
                seat_zones=[
                    SeatZone(
                        seat_id="T02_W",
                        polygon=[[0.36, 0.44], [0.44, 0.44], [0.43, 0.62], [0.35, 0.62]],
                    ),
                    SeatZone(
                        seat_id="T02_E",
                        polygon=[[0.58, 0.44], [0.66, 0.44], [0.67, 0.62], [0.59, 0.62]],
                    ),
                ],
            ),
            TableConfig(
                table_id="T04",
                zone="window",
                seat_count=4,
                table_outline=[[0.72, 0.48], [0.90, 0.48], [0.92, 0.65], [0.70, 0.65]],
                seat_zones=[
                    SeatZone(
                        seat_id="T04_N",
                        polygon=[[0.71, 0.35], [0.91, 0.35], [0.90, 0.48], [0.72, 0.48]],
                    ),
                    SeatZone(
                        seat_id="T04_S",
                        polygon=[[0.69, 0.65], [0.93, 0.65], [0.94, 0.79], [0.68, 0.79]],
                    ),
                ],
            ),
        ],
        thresholds=StateMachineConfig(),
    )


def generate_sample_events(run_id: str = "demo1") -> list:
    # Pinned fixture timings matching visitors_monitoring/tests/integration/test_otabek_sample.py
    cfg = StateMachineConfig(
        occupied_enter_ms=5000,
        absence_grace_ms=15000,
        reoccupy_dirty_confirm_ms=10000,
        dirty_confirm_ms=3000,
        clear_confirm_ms=5000,
        cleaning_alert_delay_ms=60000,
        vote_window_size=3,
        items_enter_votes=2,
        items_exit_votes=0,
        seated_enter_votes=2,
        seated_exit_votes=0,
    )
    t01 = TableStateMachine(run_id, "hall", "T01", config=cfg)
    t02 = TableStateMachine(run_id, "hall", "T02", config=cfg)
    t04 = TableStateMachine(run_id, "hall", "T04", config=cfg)

    for ts in range(0, 140_001, 1000):
        # T01: starts clear, guests sit at 10s, brief absence 40-48s (ignored), leave clear at 80s
        if ts < 10_000:
            t01.update(TableObservation(ts_ms=ts, seated_person_present=False, items_present=False))
        elif ts < 40_000:
            t01.update(TableObservation(ts_ms=ts, seated_person_present=True, person_in_table_area=True, items_present=True))
        elif ts < 48_000:
            t01.update(TableObservation(ts_ms=ts, seated_person_present=False, items_present=True))
        elif ts < 80_000:
            t01.update(TableObservation(ts_ms=ts, seated_person_present=True, person_in_table_area=True, items_present=True))
        else:
            t01.update(TableObservation(ts_ms=ts, seated_person_present=False, items_present=False))

        # T02: stays clear except brief camera dropout 60-66s
        if 60_000 <= ts <= 66_000:
            t02.update(TableObservation(ts_ms=ts, frame_ok=False, confidence=0.0, occlusion_ratio=1.0))
        else:
            t02.update(TableObservation(ts_ms=ts, seated_person_present=False, items_present=False))

        # T04: starts occupied, guests leave dishes at 15s -> dirty at 30s -> cleaning_opened at 75s -> waiter clears 105-115s -> clear & resolved at ~120s
        if ts < 15_000:
            t04.update(TableObservation(ts_ms=ts, seated_person_present=True, person_in_table_area=True, items_present=True))
        elif ts < 105_000:
            t04.update(
                TableObservation(
                    ts_ms=ts,
                    seated_person_present=False,
                    items_present=True,
                    snapshot_path="snapshots/demo1_hall_T04_dirty.jpg",
                )
            )
        elif ts < 115_000:
            t04.update(
                TableObservation(
                    ts_ms=ts,
                    seated_person_present=False,
                    person_in_table_area=True,
                    items_present=(ts < 112_000),
                    occlusion_ratio=0.35,
                )
            )
        else:
            t04.update(
                TableObservation(
                    ts_ms=ts,
                    seated_person_present=False,
                    person_in_table_area=False,
                    items_present=False,
                    snapshot_path="snapshots/demo1_hall_T04_clear.jpg",
                )
            )

    all_events = sorted(
        [*t01.events, *t02.events, *t04.events],
        key=lambda e: (e.ts_ms, e.table_id, e.event_id),
    )
    return all_events


def main() -> None:
    export_camera_config_schema(Path("configs/camera_config.schema.json"))
    sample_cfg = build_sample_camera_config()
    sample_cfg.to_json_file(Path("configs/sample_camera_hall.json"))
    events = generate_sample_events(run_id="demo1")
    count = write_events_jsonl(events, Path("handoff/sample_table_events.jsonl"))
    print(f"Exported schema, sample camera config, and {count} sample events.")


if __name__ == "__main__":
    main()
