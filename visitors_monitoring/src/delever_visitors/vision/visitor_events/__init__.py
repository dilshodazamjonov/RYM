"""Visitor events (Stage 4B): counting, sessions, zones, queues and journeys.

```text
tracks/<run>/<cam>.jsonl (TrackedFrameRecord, Stage 4A contract)
  -> config.py      validated camera geometry and thresholds (JSON)
  -> geometry.py    point-in-polygon, signed distance, finite segment crossings
  -> crossings.py   two-line doorway state machine per track and gate
  -> engine.py      sessions, zone visits, queue heuristic, spatial bins, metrics
  -> records.py     versioned analytical records (not backend events)
  -> export.py      input checks, atomic output directory, report
  -> annotate.py    optional verification video (never runs a detector or tracker)
  -> cli.py         validate-config | process | summarize | annotate
```

Runs without PyTorch, YOLO, a GPU, a database or FastAPI. Nothing heavy is
imported at package import time; OpenCV is loaded only by the annotator.
See docs/visitor_events.md.
"""
