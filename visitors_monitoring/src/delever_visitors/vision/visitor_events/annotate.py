"""Optional annotated verification video for visitor events.

The renderer decodes the recording only to draw: it never runs YOLO or
ByteTrack. It replays the same tracking JSONL through a fresh engine (the
engine is deterministic, so the drawn state equals the processed outputs) and
draws each record on its own decoded frame. Every record's frame index,
timestamp and frame size are checked against the decoded frame, so a wrong
recording or timestamp mode is refused instead of drawn misaligned.

Processed frames are placed on the source frame rate with "hold the latest
frame" (`vision.export.annotated.TimelineScheduler`), so the video keeps the
recording's timing even when tracking ran at 5-10 FPS.

MEVA footage is CC BY 4.0 (Kitware Inc. and IARPA); the credit is drawn on
every frame.
"""

import math
import os
from collections.abc import Iterator
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from delever_visitors.core.errors import VideoOpenError
from delever_visitors.domain.tracks import TrackedFrameRecord
from delever_visitors.vision.export.annotated import TimelineScheduler, format_video_time
from delever_visitors.vision.frames import VideoFrame
from delever_visitors.vision.optional_deps import import_cv2
from delever_visitors.vision.sources.recorded import RecordedVideoSource
from delever_visitors.vision.timestamps import TimestampMode
from delever_visitors.vision.visitor_events.config import CameraConfig
from delever_visitors.vision.visitor_events.engine import EngineView, VisitorEventEngine
from delever_visitors.vision.visitor_events.errors import VisitorEventsInputError
from delever_visitors.vision.visitor_events.export import read_tracking_records
from delever_visitors.vision.visitor_events.stitching import stitch

Color = tuple[int, int, int]  # BGR

_ZONE_COLORS: Final[dict[str, Color]] = {
    "counter": (60, 200, 255),
    "queue": (255, 200, 80),
    "coffee": (180, 120, 255),
    "seating": (140, 220, 140),
    "lounge": (120, 200, 200),
    "other": (200, 200, 200),
    "occlusion": (130, 130, 130),
    "exterior": (110, 110, 110),
}
_STATE_COLORS: Final[dict[str, Color]] = {
    "entered": (90, 210, 90),
    "present_at_start": (230, 170, 70),
    "appeared": (200, 200, 200),
    "uncertain_entry": (0, 190, 255),
    "confirmed_entry": (90, 210, 90),
    "outside": (200, 120, 220),
    "no_session": (150, 150, 150),
}
_THRESHOLD: Final = (40, 60, 240)
_INTERIOR: Final = (240, 220, 60)
_WHITE: Final = (255, 255, 255)
_BLACK: Final = (0, 0, 0)
CREDIT: Final = "MEVA (CC BY 4.0, Kitware Inc. & IARPA)"


def _matching_frame(frames: Iterator[VideoFrame], record: TrackedFrameRecord) -> VideoFrame:
    for frame in frames:
        if frame.frame_index < record.frame_index:
            continue
        if (frame.frame_index, frame.ts_ms, frame.width, frame.height) == (
            record.frame_index,
            record.ts_ms,
            record.frame_width,
            record.frame_height,
        ):
            return frame
        raise VisitorEventsInputError(
            f"video frame {frame.frame_index} ({frame.ts_ms} ms, {frame.width}x{frame.height}) "
            f"does not match tracking frame {record.frame_index} ({record.ts_ms} ms, "
            f"{record.frame_width}x{record.frame_height}); wrong recording or --timestamps mode"
        )
    raise VisitorEventsInputError(
        f"the video ended before tracking frame {record.frame_index}; wrong recording"
    )


class _Painter:
    def __init__(self, cv2: Any, config: CameraConfig, width: int, height: int) -> None:
        self.cv2 = cv2
        self.config = config
        self.width = width
        self.height = height
        base = min(width, height)
        self.scale = max(0.42, base / 1700)
        self.thick = max(1, round(base / 900))
        self.font = cv2.FONT_HERSHEY_SIMPLEX
        self.aa = cv2.LINE_AA

    def px(self, x: float, y: float) -> tuple[int, int]:
        return (round(x * (self.width - 1)), round(y * (self.height - 1)))

    def text(
        self,
        image: Any,
        label: str,
        origin: tuple[int, int],
        color: Color,
        scale: float | None = None,
        background: bool = True,
    ) -> None:
        cv2, s = self.cv2, scale or self.scale
        (w, h), base = cv2.getTextSize(label, self.font, s, self.thick)
        x, y = origin
        if background:
            cv2.rectangle(image, (x - 2, y - h - 3), (x + w + 2, y + base), _BLACK, -1)
        cv2.putText(image, label, (x, y), self.font, s, color, self.thick, self.aa)

    def geometry(self, image: Any) -> None:
        cv2 = self.cv2
        for zone in self.config.zones:
            color = _ZONE_COLORS.get(zone.kind, _WHITE)
            points = [self.px(x, y) for x, y in zone.points]
            import_np = _numpy()
            cv2.polylines(
                image, [import_np.array(points, dtype=import_np.int32)], True, color, 1, self.aa
            )
            self.text(image, zone.zone_id, points[0], color, self.scale * 0.8)
        for gate in self.config.active_gates:
            width = 3 if gate.counting else 1
            a, b = (self.px(*p) for p in gate.threshold_segment)
            cv2.line(image, a, b, _THRESHOLD, width, self.aa)
            c, d = (self.px(*p) for p in gate.interior_segment)
            cv2.line(image, c, d, _INTERIOR, max(1, width - 1), self.aa)
            tag = gate.gate_id if gate.counting else f"{gate.gate_id} (not counted)"
            self.text(image, tag, a, _THRESHOLD, self.scale * 0.8)

    def tracks(
        self,
        image: Any,
        record: TrackedFrameRecord,
        view: EngineView,
        originals: dict[str, list[tuple[int, int, str]]] | None = None,
    ) -> None:
        cv2 = self.cv2
        for track in record.observed_tracks:
            if track.status != "confirmed":
                continue
            state = view.tracks.get(track.track_id)
            label_state = state.state if state else "no_session"
            color = _STATE_COLORS.get(label_state, _WHITE)
            box = track.bbox
            cv2.rectangle(
                image,
                self.px(box.x_min, box.y_min),
                self.px(box.x_max, box.y_max),
                color,
                1,
                self.aa,
            )
            anchor = self.px(track.bottom_center.x, track.bottom_center.y)
            radius = max(3, round(min(self.width, self.height) / 220))
            reliable = state is not None and state.reliability == "reliable"
            cv2.circle(image, anchor, radius, color, -1 if reliable else 1, self.aa)
            number = track.track_id.rsplit("-", 1)[-1]
            parts = [f"#{number}", label_state.replace("_", " ")]
            if originals and track.track_id in originals:
                current = next(
                    (m for a, b, m in originals[track.track_id] if a <= record.ts_ms <= b), None
                )
                chain = "+".join(m.rsplit("-", 1)[-1] for _, _, m in originals[track.track_id])
                parts[0] = f"#{(current or '?').rsplit('-', 1)[-1]} (J {chain})"
            if state and state.queue_status:
                parts.append(f"queue:{state.queue_status}")
            if state and state.at_counter:
                parts.append("at counter")
            elif state and state.counter_observed:
                parts.append("counter seen")
            self.text(
                image, " | ".join(parts), self.px(box.x_min, box.y_min), color, self.scale * 0.85
            )

    def events(self, image: Any, view: EngineView) -> None:
        """Door regions (regions mode) and the crossings decided in the last 3 s."""
        cv2, np = self.cv2, _numpy()
        if self.config.thresholds.crossing.mode == "regions":
            for gate in self.config.active_gates:
                (ax, ay), (bx, by) = gate.threshold_segment
                length = math.hypot(bx - ax, by - ay)
                nx, ny = (
                    -(by - ay) / length * gate.inside_sign,
                    (bx - ax) / length * gate.inside_sign,
                )
                depth = 0.08
                outside = [
                    (ax, ay),
                    (bx, by),
                    (bx - nx * depth, by - ny * depth),
                    (ax - nx * depth, ay - ny * depth),
                ]
                pts = np.array([self.px(x, y) for x, y in outside], dtype=np.int32)
                cv2.polylines(image, [pts], True, (0, 140, 255), 1, self.aa)
                hull = np.array([self.px(x, y) for x, y in gate.doorway_polygon], dtype=np.int32)
                cv2.polylines(image, [hull], True, (0, 220, 220), 1, self.aa)
        y = self.height - 12
        for ts, gate_id, direction, status, track_id in reversed(view.recent_crossings):
            color = (80, 230, 80) if status == "confirmed" else (0, 190, 255)
            label = f"{status.upper()} {direction} @ {gate_id}  {track_id}  {format_video_time(ts)}"
            self.text(image, label, (self.width // 2, y), color, self.scale * 0.9)
            y -= round(26 * self.scale / 0.6)

    def header(self, image: Any, record: TrackedFrameRecord, view: EngineView) -> None:
        cv2 = self.cv2
        overlay = image.copy()
        line_h = round(30 * self.scale / 0.6)
        cv2.rectangle(overlay, (0, 0), (self.width, line_h * 2 + 8), _BLACK, -1)
        cv2.addWeighted(overlay, 0.6, image, 0.4, 0, dst=image)
        first = (
            f"{record.camera_id}  {format_video_time(record.ts_ms)}  "
            f"entries {view.entries}  exits {view.exits}  queue (waiting) {view.queue_waiting}"
        )
        self.text(image, first, (10, line_h), _WHITE, background=False)
        second = "uncalibrated draft geometry - verification only - " + CREDIT
        self.text(
            image, second, (10, line_h * 2), (190, 190, 190), self.scale * 0.75, background=False
        )


def _numpy() -> Any:
    from delever_visitors.vision.optional_deps import import_numpy

    return import_numpy()


def render_annotated_video(
    *,
    tracks_path: Path,
    video_path: Path,
    config: CameraConfig,
    run_id: str,
    output_path: Path,
    timestamp_mode: TimestampMode = "auto",
    overwrite: bool = False,
) -> dict[str, object]:
    """Write `output_path` (MP4); returns a small summary for the report."""
    if output_path.exists() and not overwrite:
        raise VisitorEventsInputError(f"{output_path} exists; use --overwrite")
    cv2 = import_cv2()
    partial = output_path.with_name(output_path.stem + ".partial.mp4")
    engine = VisitorEventEngine(config, run_id=run_id)
    stitched_records: list[TrackedFrameRecord] | None = None
    originals: dict[str, list[tuple[int, int, str]]] = {}
    if config.stitching is not None:
        raw = list(read_tracking_records(tracks_path))
        result = stitch(raw, config, config.stitching, run_id=run_id)
        stitched_records = result.records
        spans: dict[str, tuple[int, int]] = {}
        for record in raw:
            for o in record.tracks:
                if o.observed:
                    first = spans.get(o.track_id, (record.ts_ms, record.ts_ms))[0]
                    spans[o.track_id] = (first, record.ts_ms)
        for journey, members in result.journeys.items():
            originals[journey] = [(*spans[m], m) for m in members if m in spans]
    source = RecordedVideoSource(
        video_path, run_id=run_id, camera_id=config.camera_id, timestamp_mode=timestamp_mode
    )
    writer: Any = None
    painter: _Painter | None = None
    pending: Any = None
    frames_written = 0
    records = 0
    last_ts: int | None = None
    try:
        metadata = source.open()
        fps = Fraction(metadata.nominal_fps or 10).limit_denominator(1001)
        scheduler = TimelineScheduler(fps)
        frames = source.frames()
        for record in (
            stitched_records if stitched_records is not None else read_tracking_records(tracks_path)
        ):
            engine.process(record)
            frame = _matching_frame(frames, record)
            if writer is None:
                partial.parent.mkdir(parents=True, exist_ok=True)
                fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                writer = cv2.VideoWriter(
                    str(partial), fourcc, float(fps), (frame.width, frame.height)
                )
                if not writer.isOpened():
                    raise VideoOpenError("Could not open an MP4 (mp4v) video writer")
                painter = _Painter(cv2, config, frame.width, frame.height)
            assert painter is not None
            image = frame.image.copy()
            painter.geometry(image)
            painter.events(image, engine.view())
            painter.tracks(image, record, engine.view(), originals)
            painter.header(image, record, engine.view())
            count = scheduler.advance(frame.ts_ms)
            if pending is not None:
                for _ in range(count):
                    writer.write(pending)
                    frames_written += 1
            pending = image
            records += 1
            last_ts = record.ts_ms
        engine.finish()
        if pending is not None and writer is not None:
            for _ in range(scheduler.finish(last_ts)):
                writer.write(pending)
                frames_written += 1
    finally:
        if writer is not None:
            writer.release()
        source.close()
    if records == 0:
        partial.unlink(missing_ok=True)
        raise VisitorEventsInputError("no tracking records: nothing to annotate")
    os.replace(partial, output_path)
    return {
        "annotated_video": str(output_path),
        "video_source": str(video_path),
        "records_drawn": records,
        "frames_written": frames_written,
        "output_fps": float(fps),
    }
