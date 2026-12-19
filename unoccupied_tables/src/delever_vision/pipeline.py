"""End-to-end video pipeline: OpenCV video timestamps -> detector -> state machine -> JSONL & annotated MP4."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from delever_vision.config import CameraConfig, TableConfig
from delever_vision.detector import BaseTableDetector
from delever_vision.events import TableEvent, TableState, write_events_jsonl
from delever_vision.geometry import crop_tabletop, denormalize_polygon
from delever_vision.state_machine import TableStateMachine


STATE_COLORS_BGR: dict[TableState, tuple[int, int, int]] = {
    TableState.CLEAR: (70, 200, 70),       # green: clean & available
    TableState.OCCUPIED: (235, 145, 45),   # blue-amber: occupied
    TableState.DIRTY: (45, 45, 235),       # red: needs clearing
    TableState.UNKNOWN: (140, 140, 140),   # gray: occluded / low conf / dropout
}


def _annotate_frame(
    frame: np.ndarray,
    ts_ms: int,
    detector_name: str,
    tables: dict[str, TableConfig],
    machines: dict[str, TableStateMachine],
) -> np.ndarray:
    """Draw live table polygons, states, cleaning alerts, and HUD onto a video frame."""
    canvas = frame.copy()
    overlay = canvas.copy()
    h, w = canvas.shape[:2]

    counts = {s: 0 for s in TableState}
    open_incidents = 0

    for tid, sm in machines.items():
        tcfg = tables[tid]
        counts[sm.state] += 1
        if sm.open_incident is not None:
            open_incidents += 1
        pts = denormalize_polygon(tcfg.table_outline, w, h)
        color = STATE_COLORS_BGR[sm.state]
        cv2.fillPoly(overlay, [pts], color)
        cv2.polylines(canvas, [pts], True, color, 3)

    cv2.addWeighted(overlay, 0.28, canvas, 0.72, 0, canvas)

    for tid, sm in machines.items():
        tcfg = tables[tid]
        pts = denormalize_polygon(tcfg.table_outline, w, h)
        cx = int(np.mean(pts[:, 0]))
        cy = int(np.mean(pts[:, 1]))
        color = STATE_COLORS_BGR[sm.state]

        label = f"{tid} ({tcfg.seat_count}s): {sm.state.value.upper()}"
        sub = ""
        if sm.open_incident is not None:
            wait_s = sm.open_incident.observed_dirty_ms // 1000
            sub = f"NEEDS CLEANING ({wait_s}s)"
        elif sm.state == TableState.DIRTY:
            wait_s = sm.observed_dirty_ms // 1000
            sub = f"DIRTY ({wait_s}s)"
        elif sm.state == TableState.CLEAR:
            sub = "CLEAN / AVAILABLE"

        x0 = max(10, cx - 90)
        y0 = max(56, cy - 8)
        cv2.putText(canvas, label, (x0, y0), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (0, 0, 0), 4)
        cv2.putText(canvas, label, (x0, y0), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 2)
        if sub:
            cv2.putText(canvas, sub, (x0, min(h - 12, y0 + 22)), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (0, 0, 0), 3)
            cv2.putText(canvas, sub, (x0, min(h - 12, y0 + 22)), cv2.FONT_HERSHEY_SIMPLEX, 0.52, color, 2)

    secs = ts_ms / 1000.0
    mm, ss = divmod(int(secs), 60)
    hud = (
        f"Delever Vision | {mm:02d}:{ss:02d}.{int((secs % 1) * 10)} | {detector_name} | "
        f"Occ:{counts[TableState.OCCUPIED]} Clean:{counts[TableState.CLEAR]} "
        f"Dirty:{counts[TableState.DIRTY]} Unk:{counts[TableState.UNKNOWN]} | "
        f"Alerts:{open_incidents}"
    )
    cv2.rectangle(canvas, (0, 0), (w, 40), (18, 18, 18), -1)
    cv2.putText(canvas, hud, (12, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 2)
    return canvas


@dataclass
class PipelineStats:
    run_id: str
    camera_id: str
    clip_id: str
    detector_name: str
    frames_processed: int
    video_duration_ms: int
    wall_time_s: float
    effective_fps: float
    mean_infer_ms: float
    event_count: int
    unknown_ms_by_table: dict[str, int]
    final_state_by_table: dict[str, str]
    output_video_path: str | None = None


def run_video_pipeline(
    video_path: str | Path,
    camera_config: CameraConfig,
    detector: BaseTableDetector,
    *,
    run_id: str,
    output_events_path: str | Path | None = None,
    output_video_path: str | Path | None = None,
    snapshots_dir: str | Path | None = None,
    max_seconds: float | None = None,
) -> tuple[list[TableEvent], PipelineStats]:
    """Replay a recorded clip at `camera_config.sample_fps`, emit JSONL events, and optionally save annotated MP4."""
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
    infer_times_ms: list[float] = []
    frames_processed = 0
    last_ts_ms = 0
    frame_idx = 0

    wall_start = time.perf_counter()
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break

            pos_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
            cur_ts_ms = int(round(pos_ms)) if pos_ms and pos_ms > 0 else int(
                round((frame_idx / native_fps) * 1000.0)
            )
            if max_seconds is not None and cur_ts_ms > int(max_seconds * 1000):
                break

            if frame_idx % step_frames == 0:
                ts_ms = cur_ts_ms
                if frames_processed > 0 and ts_ms <= last_ts_ms:
                    ts_ms = last_ts_ms + sample_interval_ms
                last_ts_ms = ts_ms

                t0 = time.perf_counter()
                observations, _ = detector.detect_frame(frame, ts_ms, camera_config)
                infer_times_ms.append((time.perf_counter() - t0) * 1000.0)

                for table_id, sm in machines.items():
                    obs = observations[table_id]
                    new_events = sm.update(obs)
                    for ev in new_events:
                        if snap_root is not None and ev.type in {
                            "cleaning_opened",
                            "cleaning_resolved",
                            "review_needed",
                        }:
                            crop = crop_tabletop(frame, table_lookup[table_id].table_outline)
                            if crop.size > 0:
                                snap_name = f"{run_id}_{camera_config.camera_id}_{table_id}_{ev.ts_ms}_{ev.type}.jpg"
                                snap_path = snap_root / snap_name
                                cv2.imwrite(str(snap_path), crop)
                                ev.snapshot_path = str(snap_path.as_posix())
                        all_events.append(ev)

                frames_processed += 1

            if output_video_path is not None:
                if writer is None:
                    h, w = frame.shape[:2]
                    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                    writer = cv2.VideoWriter(str(output_video_path), fourcc, native_fps, (w, h))
                annotated = _annotate_frame(
                    frame, cur_ts_ms, detector.name, table_lookup, machines
                )
                writer.write(annotated)

            frame_idx += 1
    finally:
        cap.release()
        if writer is not None:
            writer.release()

    wall_time = max(1e-6, time.perf_counter() - wall_start)
    all_events.sort(key=lambda e: (e.ts_ms, e.table_id, e.event_id))

    if output_events_path is not None:
        write_events_jsonl(all_events, output_events_path)

    stats = PipelineStats(
        run_id=run_id,
        camera_id=camera_config.camera_id,
        clip_id=camera_config.clip_id,
        detector_name=detector.name,
        frames_processed=frames_processed,
        video_duration_ms=last_ts_ms,
        wall_time_s=round(wall_time, 3),
        effective_fps=round(frames_processed / wall_time, 2),
        mean_infer_ms=round(
            sum(infer_times_ms) / max(1, len(infer_times_ms)), 2
        ),
        event_count=len(all_events),
        unknown_ms_by_table={tid: sm.unknown_total_ms for tid, sm in machines.items()},
        final_state_by_table={tid: sm.state.value for tid, sm in machines.items()},
        output_video_path=out_vid_str,
    )
    return all_events, stats
