"""End-to-end live table monitoring process for Dilshod's web app & backend.

Workflow:
1. Calibrate per-table clean tabletop references automatically from either:
   - an earliest 12 AM / quiet camera recording (`reference_video`),
   - a clean reference image (`reference_frame`), or
   - the fewest-people frames of the input video itself (`auto_reference=True`).
2. Process the video frame-by-frame with video timestamps (`ts_ms`), immediately:
   - flushing strict Dilshod-contract JSONL events (`events.jsonl`) so his importer
     ingests them losslessly and idempotently,
   - emitting live occupied / emptied / needs-cleaning / cleaned notifications
     (via Python callback, `live_notifications.jsonl`, optional stdout NDJSON,
     and live-updated `live_state.json` snapshot for the site),
   - saving tabletop crop evidence snapshots on cleaning alerts, and
   - optionally writing an annotated MP4 replay clip.
3. Compute offline post-run analytics (occupancy, turnover, cleaning delays,
   seating heatmap, and single- or multi-case location-issue flags).
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Literal

import cv2

from delever_vision.analytics import (
    AnalyticsConfig,
    ShiftAnalyticsReport,
    compute_multi_run_analytics,
    compute_table_analytics,
    render_seating_heatmap_png,
    write_analytics_report,
)
from delever_vision.config import CameraConfig, TableConfig
from delever_vision.detector import BaseTableDetector
from delever_vision.events import CONTRACT_VERSION, TableEvent, TableState, read_events_jsonl
from delever_vision.geometry import crop_tabletop
from delever_vision.pipeline import PipelineStats, _annotate_frame
from delever_vision.state_machine import TableStateMachine


LiveAction = Literal[
    "occupied",
    "emptied_clean",
    "emptied_dirty",
    "needs_cleaning",
    "cleaned",
    "review_needed",
    "visibility_lost",
    "visibility_restored",
    "initial_state",
    "monitoring_disabled",
]

# Reasons of the table_state transitions that accompany an incident outcome. Their
# notification is already given by the outcome event of the same tick, so they never
# produce a second "cleaned" (or a "cleaned" for a dismissal).
_OUTCOME_STATE_REASONS = frozenset({"table_cleared", "dirty_monitoring_disabled"})


@dataclass(frozen=True)
class LiveNotification:
    """Human-readable + structured live update consumed by the web app / notifier."""

    run_id: str
    camera_id: str
    ts_ms: int
    table_id: str
    zone: str
    seat_count: int
    action: LiveAction
    state: str
    message: str
    event_id: str
    incident_id: str | None = None
    duration_ms: int | None = None
    snapshot_path: str | None = None

    def to_compact_json(self) -> str:
        payload = {k: v for k, v in asdict(self).items() if v is not None}
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def frame_index_ts_ms(frame_index: int, fps: float) -> int:
    """Run-timeline milliseconds of a decoded frame (contract 1.1 `frame_index`)."""
    return int(round(frame_index * 1000.0 / fps))


def file_sha256(path: str | Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while block := handle.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def build_run_manifest(
    *,
    run_id: str,
    camera_config: CameraConfig,
    video_path: str | Path,
    frames_decoded: int | None,
    fps: float,
    width: int | None,
    height: int | None,
    detector_name: str,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run manifest (contract 1.1): which recording the events describe and how ts_ms was
    computed, so the consumer can refuse events of another recording."""
    video = Path(video_path)
    manifest: dict[str, Any] = {
        "manifest_version": CONTRACT_VERSION,
        "run_id": run_id,
        "camera_id": camera_config.camera_id,
        "clip_id": camera_config.clip_id,
        "recording": {
            "media_id": video.name,
            "sha256": file_sha256(video),
            # Null when processing stopped early (--max-seconds): only a full decode
            # establishes the recording's frame count and duration.
            "frame_count": frames_decoded,
            "fps": fps,
            "width": width,
            "height": height,
            "duration_ms": (
                None
                if frames_decoded is None
                else frame_index_ts_ms(max(0, frames_decoded - 1), fps)
            ),
        },
        "timeline": {
            "ts_convention": "frame_index",
            "offset_ms": 0,
            "sample_fps": camera_config.sample_fps,
        },
        "producer": {
            "package": "delever-vision",
            "contract_version": CONTRACT_VERSION,
            "detector": detector_name,
        },
        "dirty_monitoring": {
            "enabled": camera_config.thresholds.enable_dirty_detection,
            "disabled_tables": sorted(
                t.table_id for t in camera_config.tables if not t.monitor_dirty
            ),
        },
    }
    if config_path is not None:
        manifest["config"] = {"file": Path(config_path).name, "sha256": file_sha256(config_path)}
    return manifest


def event_to_live_notification(
    event: TableEvent,
    table: TableConfig,
    current_state: TableState,
) -> LiveNotification:
    """Map a low-level contract TableEvent into a clear live site notification."""
    tid = table.table_id
    action: LiveAction
    msg: str

    if event.type == "cleaning_opened":
        wait_s = (event.duration_ms or 0) // 1000
        action = "needs_cleaning"
        msg = f"ALERT: Table {tid} ({table.zone}) needs cleaning (dirty for {wait_s}s)."
    elif event.type == "cleaning_resolved":
        delay_s = (event.duration_ms or 0) // 1000
        action = "cleaned"
        msg = f"Table {tid} ({table.zone}) has been cleared and is ready (delay {delay_s}s)."
    elif event.type == "review_needed":
        action = "review_needed"
        msg = f"Review needed: guests seated at uncleared Table {tid} ({table.zone})."
    elif event.type == "cleaning_dismissed":
        action = "monitoring_disabled"
        msg = (
            f"Dirty monitoring switched off for Table {tid} ({table.zone}); its cleaning "
            "alert was closed without a cleaning."
        )
    else:
        # table_state transition
        st = event.state or current_state
        prev = event.prev_state
        if event.reason == "initial_observation":
            action = "initial_state"
            msg = f"Table {tid} ({table.zone}) initial status: {st.value}."
        elif st == TableState.UNKNOWN:
            action = "visibility_lost"
            msg = f"Table {tid} ({table.zone}) view unavailable ({event.reason or 'unknown'}); timers paused."
        elif prev == TableState.UNKNOWN:
            action = "visibility_restored"
            msg = f"Table {tid} ({table.zone}) view restored: {st.value}."
        elif st == TableState.OCCUPIED:
            action = "occupied"
            msg = f"Table {tid} ({table.zone}) has been occupied."
        elif st == TableState.DIRTY:
            action = "emptied_dirty"
            msg = f"Table {tid} ({table.zone}) has been emptied (items left behind)."
        elif st == TableState.CLEAR and prev == TableState.DIRTY and event.reason == "dirty_monitoring_disabled":
            action = "monitoring_disabled"
            msg = f"Dirty monitoring switched off for Table {tid} ({table.zone})."
        elif st == TableState.CLEAR and prev == TableState.DIRTY:
            action = "cleaned"
            msg = f"Table {tid} ({table.zone}) is now clean and available."
        else:
            action = "emptied_clean"
            msg = f"Table {tid} ({table.zone}) has been emptied and is clean."

    return LiveNotification(
        run_id=event.run_id,
        camera_id=event.camera_id,
        ts_ms=event.ts_ms,
        table_id=tid,
        zone=table.zone,
        seat_count=table.seat_count,
        action=action,
        state=(event.state or current_state).value,
        message=msg,
        event_id=event.event_id,
        incident_id=event.incident_id,
        duration_ms=event.duration_ms,
        snapshot_path=event.snapshot_path,
    )


def _write_live_state_snapshot(
    path: Path,
    *,
    run_id: str,
    camera_config: CameraConfig,
    ts_ms: int,
    tables: dict[str, TableConfig],
    machines: dict[str, TableStateMachine],
    recent_notifications: list[LiveNotification],
) -> None:
    """Write current floor table states + open alerts so Dilshod's site can read live state."""
    table_rows = []
    open_alerts = []
    for tid, sm in machines.items():
        tcfg = tables[tid]
        inc = sm.open_incident
        table_rows.append(
            {
                "table_id": tid,
                "zone": tcfg.zone,
                "seat_count": tcfg.seat_count,
                "state": sm.state.value,
                "is_occupied": sm.state == TableState.OCCUPIED,
                "dirty_monitoring_enabled": sm.cfg.enable_dirty_detection,
                "needs_cleaning": inc is not None,
                "observed_dirty_ms": sm.observed_dirty_ms,
                "incident_id": inc.incident_id if inc is not None else None,
            }
        )
        if inc is not None:
            open_alerts.append(
                {
                    "incident_id": inc.incident_id,
                    "table_id": tid,
                    "zone": tcfg.zone,
                    "opened_ts_ms": inc.opened_ts_ms,
                    "observed_dirty_ms": inc.observed_dirty_ms,
                }
            )

    payload = {
        "run_id": run_id,
        "camera_id": camera_config.camera_id,
        "clip_id": camera_config.clip_id,
        "video_ts_ms": ts_ms,
        "tables": table_rows,
        "open_cleaning_alerts": open_alerts,
        "recent_notifications": [
            {k: v for k, v in asdict(n).items() if v is not None}
            for n in recent_notifications[-15:]
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


@dataclass
class LiveProcessResult:
    stats: PipelineStats
    events: list[TableEvent]
    notifications: list[LiveNotification]
    analytics: ShiftAnalyticsReport | None = None


def run_live_table_process(
    video_path: str | Path,
    camera_config: CameraConfig,
    detector: BaseTableDetector,
    *,
    run_id: str,
    output_events_path: str | Path,
    output_notifications_path: str | Path | None = None,
    output_live_state_path: str | Path | None = None,
    output_video_path: str | Path | None = None,
    output_analytics_path: str | Path | None = None,
    output_heatmap_path: str | Path | None = None,
    compare_previous_events: list[Path] | None = None,
    analytics_config: AnalyticsConfig | None = None,
    snapshots_dir: str | Path | None = None,
    stream_stdout: bool = False,
    realtime_pace: bool = False,
    max_seconds: float | None = None,
    on_event: Callable[[TableEvent], None] | None = None,
    on_notification: Callable[[LiveNotification], None] | None = None,
    output_manifest_path: str | Path | None = None,
    config_path: str | Path | None = None,
) -> LiveProcessResult:
    """Stream video -> live occupied/emptied/needs-cleaning outputs -> offline shift analytics."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise FileNotFoundError(f"Could not open video: {video_path}")

    native_fps = float(cap.get(cv2.CAP_PROP_FPS) or camera_config.fps_hint or 30.0)
    if native_fps <= 0.0:
        native_fps = camera_config.fps_hint
    sample_interval_ms = int(round(1000.0 / camera_config.sample_fps))
    step_frames = max(1, int(round(native_fps / camera_config.sample_fps)))

    machines: dict[str, TableStateMachine] = {
        t.table_id: TableStateMachine(
            run_id=run_id,
            camera_id=camera_config.camera_id,
            table_id=t.table_id,
            config=camera_config.thresholds.model_copy(
                update={
                    "enable_dirty_detection": (
                        camera_config.thresholds.enable_dirty_detection and t.monitor_dirty
                    )
                }
            ),
            initial_state=TableState.UNKNOWN,
        )
        for t in camera_config.tables
        if not t.excluded
    }
    table_lookup = {t.table_id: t for t in camera_config.tables}

    ev_path = Path(output_events_path)
    ev_path.parent.mkdir(parents=True, exist_ok=True)
    notif_path = Path(output_notifications_path) if output_notifications_path else None
    if notif_path is not None:
        notif_path.parent.mkdir(parents=True, exist_ok=True)
    live_state_path = Path(output_live_state_path) if output_live_state_path else None
    snap_root = Path(snapshots_dir) if snapshots_dir else None
    if snap_root is not None:
        snap_root.mkdir(parents=True, exist_ok=True)

    writer: cv2.VideoWriter | None = None
    out_vid_str: str | None = None
    if output_video_path is not None:
        out_vid = Path(output_video_path)
        out_vid.parent.mkdir(parents=True, exist_ok=True)
        out_vid_str = str(out_vid.as_posix())

    all_events: list[TableEvent] = []
    all_notifications: list[LiveNotification] = []
    seen_event_ids: set[str] = set()
    announced: set[tuple[str, str | None, str]] = set()
    infer_times_ms: list[float] = []
    frames_processed = 0
    last_ts_ms = 0
    frame_idx = 0
    stopped_early = False
    first_frame_bg = None

    wall_start = time.perf_counter()
    ev_fh = ev_path.open("w", encoding="utf-8", newline="\n")
    notif_fh = notif_path.open("w", encoding="utf-8", newline="\n") if notif_path else None

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if first_frame_bg is None:
                first_frame_bg = frame.copy()

            # Contract 1.1: ts_ms = round(frame_index * 1000 / fps), frame 0 at 0 ms. OpenCV's
            # CAP_PROP_POS_MSEC after read() is two frames ahead on the MEVA AVIs (+66.7 ms).
            cur_ts_ms = frame_index_ts_ms(frame_idx, native_fps)
            if max_seconds is not None and cur_ts_ms > int(max_seconds * 1000):
                stopped_early = True
                break

            if frame_idx % step_frames == 0:
                ts_ms = cur_ts_ms
                if frames_processed > 0 and ts_ms <= last_ts_ms:
                    ts_ms = last_ts_ms + sample_interval_ms
                last_ts_ms = ts_ms

                if realtime_pace and frames_processed > 0:
                    target_wall = ts_ms / 1000.0
                    elapsed = time.perf_counter() - wall_start
                    if target_wall > elapsed:
                        time.sleep(min(1.0, target_wall - elapsed))

                t0 = time.perf_counter()
                observations, _ = detector.detect_frame(frame, ts_ms, camera_config)
                infer_times_ms.append((time.perf_counter() - t0) * 1000.0)

                tick_changed = False
                for table_id, sm in machines.items():
                    new_events = sm.update(observations[table_id])
                    outcome_in_tick = any(
                        e.type in {"cleaning_resolved", "cleaning_dismissed"} for e in new_events
                    )
                    for ev in new_events:
                        if ev.event_id in seen_event_ids:
                            continue
                        seen_event_ids.add(ev.event_id)
                        tick_changed = True

                        if snap_root is not None and ev.type in {
                            "cleaning_opened",
                            "cleaning_resolved",
                            "review_needed",
                            "cleaning_dismissed",
                        }:
                            crop = crop_tabletop(frame, table_lookup[table_id].table_outline)
                            if crop.size > 0:
                                snap_name = f"{run_id}_{camera_config.camera_id}_{table_id}_{ev.ts_ms}_{ev.type}.jpg"
                                snap_path = snap_root / snap_name
                                cv2.imwrite(str(snap_path), crop)
                                ev.snapshot_path = str(snap_path.as_posix())

                        # Immediately flush strict Dilshod-contract event JSONL
                        ev_fh.write(ev.to_compact_json() + "\n")
                        ev_fh.flush()
                        all_events.append(ev)

                        notif = event_to_live_notification(ev, table_lookup[table_id], sm.state)
                        # One notification per outcome: the state change that accompanies a
                        # resolution or dismissal in the same tick is not announced again,
                        # and no (incident, action) pair is ever announced twice.
                        if (
                            ev.type == "table_state"
                            and outcome_in_tick
                            and ev.reason in _OUTCOME_STATE_REASONS
                        ):
                            continue
                        notif_key = (table_id, ev.incident_id, notif.action)
                        if ev.incident_id is not None and notif_key in announced:
                            continue
                        announced.add(notif_key)
                        all_notifications.append(notif)
                        if notif_fh is not None:
                            notif_fh.write(notif.to_compact_json() + "\n")
                            notif_fh.flush()
                        if stream_stdout:
                            print(notif.to_compact_json(), flush=True)
                        if on_event is not None:
                            on_event(ev)
                        if on_notification is not None:
                            on_notification(notif)

                if live_state_path is not None and (tick_changed or frames_processed == 0):
                    _write_live_state_snapshot(
                        live_state_path,
                        run_id=run_id,
                        camera_config=camera_config,
                        ts_ms=ts_ms,
                        tables=table_lookup,
                        machines=machines,
                        recent_notifications=all_notifications,
                    )

                frames_processed += 1

            if output_video_path is not None:
                if writer is None:
                    h, w = frame.shape[:2]
                    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                    writer = cv2.VideoWriter(str(output_video_path), fourcc, native_fps, (w, h))
                writer.write(
                    _annotate_frame(frame, cur_ts_ms, detector.name, table_lookup, machines)
                )

            frame_idx += 1
    finally:
        cap.release()
        if writer is not None:
            writer.release()
        ev_fh.close()
        if notif_fh is not None:
            notif_fh.close()

    # Final live-state snapshot at end of video
    if live_state_path is not None:
        _write_live_state_snapshot(
            live_state_path,
            run_id=run_id,
            camera_config=camera_config,
            ts_ms=last_ts_ms,
            tables=table_lookup,
            machines=machines,
            recent_notifications=all_notifications,
        )

    if output_manifest_path is not None:
        frame_h, frame_w = (
            first_frame_bg.shape[:2] if first_frame_bg is not None else (None, None)
        )
        manifest = build_run_manifest(
            run_id=run_id,
            camera_config=camera_config,
            video_path=video_path,
            frames_decoded=None if stopped_early else frame_idx,
            fps=native_fps,
            width=frame_w,
            height=frame_h,
            detector_name=detector.name,
            config_path=config_path,
        )
        manifest_p = Path(output_manifest_path)
        manifest_p.parent.mkdir(parents=True, exist_ok=True)
        manifest_p.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    wall_time = max(1e-6, time.perf_counter() - wall_start)
    stats = PipelineStats(
        run_id=run_id,
        camera_id=camera_config.camera_id,
        clip_id=camera_config.clip_id,
        detector_name=detector.name,
        frames_processed=frames_processed,
        video_duration_ms=last_ts_ms,
        wall_time_s=round(wall_time, 3),
        effective_fps=round(frames_processed / wall_time, 2),
        mean_infer_ms=round(sum(infer_times_ms) / max(1, len(infer_times_ms)), 2),
        event_count=len(all_events),
        unknown_ms_by_table={tid: sm.unknown_total_ms for tid, sm in machines.items()},
        final_state_by_table={tid: sm.state.value for tid, sm in machines.items()},
        output_video_path=out_vid_str,
    )

    analytics_report: ShiftAnalyticsReport | None = None
    if output_analytics_path is not None or output_heatmap_path is not None:
        acfg = analytics_config or AnalyticsConfig()
        if compare_previous_events:
            runs: list[tuple[str, list[TableEvent], int | None]] = []
            for idx, prev_p in enumerate(compare_previous_events, start=1):
                prev_evs = read_events_jsonl(prev_p)
                prev_rid = prev_evs[0].run_id if prev_evs else f"prev_{idx}"
                runs.append((prev_rid, prev_evs, None))
            runs.append((run_id, all_events, last_ts_ms))
            analytics_report = compute_multi_run_analytics(
                camera_config, runs, analytics_config=acfg
            )
        else:
            analytics_report = compute_table_analytics(
                camera_config,
                all_events,
                window_start_ms=0,
                window_end_ms=last_ts_ms,
                analytics_config=acfg,
                run_id=run_id,
            )
        if output_analytics_path is not None:
            write_analytics_report(analytics_report, output_analytics_path)
        if output_heatmap_path is not None:
            render_seating_heatmap_png(
                analytics_report, output_heatmap_path, background_frame=first_frame_bg
            )

    return LiveProcessResult(
        stats=stats,
        events=all_events,
        notifications=all_notifications,
        analytics=analytics_report,
    )
