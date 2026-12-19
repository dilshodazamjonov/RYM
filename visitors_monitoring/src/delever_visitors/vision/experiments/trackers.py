"""BoT-SORT (Ultralytics) behind the Stage 4A tracker adapter, for experiments.

`BotSortTracker` reuses everything of `ByteTrackTracker` (expiry in video
milliseconds, own track numbering, index guard, state mapping) and only swaps
the backend for `ultralytics.trackers.bot_sort.BOTSORT`, a `BYTETracker`
subclass with the same track pools. Differences of the backend:

* Kalman state in xywh (not xyah);
* optional global motion compensation (`gmc_method`; needs the image);
* optional appearance Re-ID (`with_reid`). In the installed version the
  appearance distance only replaces the IoU distance for pairs that already
  overlap with IoU >= `proximity_thresh`; it cannot re-link a person whose new
  box does not overlap the track's prediction.

Re-ID and GMC need the decoded frame. `FrameHolder` carries it: a
`FrameCapturingSource` stores each decoded frame there, and the backend reads it
when `update` is called for the record of that frame (the replay loop matches
records to frames before tracking them). Native detector features
(`model="auto"`) need Ultralytics' own predictor and are refused here: the
replayed detections carry no features. An external `.pt` model is used as the
Re-ID encoder (embedding of each detection crop).
"""

import importlib
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace, TracebackType
from typing import Any, Literal, Self

from delever_visitors.core.errors import TrackingError
from delever_visitors.vision.frames import SourceMetadata, VideoFrame
from delever_visitors.vision.optional_deps import import_bytetrack
from delever_visitors.vision.timestamps import TimingStats
from delever_visitors.vision.tracking.bytetrack import ByteTrackTracker
from delever_visitors.vision.tracking.config import TrackingConfig

GmcMethod = Literal["none", "sparseOptFlow", "orb", "sift", "ecc"]


@dataclass
class FrameHolder:
    """The most recently decoded frame image (BGR array) of a replay."""

    image: Any = None


@dataclass(frozen=True, slots=True)
class BotSortOptions:
    gmc_method: GmcMethod = "none"
    reid_model: Path | None = None
    proximity_threshold: float = 0.5
    appearance_threshold: float = 0.8

    def __post_init__(self) -> None:
        for name in ("proximity_threshold", "appearance_threshold"):
            value = getattr(self, name)
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be within [0, 1]")
        if self.reid_model is not None and (
            self.reid_model.suffix != ".pt" or not self.reid_model.is_file()
        ):
            raise ValueError("reid_model must be an existing local .pt file")

    @property
    def needs_frames(self) -> bool:
        return self.reid_model is not None or self.gmc_method != "none"


@dataclass
class FrameCapturingSource:
    """Wraps a video source and stores every decoded frame's image in a `FrameHolder`."""

    inner: Any
    holder: FrameHolder = field(default_factory=FrameHolder)

    @property
    def warnings(self) -> list[str]:
        warnings: list[str] = self.inner.warnings
        return warnings

    @property
    def end_reason(self) -> str | None:
        reason: str | None = self.inner.end_reason
        return reason

    @property
    def timing_stats(self) -> TimingStats | None:
        stats: TimingStats | None = self.inner.timing_stats
        return stats

    @property
    def is_live(self) -> bool:
        return bool(self.inner.is_live)

    def open(self) -> SourceMetadata:
        metadata: SourceMetadata = self.inner.open()
        return metadata

    def probe(self) -> VideoFrame:
        frame: VideoFrame = self.inner.probe()
        return frame

    def frames(self) -> Iterator[VideoFrame]:
        for frame in self.inner.frames():
            self.holder.image = frame.image
            yield frame

    def close(self) -> None:
        self.inner.close()

    def __enter__(self) -> Self:
        self.inner.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.inner.__exit__(exc_type, exc, traceback)


class BotSortTracker(ByteTrackTracker):
    """One Ultralytics `BOTSORT` for one run and camera (experimental)."""

    def __init__(
        self,
        config: TrackingConfig,
        *,
        camera_id: str,
        options: BotSortOptions,
        frames: FrameHolder | None = None,
    ) -> None:
        super().__init__(config, camera_id=camera_id)
        if options.needs_frames and frames is None:
            raise ValueError("Re-ID and motion compensation need the decoded frames")
        import_bytetrack()  # offline Ultralytics import and the lap check
        bot_sort = importlib.import_module("ultralytics.trackers.bot_sort")
        holder = frames
        base: Any = bot_sort.BOTSORT

        class _Backend(base):  # type: ignore[misc]
            def update(self, results: Any, img: Any = None, feats: Any = None, **kw: Any) -> Any:
                image = holder.image if holder is not None else img
                if options.needs_frames and image is None:
                    raise TrackingError("BoT-SORT needs the frame image for Re-ID or GMC")
                return super().update(results, image, feats)

        self._tracker = _Backend(
            SimpleNamespace(
                tracker_type="botsort",
                track_high_thresh=config.high_threshold,
                track_low_thresh=config.low_threshold,
                new_track_thresh=config.new_track_threshold,
                track_buffer=self._tracker.max_frames_lost,  # disabled, as for ByteTrack
                match_thresh=config.match_threshold,
                fuse_score=config.fuse_score,
                gmc_method=options.gmc_method,
                proximity_thresh=options.proximity_threshold,
                appearance_thresh=options.appearance_threshold,
                with_reid=options.reid_model is not None,
                model=str(options.reid_model) if options.reid_model else "auto",
                device="cpu",
            )
        )
        version = getattr(sys.modules.get("ultralytics"), "__version__", "unknown")
        reid = options.reid_model.name if options.reid_model else "off"
        self._implementation = (
            f"BoT-SORT (Ultralytics {version}; gmc={options.gmc_method}; reid={reid}; "
            f"proximity={options.proximity_threshold}; appearance={options.appearance_threshold})"
        )
