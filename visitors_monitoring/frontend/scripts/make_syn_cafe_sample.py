"""Regenerate the SYNTHETIC café sample used by the stack's default `sample` mode.

    cd visitors_monitoring && .venv/bin/python frontend/scripts/make_syn_cafe_sample.py [--check]

Writes frontend/fixtures/syn_cafe_sample/S901/: a completed Stage 4B-shaped directory
(events, the four 5B.2 streams and report.json) for run `syn_cafe_sample` on the
fictitious camera `S901`. Every record is validated with the backend's consumer models and
the output is byte-for-byte deterministic. `--check` regenerates in memory and fails if the
tracked files differ.

This is NOT CV output and NOT MEVA footage: seven scripted visitors on an invented floor
plan, so a clean clone can demonstrate the Manager summary, movement heatmap and Replay
without the private local exports. It carries no evaluation and supports no accuracy claim.
"""

import argparse
import itertools
import json
import sys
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

RUN, CAM = "syn_cafe_sample", "S901"
END_MS = 180_000
OUT = Path(__file__).resolve().parent.parent / "fixtures" / RUN / CAM
BASE = {"schema_version": "1.0", "run_id": RUN, "camera_id": CAM}

# Invented floor plan (normalised image coordinates).
DOOR, QUEUE, COUNTER, LOUNGE, WINDOW = (
    (0.9, 0.58),
    (0.58, 0.46),
    (0.4, 0.34),
    (0.2, 0.72),
    (0.32, 0.86),
)

# Seven scripted visitors: (track, origin, first_ms, last_ms, entry_ms, exit_ms, end, waypoints,
# stays [(zone, kind, start, end, extra)], counter visit start times).
VISITORS: list[dict[str, Any]] = [
    {
        "n": 1,
        "origin": "present_at_start",
        "first": 0,
        "last": 12_500,
        "entry": None,
        "exit": 12_000,
        "end": "confirmed_exit",
        "path": [(0, COUNTER), (7_000, COUNTER), (12_000, DOOR)],
        "stays": [("counter", "counter", 1_000, 7_000, {})],
        "cashier": [1_000],
    },
    {
        "n": 2,
        "origin": "confirmed_entry",
        "first": 7_500,
        "last": 96_500,
        "entry": 8_000,
        "exit": 96_000,
        "end": "confirmed_exit",
        "path": [
            (8_000, DOOR),
            (14_000, QUEUE),
            (30_000, QUEUE),
            (31_000, COUNTER),
            (40_000, COUNTER),
            (44_000, LOUNGE),
            (90_000, LOUNGE),
            (96_000, DOOR),
        ],
        "stays": [
            (
                "queue",
                "queue",
                14_000,
                30_000,
                {
                    "queue_status": "waiting",
                    "queue_outcome": "reached_service",
                    "slow_ms": 12_000,
                    "progress_toward_counter": 0.2,
                },
            ),
            ("counter", "counter", 31_000, 40_000, {}),
            ("lounge", "lounge", 44_000, 90_000, {}),
        ],
        "cashier": [31_000],
    },
    {
        "n": 3,
        "origin": "confirmed_entry",
        "first": 19_500,
        "last": 60_500,
        "entry": 20_000,
        "exit": 60_000,
        "end": "confirmed_exit",
        "path": [(20_000, DOOR), (42_000, COUNTER), (50_000, COUNTER), (60_000, DOOR)],
        "stays": [("counter", "counter", 42_000, 50_000, {})],
        "cashier": [42_000],
    },
    {
        "n": 4,
        "origin": "confirmed_entry",
        "first": 34_500,
        "last": 134_000,
        "entry": 35_000,
        "exit": None,
        "end": "track_lost",
        "path": [(35_000, DOOR), (40_000, WINDOW), (130_000, WINDOW), (134_000, LOUNGE)],
        "stays": [("lounge", "lounge", 40_000, 130_000, {})],
        "cashier": [],
    },
    {
        "n": 5,
        "origin": "confirmed_entry",
        "first": 69_500,
        "last": 140_500,
        "entry": 70_000,
        "exit": 140_000,
        "end": "confirmed_exit",
        "path": [
            (70_000, DOOR),
            (76_000, QUEUE),
            (88_000, QUEUE),
            (89_000, COUNTER),
            (97_000, COUNTER),
            (104_000, LOUNGE),
            (116_000, LOUNGE),
            (120_000, COUNTER),
            (126_000, COUNTER),
            (140_000, DOOR),
        ],
        "stays": [
            (
                "queue",
                "queue",
                76_000,
                88_000,
                {
                    "queue_status": "waiting",
                    "queue_outcome": "reached_service",
                    "slow_ms": 8_000,
                    "progress_toward_counter": 0.3,
                },
            ),
            ("counter", "counter", 89_000, 97_000, {}),
            ("lounge", "lounge", 104_000, 116_000, {}),
            ("counter", "counter", 120_000, 126_000, {}),
        ],
        "cashier": [89_000, 120_000],
    },
    {
        "n": 6,
        "origin": "confirmed_entry",
        "first": 109_500,
        "last": END_MS,
        "entry": 110_000,
        "exit": None,
        "end": "recording_ended",
        "path": [
            (110_000, DOOR),
            (118_000, LOUNGE),
            (146_000, LOUNGE),
            (150_000, COUNTER),
            (158_000, COUNTER),
            (170_000, WINDOW),
            (END_MS, WINDOW),
        ],
        "stays": [
            ("lounge", "lounge", 118_000, 146_000, {}),
            ("counter", "counter", 150_000, 158_000, {}),
        ],
        "cashier": [150_000],
    },
    {
        "n": 7,
        "origin": "confirmed_entry",
        "first": 159_500,
        "last": END_MS,
        "entry": 160_000,
        "exit": None,
        "end": "recording_ended",
        "path": [(160_000, DOOR), (165_000, LOUNGE), (END_MS, LOUNGE)],
        "stays": [
            (
                "lounge",
                "lounge",
                165_000,
                END_MS,
                {"complete": False, "end_reason": "recording_ended"},
            )
        ],
        "cashier": [],
    },
]


def track(v: dict[str, Any]) -> str:
    return f"{CAM}-{v['n']}"


def position(path: list[tuple[int, tuple[float, float]]], ts: int) -> tuple[float, float]:
    if ts <= path[0][0]:
        return path[0][1]
    for (t0, p0), (t1, p1) in itertools.pairwise(path):
        if t0 <= ts <= t1:
            f = (ts - t0) / (t1 - t0) if t1 > t0 else 0.0
            return (round(p0[0] + f * (p1[0] - p0[0]), 4), round(p0[1] + f * (p1[1] - p0[1]), 4))
    return path[-1][1]


def session(v: dict[str, Any]) -> dict[str, Any]:
    complete = v["entry"] is not None and v["exit"] is not None
    counter = bool(v["cashier"])
    queue = "waiting" if any(z == "queue" for z, *_ in v["stays"]) else None
    record = {
        **BASE,
        "record_type": "visitor_session",
        "session_id": f"{track(v)}.s1",
        "track_id": track(v),
        "origin": v["origin"],
        "end": v["end"],
        "first_observed_ts_ms": v["first"],
        "last_observed_ts_ms": v["last"],
        "observed_duration_ms": v["last"] - v["first"],
        "entry_ts_ms": v["entry"],
        "entry_gate_id": "door" if v["entry"] is not None else None,
        "entry_counted": v["entry"] is not None,
        "exit_ts_ms": v["exit"],
        "exit_gate_id": "door" if v["exit"] is not None else None,
        "exit_counted": v["exit"] is not None,
        "complete": complete,
        "visit_duration_ms": v["exit"] - v["entry"] if complete else None,
        "counter_interaction": counter,
        "queue_interaction": queue,
        "coffee_interaction": False,
        "seating_interaction": any(z == "lounge" for z, *_ in v["stays"]),
        "zone_history": [],
        "journey": ">".join(
            ["entry" if v["entry"] is not None else "start"]
            + [z for z, *_ in v["stays"]]
            + ["exit" if v["exit"] is not None else ("lost" if v["end"] == "track_lost" else "end")]
        ),
        "reliable_coverage": 0.97,
        "max_reliable_gap_ms": 200,
        "observability": "sufficient",
        "visit_outcome": (
            ("counter_interaction_observed" if counter else "no_counter_interaction_observed")
            if complete
            else None
        ),
        "potentially_unserved": complete and not counter,
        "uncertainty_reasons": [],
    }
    return VisitorSession.model_validate(record).model_dump(mode="json")


def stays(v: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for i, (zone, kind, start, end, extra) in enumerate(v["stays"], start=1):
        record = {
            **BASE,
            "record_type": "zone_interaction",
            "interaction_id": f"{track(v)}.s1.z{i}",
            "session_id": f"{track(v)}.s1",
            "track_id": track(v),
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
            **extra,
        }
        rows.append(ZoneStay.model_validate(record).model_dump(mode="json"))
    return rows


def spatial(v: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    start = v["first"] - v["first"] % 1000
    for bin_start in range(start, v["last"], 1000):
        lo, hi = max(bin_start, v["first"]), min(bin_start + 1000, v["last"])
        if hi <= lo:
            continue
        x, y = position(v["path"], (lo + hi) // 2)
        zones = [z for z, _k, s, e, _x in v["stays"] if s <= (lo + hi) // 2 < e]
        record = {
            **BASE,
            "record_type": "spatial_observation",
            "track_id": track(v),
            "session_id": f"{track(v)}.s1",
            "bin_start_ts_ms": bin_start,
            "bin_end_ts_ms": bin_start + 1000,
            "x": x,
            "y": y,
            "weight_ms": hi - lo,
            "samples": max(1, (hi - lo) // 100),
            "zones": zones,
            "reliability": "reliable",
        }
        rows.append(SpatialBin.model_validate(record).model_dump(mode="json"))
    return rows


def queue_samples() -> list[dict[str, Any]]:
    waits = [(s, e) for v in VISITORS for z, _k, s, e, _x in v["stays"] if z == "queue"]
    rows = []
    for ts in range(0, END_MS + 1, 1000):
        waiting = sum(1 for s, e in waits if s <= ts < e)
        rows.append(
            QueueSample.model_validate(
                {
                    **BASE,
                    "record_type": "queue_sample",
                    "zone_id": "queue",
                    "ts_ms": ts,
                    "candidates": waiting,
                    "waiting": waiting,
                }
            ).model_dump(mode="json")
        )
    return rows


def events() -> list[str]:
    raw: list[tuple[str, int, str, str | None]] = []
    for v in VISITORS:
        if v["entry"] is not None:
            raw.append(("entered", v["entry"], track(v), "door"))
        if v["exit"] is not None:
            raw.append(("exited", v["exit"], track(v), "door"))
        raw += [("cashier_visited", ts, track(v), "counter") for ts in v["cashier"]]
        if v["end"] == "track_lost":
            raw.append(("track_lost", v["last"], track(v), None))
    out = []
    for kind, ts, trk, zone in sorted(raw, key=lambda r: (r[1], r[2])):
        rec: dict[str, Any] = {
            **BASE,
            "event_id": make_visitor_event_id(
                run_id=RUN,
                camera_id=CAM,
                track_id=trk,
                event_type=cast(Any, kind),
                ts_ms=ts,
                zone_id=zone,
            ),
            "ts_ms": ts,
            "source": "visitor_pipeline",
            "track_id": trk,
            "type": kind,
        }
        if zone:
            rec["zone_id"] = zone
        out.append(dump_event_json(parse_event(rec)))
    return out


REPORT: dict[str, Any] = {
    "schema_version": "1.0",
    "run_id": RUN,
    "camera_id": CAM,
    "status": "completed",
    "note": "SYNTHETIC demo sample: scripted visitors on an invented floor plan; not CV output",
    "input": {
        "config_path": "frontend/fixtures/syn_cafe_sample/SYNTHETIC",
        "config_status": "synthetic",
        "geometry_source": "synthetic",
        "tracking_run_id": "syn_cafe_sample_tracks",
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
        "processing": {"first_ts_ms": 0, "last_ts_ms": END_MS, "max_record_gap_ms": 100}
    },
    "warnings": ["synthetic"],
}


def render() -> dict[str, str]:
    def jsonl(rows: list[dict[str, Any]]) -> str:
        return "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)

    return {
        "events.jsonl": "\n".join(events()) + "\n",
        "sessions.jsonl": jsonl([session(v) for v in VISITORS]),
        "zone_interactions.jsonl": jsonl([s for v in VISITORS for s in stays(v)]),
        "queue_samples.jsonl": jsonl(queue_samples()),
        "spatial_observations.jsonl": jsonl([b for v in VISITORS for b in spatial(v)]),
        "report.json": json.dumps(REPORT, indent=2) + "\n",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="fail if the tracked fixture differs")
    files = render()
    if parser.parse_args().check:
        stale = [
            n
            for n, text in files.items()
            if not (OUT / n).is_file() or (OUT / n).read_text() != text
        ]
        if stale:
            print(f"fixture out of date: {', '.join(stale)}", file=sys.stderr)
            return 1
        print(f"fixture up to date: {OUT}")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (OUT / name).write_text(text)
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
