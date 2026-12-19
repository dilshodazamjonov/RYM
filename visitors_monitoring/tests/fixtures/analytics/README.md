# Analytics test fixtures (Stage 5B.1)

**Synthetic. Not produced by the CV pipeline. Never present these as measured results.**

`syn_visitors_s5b/G900/` mimics a *completed* Stage 4B output directory
(`outputs/visitor_events/<run_id>/<camera_id>/`) so the visitor-event importer and
visitor analytics can be tested without waiting for Stage 4B:

* `events.jsonl`: 10 visitor events of run `syn_visitors_s5b`, fictitious camera
  `G900`, generated with `domain.events` models and `make_visitor_event_id`
  (so IDs follow the real producer rule). It covers two gates (`door_a`,
  `door_b`), a repeated cashier visit by one track, two events at the same
  timestamp (22 000 ms) and a `track_lost` that must not count as an exit.
  Expected totals: 4 entries, 2 exits, 3 cashier-visit events by 2 tracks,
  1 lost track.
* `report.json`: only the fields the importer checks (`status: completed`,
  `run_id`, `camera_id`).

`syn_streams_s5b2/G901/` (Stage 5B.2, regenerate with `make_syn_streams_s5b2.py`) is a
**synthetic** completed Stage 4B directory with all four analytical streams, for the
positive cases the real G421 exports lack:

* two complete journeys (G901-1 with a queue wait and counter interaction, entry 2000,
  exit 40000; G901-2 without a counter interaction, exit 30000) and one lost track;
* a confirmed-waiting queue stay 6000–20000 that observably left (`reached_service`);
* queue samples every 1000 ms over 0–50000 with a gap (26000–34000 missing) and a
  repeated closing sample at 50000;
* spatial bins at the image corners (x = y = 1.0 and 0.0), one with weight 0 after a gap,
  one outside a session. Processed coverage 0–50000; thresholds in `report.json`.
