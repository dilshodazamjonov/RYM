"""Anonymous multi-object person tracking (Stage 4A), see docs/tracking.md.

```text
FrameObservationRecord (detections of one frame: replayed JSONL or live YOLO)
  -> Tracker.update()          ByteTrackTracker (bytetrack.py), one per run and camera
  -> TrackBook.apply()         tracker-independent lifecycle bookkeeping (lifecycle.py)
  -> TrackedFrameRecord        JSONL, one per processed frame (domain.tracks)
  -> TrackSummary              JSONL, one per track when it ends
  -> TrackingReport / video    run summary and optional annotated video
```

Nothing here imports OpenCV, NumPy or Ultralytics at import time; the
ByteTrack adapter loads them when a tracker is created. No business logic
(visitors, entries, queues, zones) lives in this package.
"""
