# Stage 7 synthetic regression fixture (NOT camera data)

`syn_s7_workflow_hall.jsonl` is a hand-written table-pipeline timeline in Otabek's JSONL
format, written for Stage 7 checks only. Run id `syn_s7_workflow`, camera `hall`. Nothing
here was produced by a model or observed by a camera.

| Table | Scripted case |
| --- | --- |
| T21 | Alert at 50 s, camera view lost at 70 s and never restored: a staff completion stays unverified ("verification unavailable"); no review is raised. |
| T22 | Alert at 55 s, camera confirms clear at 90 s before anyone marks it cleaned ("camera only"; a later "Mark as cleaned" is refused). |
| T23 | Alert at 60 s, the camera never confirms: after "Mark as cleaned" + grace period a review is required. |
| T24 | Only extends the timeline to 180 s. |
