# Stage 8B.1 synthetic fixture

`syn_s8b1_cycles_hall.jsonl` is a **hand-written, synthetic** table-pipeline timeline (run
`syn_s8b1_cycles`, camera `hall`). It is not camera inference and has no footage. It exists
to test the MVP rule that the employee's "Mark as cleaned" closes the task:

| Table | Story | What the MVP must do |
|---|---|---|
| T31 | Alert at 50 s. The camera loses the table at 105 s, sees it dirty again at 110 s and the pipeline re-raises a new alert (`inc_syn_T31_b`) at 140 s. Nobody sat down in between. The camera sees the table clear at 200 s (this last event also sets the run length to 200 s). | Once T31 is marked cleaned before 105 s, the 140 s alert is a repeat of the same visit: not a new task, no actions accepted. |
| T32 | Alert at 51 s, camera clear at 95 s, new guests at 100 s, they leave at 130 s, new alert at 160 s. | The 160 s alert is a genuinely new request after a new occupancy and departure. |
| T33 | Alert at 52 s; the camera loses the table at 60 s and never sees it again or resolves it. | A completion while the camera cannot see the table closes the task; no camera result is needed. |

The verification scenarios in `frontend/tests/live/stage8b1.spec.ts` press the buttons;
the events never change.
