"""Tracking configuration (experimental starting values, see docs/tracking.md).

The defaults come from the Stage 3.5 calibration comparison
(docs/stage_3_5_verification.md): detect at confidence 0.10 so that weak boxes
of partly hidden people reach the tracker, but let only boxes of at least
0.30 start or first-match tracks. They are not tuned against ground truth.

Lifecycle timing is configured in milliseconds of video time. The tracker's
own frame-based buffer is not used for expiry, because processed frames are
not evenly spaced in general (sampling, decoder gaps, live drops).
"""

import math
from dataclasses import dataclass
from typing import Final, Literal

# Detection settings used by `track` (the `detect` command keeps its own).
# 960 on every device: on the G421 calibration recording it kept identities
# longer than 640 for about 1.8x the CPU inference time (docs/stage_4a_verification.md);
# `--imgsz 640` remains available when speed matters more.
DEFAULT_TRACKING_DETECTION_CONFIDENCE: Final = 0.10
DEFAULT_TRACKING_IMAGE_SIZE: Final = 960
# How the detection image size of a tracking run was chosen.
ImageSizeSource = Literal["explicit", "default"]

DEFAULT_HIGH_THRESHOLD: Final = 0.30
DEFAULT_LOW_THRESHOLD: Final = 0.10
DEFAULT_NEW_TRACK_THRESHOLD: Final = 0.30
# ByteTrack first-association cost limit (1 - IoU, score-fused); Ultralytics default.
DEFAULT_MATCH_THRESHOLD: Final = 0.80
# 30 processed frames at 10 FPS: the frame count of Ultralytics' default buffer.
DEFAULT_LOST_TRACK_MS: Final = 3_000
MAX_LOST_TRACK_MS: Final = 3_600_000

# Annotated video: how much recent movement each track trail shows.
DEFAULT_TRAIL_MS: Final = 2_000
MAX_TRAIL_MS: Final = 60_000

# Confirmed tracks followed for less than this are reported as short-lived.
SHORT_LIVED_TRACK_MS: Final = 1_000


def _probability(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} must be a number")
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be within [0, 1]")


def _milliseconds(name: str, value: object, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer number of milliseconds")
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be within [{minimum}, {maximum}] ms")
    return value


@dataclass(frozen=True, slots=True)
class TrackingConfig:
    """Validated tracker settings.

    * `high_threshold`: detections at or above it take part in the first
      association and may start tracks.
    * `low_threshold`: detections strictly above it and below
      `high_threshold` may only extend tracks that are currently tracked
      (ByteTrack's second association). They never start a track.
    * `new_track_threshold`: minimum confidence of an unmatched high
      detection to start a tentative track (at least `high_threshold`).
    * `match_threshold`: first-association cost limit (1 - IoU, fused with
      the detection score when `fuse_score`).
    * `lost_track_ms`: a track not observed for longer than this (video
      time) is removed before the next frame is associated. It must exceed
      the interval between processed frames (100 ms at 10 FPS), otherwise
      every track expires between two frames.
    """

    high_threshold: float = DEFAULT_HIGH_THRESHOLD
    low_threshold: float = DEFAULT_LOW_THRESHOLD
    new_track_threshold: float = DEFAULT_NEW_TRACK_THRESHOLD
    match_threshold: float = DEFAULT_MATCH_THRESHOLD
    fuse_score: bool = True
    lost_track_ms: int = DEFAULT_LOST_TRACK_MS

    def __post_init__(self) -> None:
        for name in ("high_threshold", "low_threshold", "new_track_threshold", "match_threshold"):
            _probability(name, getattr(self, name))
        if self.high_threshold <= 0.0:
            raise ValueError("high_threshold must be greater than 0")
        if self.low_threshold > self.high_threshold:
            raise ValueError("low_threshold must not exceed high_threshold")
        if self.new_track_threshold < self.high_threshold:
            raise ValueError(
                "new_track_threshold must be at least high_threshold "
                "(only high-confidence detections can start tracks)"
            )
        if self.match_threshold <= 0.0:
            raise ValueError("match_threshold must be greater than 0")
        _milliseconds("lost_track_ms", self.lost_track_ms, 1, MAX_LOST_TRACK_MS)

    def is_high(self, confidence: float) -> bool:
        """First-association band (may start tracks)."""
        return confidence >= self.high_threshold

    def is_low(self, confidence: float) -> bool:
        """Second-association band: only extends tracks that are being tracked."""
        return self.low_threshold < confidence < self.high_threshold


def validate_trail_ms(value: object) -> int:
    return _milliseconds("trail length", value, 0, MAX_TRAIL_MS)
