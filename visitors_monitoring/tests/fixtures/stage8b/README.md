# Stage 8B producer fixtures (synthetic, NOT camera data)

Both files were written by running a version of Otabek's table state machine
(`unoccupied_tables/src/delever_vision/state_machine.py`) on **scripted
observations** (no video, no detector) with the G421 thresholds (12 s enter,
25 s absence grace, 60 s alert delay, 6 s clear confirmation, 20 s reoccupation):

| Table | Script | Expected outcome |
| --- | --- | --- |
| T03 | empty 0-5 s, seated 5-40 s, items left until 150 s, then a clear surface | `cleaning_resolved` (camera-verified clearance) |
| T04 | empty 0-5 s, seated 5-40 s, items left, `disable_dirty_status(130 000)` | dismissal: never a cleaning |
| T05 | empty 0-5 s, seated 5-40 s, items left, guests sit down again at 120 s | `review_needed` (ends the incident) |

* `syn_s8b_producer_v1_1.jsonl`: contract 1.1 producer (Stage 8B). T04 ends with
  `cleaning_dismissed`; events carry `arrival_ms`, `departure_ms`, `dirty_since_ms`, `clear_since_ms`.
* `syn_s8b_producer_e128e89.jsonl`: the producer at commit e128e89 (before 1.1). T04
  ends with `cleaning_resolved` + reason `dirty_disabled_by_system`, the defect found
  in Stage 8A; no timing fields.

Generator: the script below (`OUT_PREFIX RUN_ID`), run with `PYTHONPATH` set to
the producer version's `src/` (it imports Otabek's package, so it is never imported by
this project's code or tests). Regenerating with the same producer version gives
identical files.

## Generator (run with PYTHONPATH=<producer>/src; not part of this project)

```python
"""Generate Stage 8B cross-module fixtures by running a producer version's state machine
on scripted observations (no camera inference). argv: OUT_PREFIX RUN_ID"""

import sys
from delever_vision.config import StateMachineConfig
from delever_vision.events import TableState
from delever_vision.state_machine import TableObservation, TableStateMachine

out_prefix, run_id = sys.argv[1], sys.argv[2]
CFG = StateMachineConfig(
    occupied_enter_ms=12000,
    absence_grace_ms=25000,
    cleaning_alert_delay_ms=60000,
    clear_confirm_ms=6000,
    reoccupy_dirty_confirm_ms=20000,
)


def sm_for(table):
    return TableStateMachine(run_id, "G421", table, config=CFG, initial_state=TableState.UNKNOWN)


def feed(sm, start, end, **flags):
    for t in range(start, end, 500):
        sm.update(TableObservation(ts_ms=t, confidence=0.9, **flags))


S = dict(seated_person_present=True, person_in_table_area=True)
events = []
# T03: empty 0-5 s, seated 5-40 s, items left until 150 s, then a clear surface -> genuine resolution
a = sm_for("T03")
feed(a, 0, 5_000)
feed(a, 5_000, 40_000, **S)
feed(a, 40_000, 150_000, items_present=True)
feed(a, 150_000, 175_000)
# T04: empty 0-5 s, seated 5-40 s, items left, dirty monitoring switched off at 130 s while the alert is open
b = sm_for("T04")
feed(b, 0, 5_000)
feed(b, 5_000, 40_000, **S)
feed(b, 40_000, 130_000, items_present=True)
b.disable_dirty_status(130_000)
feed(b, 130_500, 175_000, items_present=True)
# T05: empty 0-5 s, seated 5-40 s, items left, guests sit down again at 120 s before clearing -> review
c = sm_for("T05")
feed(c, 0, 5_000)
feed(c, 5_000, 40_000, **S)
feed(c, 40_000, 120_000, items_present=True)
feed(c, 120_000, 175_000, **S)
for sm in (a, b, c):
    events.extend(sm.events)
events.sort(key=lambda e: (e.ts_ms, e.event_id))
with open(out_prefix + ".jsonl", "w") as fh:
    for e in events:
        fh.write(e.to_compact_json() + "\n")
print(len(events), sorted({e.type for e in events}))
```
