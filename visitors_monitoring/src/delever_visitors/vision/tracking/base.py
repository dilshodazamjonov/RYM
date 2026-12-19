"""Tracker interface: what any tracking algorithm reports for one processed frame.

A tracker instance belongs to exactly one run and camera. It receives the
detection record of every processed frame in timeline order, including frames
without detections (they advance its clock and let tracks become lost), and
reports the state of every active track plus the tracks that ended.

Track numbers are positive integers assigned by the tracker in creation order
and never reused within the instance. Lifecycle bookkeeping (first/last
observation, counts, summaries) is done once, tracker-independently, by
`lifecycle.TrackBook`.
"""

from dataclasses import dataclass
from typing import Literal, Protocol

from delever_visitors.domain.frame_observations import FrameObservationRecord
from delever_visitors.domain.tracks import TrackEndReason

ActiveTrackState = Literal["tentative", "confirmed", "lost"]
NormalizedBox = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class TrackState:
    """One active track after the frame was associated."""

    number: int
    state: ActiveTrackState
    # Index into the frame record's `detections` when the track was matched in
    # this frame (an observation); None otherwise.
    detection_index: int | None = None
    # Lost tracks: the tracker's normalised xyxy estimate for this frame,
    # clipped to the frame; None when unavailable or outside the frame.
    predicted_box: NormalizedBox | None = None

    @property
    def observed(self) -> bool:
        return self.detection_index is not None


@dataclass(frozen=True, slots=True)
class TrackEnd:
    """A track that stopped being active during this update."""

    number: int
    reason: TrackEndReason


@dataclass(frozen=True, slots=True)
class TrackerStep:
    tracks: tuple[TrackState, ...] = ()
    ended: tuple[TrackEnd, ...] = ()


class Tracker(Protocol):
    @property
    def implementation(self) -> str:
        """Human-readable algorithm and library version, for reports."""
        ...

    def update(self, record: FrameObservationRecord) -> TrackerStep: ...
