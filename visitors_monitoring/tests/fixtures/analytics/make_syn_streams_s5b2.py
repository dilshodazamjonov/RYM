"""Regenerate the SYNTHETIC Stage 5B.2 stream fixture (not CV output).

    uv run --no-sync python tests/fixtures/analytics/make_syn_streams_s5b2.py

Writes tests/fixtures/analytics/syn_streams_s5b2/G901/ with every record validated
by the backend's consumer models, so the files follow Stage 4B schema 1.0.
"""

import json
from pathlib import Path
from typing import Any, cast

from delever_visitors.domain.events import dump_event_json, parse_event
from delever_visitors.domain.identifiers import make_visitor_event_id
from delever_visitors.domain.visitor_records import (
    QueueSample,
    SpatialBin,
    VisitorSession,
    ZoneStay,
)

RUN, CAM = "syn_streams_s5b2", "G901"
OUT = Path(__file__).resolve().parent / RUN / CAM
BASE = {"schema_version": "1.0", "run_id": RUN, "camera_id": CAM}


def session(sid: str, track: str, **kw: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        **BASE,
        "record_type": "visitor_session",
        "session_id": sid,
        "track_id": track,
        "origin": "appeared",
        "end": "track_lost",
        "entry_ts_ms": None,
        "entry_gate_id": None,
        "entry_counted": False,
        "exit_ts_ms": None,
        "exit_gate_id": None,
        "exit_counted": False,
        "complete": False,
        "visit_duration_ms": None,
        "counter_interaction": False,
        "queue_interaction": None,
        "coffee_interaction": False,
        "seating_interaction": False,
        "zone_history": [],
        "journey": "appeared>lost",
        "reliable_coverage": 0.95,
        "max_reliable_gap_ms": 200,
        "observability": "sufficient",
        "visit_outcome": None,
        "potentially_unserved": False,
        "uncertainty_reasons": [],
    }
    record.update(kw)
    record["observed_duration_ms"] = int(record["last_observed_ts_ms"]) - int(
        record["first_observed_ts_ms"]
    )
    return VisitorSession.model_validate(record).model_dump(mode="json")


def stay(
    iid: str, sid: str, track: str, zone: str, kind: str, start: int, end: int, **kw: Any
) -> dict[str, Any]:
    record: dict[str, Any] = {
        **BASE,
        "record_type": "zone_interaction",
        "interaction_id": iid,
        "session_id": sid,
        "track_id": track,
        "zone_id": zone,
        "kind": kind,
        "start_ts_ms": start,
        "end_ts_ms": end,
        "dwell_ms": end - start,
        "complete": True,
        "end_reason": "left_zone",
        "observed_samples": (end - start) // 100,
        "unreliable_samples": 0,
        "max_gap_ms": 200,
        "quality": "good",
        "queue_status": None,
        "queue_outcome": None,
        "slow_ms": None,
        "progress_toward_counter": None,
    }
    record.update(kw)
    return ZoneStay.model_validate(record).model_dump(mode="json")


sessions = [
    # Complete journey with a queue wait and a counter interaction.
    session(
        "G901-1.s1",
        "G901-1",
        origin="confirmed_entry",
        end="confirmed_exit",
        first_observed_ts_ms=1500,
        last_observed_ts_ms=41000,
        entry_ts_ms=2000,
        entry_gate_id="door",
        entry_counted=True,
        exit_ts_ms=40000,
        exit_gate_id="door",
        exit_counted=True,
        complete=True,
        visit_duration_ms=38000,
        counter_interaction=True,
        queue_interaction="waiting",
        journey="entry>queue>counter>exit",
        visit_outcome="counter_interaction_observed",
    ),
    # Complete journey without a counter interaction.
    session(
        "G901-2.s1",
        "G901-2",
        origin="confirmed_entry",
        end="confirmed_exit",
        first_observed_ts_ms=4800,
        last_observed_ts_ms=31000,
        entry_ts_ms=5000,
        entry_gate_id="door",
        entry_counted=True,
        exit_ts_ms=30000,
        exit_gate_id="door",
        exit_counted=True,
        complete=True,
        visit_duration_ms=25000,
        journey="entry>lounge>exit",
        visit_outcome="no_counter_interaction_observed",
        potentially_unserved=True,
    ),
    # Lost track: never an exit.
    session("G901-3.s1", "G901-3", first_observed_ts_ms=10000, last_observed_ts_ms=20000),
]
stays = [
    stay(
        "G901-1.s1.z1",
        "G901-1.s1",
        "G901-1",
        "queue",
        "queue",
        6000,
        20000,
        queue_status="waiting",
        queue_outcome="reached_service",
        slow_ms=12000,
        progress_toward_counter=0.1,
    ),
    stay("G901-1.s1.z2", "G901-1.s1", "G901-1", "counter", "counter", 21000, 30000),
    stay("G901-2.s1.z1", "G901-2.s1", "G901-2", "lounge", "lounge", 8000, 12000),
    stay(
        "G901-3.s1.z1",
        "G901-3.s1",
        "G901-3",
        "queue",
        "queue",
        12000,
        19500,
        complete=False,
        end_reason="track_lost",
        queue_status="candidate",
        queue_outcome="unknown",
    ),
]
queue = []
for ts in range(0, 50001, 1000):
    if 25000 < ts < 35000:  # a 10 s gap without samples: never counted as an empty queue
        continue
    waiting = 1 if 11000 <= ts <= 20000 else 0
    candidates = waiting + (1 if 12000 <= ts <= 19000 else 0)
    queue.append(
        QueueSample.model_validate(
            {
                **BASE,
                "record_type": "queue_sample",
                "zone_id": "queue",
                "ts_ms": ts,
                "candidates": candidates,
                "waiting": waiting,
            }
        ).model_dump(mode="json")
    )
queue.append(
    QueueSample.model_validate(
        {
            **BASE,
            "record_type": "queue_sample",
            "zone_id": "queue",
            "ts_ms": 50000,
            "candidates": 0,
            "waiting": 0,
        }
    ).model_dump(mode="json")
)
spatial = []
for start, x, y, weight, sid in [
    (2000, 1.0, 1.0, 900, "G901-1.s1"),  # bottom-right edge -> last cell
    (3000, 0.0, 0.0, 1000, "G901-1.s1"),  # top-left corner
    (4000, 0.5, 0.5, 1000, "G901-1.s1"),
    (5000, 0.5, 0.5, 0, "G901-1.s1"),  # after a gap: no dwell
    (40000, 0.99, 0.2, 600, None),  # outside a session
]:
    spatial.append(
        SpatialBin.model_validate(
            {
                **BASE,
                "record_type": "spatial_observation",
                "track_id": "G901-1",
                "session_id": sid,
                "bin_start_ts_ms": start,
                "bin_end_ts_ms": start + 1000,
                "x": x,
                "y": y,
                "weight_ms": weight,
                "samples": 9,
                "zones": [],
                "reliability": "reliable",
            }
        ).model_dump(mode="json")
    )
events = []
for kind, ts, track, zone in [
    ("entered", 2000, "G901-1", "door"),
    ("entered", 5000, "G901-2", "door"),
    ("cashier_visited", 21000, "G901-1", "counter"),
    ("track_lost", 20000, "G901-3", None),
    ("exited", 30000, "G901-2", "door"),
    ("exited", 40000, "G901-1", "door"),
]:
    rec = {
        **BASE,
        "event_id": make_visitor_event_id(
            run_id=RUN,
            camera_id=CAM,
            track_id=track,
            event_type=cast(Any, kind),
            ts_ms=ts,
            zone_id=zone,
        ),
        "ts_ms": ts,
        "source": "visitor_pipeline",
        "track_id": track,
        "type": kind,
    }
    if zone:
        rec["zone_id"] = zone
    events.append(dump_event_json(parse_event(rec)))
report = {
    "schema_version": "1.0",
    "run_id": RUN,
    "camera_id": CAM,
    "status": "completed",
    "note": "SYNTHETIC test fixture (Stage 5B.2); not produced by the CV pipeline",
    "input": {
        "config_path": "config/cameras/visitor_events/SYNTHETIC.json",
        "config_status": "synthetic",
        "tracking_run_id": "syn_tracking_s5b2",
    },
    "effective_config": {
        "thresholds": {
            "crossing": {"max_completion_ms": 10000},
            "zones": {"enter_ms": 600, "exit_ms": 1000, "min_dwell_ms": 2000, "max_gap_ms": 1500},
            "queue": {"sample_interval_ms": 1000, "service_link_ms": 5000},
            "sessions": {"track_retention_ms": 5000},
            "spatial": {"bin_ms": 1000, "max_weight_ms": 1000},
        },
        "zones": [
            {"zone_id": "counter", "kind": "counter", "min_dwell_ms": 3000},
            {"zone_id": "queue", "kind": "queue", "min_dwell_ms": None},
            {"zone_id": "lounge", "kind": "lounge", "min_dwell_ms": None},
        ],
    },
    "counts": {"counting_gates": ["door"]},
    "diagnostics": {
        "processing": {"first_ts_ms": 0, "last_ts_ms": 50000, "max_record_gap_ms": 100}
    },
    "warnings": ["synthetic"],
}
OUT.mkdir(parents=True, exist_ok=True)
for name, rows in [
    ("sessions", sessions),
    ("zone_interactions", stays),
    ("queue_samples", queue),
    ("spatial_observations", spatial),
]:
    (OUT / f"{name}.jsonl").write_text(
        "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    )
(OUT / "events.jsonl").write_text("\n".join(events) + "\n")
(OUT / "report.json").write_text(json.dumps(report, indent=2) + "\n")
print(f"wrote {OUT}")
