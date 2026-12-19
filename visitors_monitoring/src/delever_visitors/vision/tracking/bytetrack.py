"""ByteTrack adapter: Ultralytics' `BYTETracker` behind the `Tracker` interface.

The algorithm is Ultralytics' implementation (Kalman filter, IoU cost, LAP
assignment via `lap`); this module only converts data and maps state. See
docs/tracking.md for the association logic.

What this adapter adds or changes
---------------------------------
* **Input**: one `FrameObservationRecord` per processed frame. Boxes are
  converted to pixel `xywh` of the record's frame size; no image is needed,
  so replayed detections and live detections are handled identically.
* **Expiry in milliseconds**: ByteTrack removes a lost track after a number of
  *updates* (`track_buffer`). Processed frames are not evenly spaced in
  general, so that buffer is disabled and, before each frame is associated,
  every track not observed for more than `lost_track_ms` of video time is
  removed. A long timestamp gap therefore expires tracks even if few frames
  were processed in between.
* **Track numbers**: assigned here in creation order (1, 2, ...) per adapter
  instance. A backend ID that does not increase is reported as an error
  instead of being reused silently.
* **States**: ByteTrack's activated / not-yet-activated tracked tracks map to
  `confirmed` / `tentative`; its lost tracks to `lost` (with the Kalman
  prediction for this frame as `predicted_box`). Removed tracks are reported
  once as `TrackEnd`.

Known ByteTrack behaviour kept as is: tracks started in the very first
processed frame are confirmed immediately; later tracks are confirmed when
they are matched again in the next processed frame; the Kalman motion model
advances one step per processed frame, whatever the time gap.
"""

import math
import sys
from types import SimpleNamespace
from typing import Any, Final, Self

from delever_visitors.core.errors import TrackingError
from delever_visitors.domain.frame_observations import FrameObservationRecord
from delever_visitors.domain.tracks import TrackEndReason
from delever_visitors.vision.optional_deps import import_bytetrack, import_numpy
from delever_visitors.vision.tracking.base import (
    ActiveTrackState,
    NormalizedBox,
    TrackEnd,
    TrackerStep,
    TrackState,
)
from delever_visitors.vision.tracking.config import TrackingConfig

# Out of reach: lost tracks are expired by video time in `_expire` instead.
_FRAME_BUFFER_DISABLED: Final = 2**31 - 1
_MIN_PREDICTED_SIZE: Final = 1e-6


class _Detections:
    """The minimal results-like object `BYTETracker.update` reads.

    Attributes are NumPy arrays: `xywh` (N x 4, pixel centre x, centre y,
    width, height), `conf` (N) and `cls` (N); boolean masks select rows.
    """

    def __init__(self, xywh: Any, conf: Any, cls: Any) -> None:
        self.xywh = xywh
        self.conf = conf
        self.cls = cls

    def __len__(self) -> int:
        return len(self.conf)

    def __getitem__(self, mask: Any) -> Self:
        return type(self)(self.xywh[mask], self.conf[mask], self.cls[mask])


def detections_from_record(record: FrameObservationRecord, numpy: Any) -> _Detections:
    """Pixel `xywh` arrays for every detection of the record, in record order."""
    width, height = record.frame_width, record.frame_height
    rows = [
        (
            (detection.bbox.x_min + detection.bbox.x_max) / 2.0 * width,
            (detection.bbox.y_min + detection.bbox.y_max) / 2.0 * height,
            detection.bbox.width * width,
            detection.bbox.height * height,
        )
        for detection in record.detections
    ]
    xywh = numpy.asarray(rows, dtype=numpy.float32).reshape(-1, 4)
    conf = numpy.asarray(
        [detection.confidence for detection in record.detections], dtype=numpy.float32
    )
    cls = numpy.zeros(len(record.detections), dtype=numpy.float32)
    return _Detections(xywh, conf, cls)


def _check_detection_index(number: int, index: int, track: Any, detections: _Detections) -> None:
    """Refuse a matched detection index that does not point at the matched detection.

    The adapter attaches the detector's box at `track.idx` to the track, so a
    wrong index would silently give a track another person's box. Ultralytics
    8.4.248 reports `idx` in the full detection set; older releases reported it
    within the high- or low-confidence subset. A matched track's `score` is
    its detection's confidence (the same float32 value), which exposes such an
    index instead of trusting it.
    """
    if not 0 <= index < len(detections) or float(track.score) != float(detections.conf[index]):
        raise TrackingError(
            f"Track {number}: ByteTrack matched detection index {index}, which does not hold "
            "the matched detection; this Ultralytics version is not supported (see "
            "docs/tracking.md)"
        )


def _clip(value: float) -> float:
    return min(1.0, max(0.0, value))


def normalized_prediction(xyxy: Any, width: int, height: int) -> NormalizedBox | None:
    """Pixel xyxy estimate -> normalised box clipped to the frame (None if outside)."""
    x1, y1, x2, y2 = (float(value) for value in list(xyxy)[:4])
    if not all(math.isfinite(value) for value in (x1, y1, x2, y2)):
        return None
    box = (_clip(x1 / width), _clip(y1 / height), _clip(x2 / width), _clip(y2 / height))
    if box[2] - box[0] < _MIN_PREDICTED_SIZE or box[3] - box[1] < _MIN_PREDICTED_SIZE:
        return None
    return box


class ByteTrackTracker:
    """One Ultralytics `BYTETracker` for one run and camera."""

    def __init__(self, config: TrackingConfig, *, camera_id: str) -> None:
        bytetrack = import_bytetrack()
        self._np = import_numpy()
        self._tracked = bytetrack.TrackState.Tracked
        self._removed = bytetrack.TrackState.Removed
        self._tracker = bytetrack.BYTETracker(
            SimpleNamespace(
                tracker_type="bytetrack",
                track_high_thresh=config.high_threshold,
                track_low_thresh=config.low_threshold,
                new_track_thresh=config.new_track_threshold,
                track_buffer=_FRAME_BUFFER_DISABLED,
                match_thresh=config.match_threshold,
                fuse_score=config.fuse_score,
            )
        )
        version = getattr(sys.modules.get("ultralytics"), "__version__", "unknown")
        self._implementation = f"ByteTrack (Ultralytics {version})"
        self._config = config
        self._camera_id = camera_id
        self._last_ts_ms: int | None = None
        # Active tracks only, keyed by the backend's track_id.
        self._numbers: dict[int, int] = {}
        self._objects: dict[int, Any] = {}
        self._last_observed_ts_ms: dict[int, int] = {}
        self._next_number = 1
        self._highest_backend_id = 0

    @property
    def implementation(self) -> str:
        return self._implementation

    def update(self, record: FrameObservationRecord) -> TrackerStep:
        if record.camera_id != self._camera_id:
            raise TrackingError(
                f"Tracker for camera {self._camera_id!r} received a frame of camera "
                f"{record.camera_id!r}; every camera needs its own tracker"
            )
        if self._last_ts_ms is not None and record.ts_ms <= self._last_ts_ms:
            raise TrackingError(
                f"Frame timestamps must increase: {record.ts_ms} ms after {self._last_ts_ms} ms"
            )
        self._last_ts_ms = record.ts_ms

        ended = self._expire(record.ts_ms)
        tracker = self._tracker
        detections = detections_from_record(record, self._np)
        tracker.update(detections, None)
        frame_id = tracker.frame_id

        states: list[TrackState] = []
        present: set[int] = set()
        for track in tracker.tracked_stracks:
            backend_id = int(track.track_id)
            present.add(backend_id)
            number = self._number_for(backend_id, track)
            if track.state != self._tracked or track.frame_id != frame_id:
                raise TrackingError(f"Track {number} is tracked but not matched in this frame")
            index = int(track.idx)
            _check_detection_index(number, index, track, detections)
            self._last_observed_ts_ms[backend_id] = record.ts_ms
            state: ActiveTrackState = "confirmed" if track.is_activated else "tentative"
            states.append(TrackState(number=number, state=state, detection_index=index))
        for track in tracker.lost_stracks:
            backend_id = int(track.track_id)
            present.add(backend_id)
            lost_number = self._numbers.get(backend_id)
            if lost_number is None:
                raise TrackingError("A lost track appeared that was never observed")
            states.append(
                TrackState(
                    number=lost_number,
                    state="lost",
                    predicted_box=normalized_prediction(
                        track.xyxy, record.frame_width, record.frame_height
                    ),
                )
            )
        ended.extend(self._collect_ended(present))
        return TrackerStep(tracks=tuple(states), ended=tuple(ended))

    def _number_for(self, backend_id: int, track: Any) -> int:
        number = self._numbers.get(backend_id)
        if number is not None:
            return number
        if backend_id <= self._highest_backend_id:
            raise TrackingError(
                f"ByteTrack reissued track id {backend_id} within one run; refusing to reuse it"
            )
        self._highest_backend_id = backend_id
        number = self._next_number
        self._next_number += 1
        self._numbers[backend_id] = number
        self._objects[backend_id] = track
        return number

    def _expire(self, ts_ms: int) -> list[TrackEnd]:
        """Remove tracks unobserved for more than `lost_track_ms` before associating."""
        tracker = self._tracker
        ended: list[TrackEnd] = []
        tracked = [t for t in tracker.tracked_stracks if self._keep(t, ts_ms, ended)]
        lost = [t for t in tracker.lost_stracks if self._keep(t, ts_ms, ended)]
        tracker.tracked_stracks, tracker.lost_stracks = tracked, lost
        return ended

    def _keep(self, track: Any, ts_ms: int, ended: list[TrackEnd]) -> bool:
        backend_id = int(track.track_id)
        if ts_ms - self._last_observed_ts_ms[backend_id] <= self._config.lost_track_ms:
            return True
        track.mark_removed()
        reason: TrackEndReason = "expired" if track.is_activated else "unconfirmed"
        ended.append(TrackEnd(number=self._numbers[backend_id], reason=reason))
        self._forget(backend_id)
        return False

    def _collect_ended(self, present: set[int]) -> list[TrackEnd]:
        """Tracks the backend dropped during this update (removed or merged)."""
        ended: list[TrackEnd] = []
        for backend_id in [key for key in self._numbers if key not in present]:
            track = self._objects[backend_id]
            reason: TrackEndReason
            if track.state == self._removed:
                reason = "expired" if track.is_activated else "unconfirmed"
            else:
                # remove_duplicate_stracks drops the shorter of two overlapping tracks.
                reason = "merged_duplicate"
            ended.append(TrackEnd(number=self._numbers[backend_id], reason=reason))
            self._forget(backend_id)
        return ended

    def _forget(self, backend_id: int) -> None:
        del self._numbers[backend_id]
        del self._objects[backend_id]
        del self._last_observed_ts_ms[backend_id]
