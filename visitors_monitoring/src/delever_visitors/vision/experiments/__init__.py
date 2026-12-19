"""Stage 4A.1 experiments (isolated; not used by production commands).

* `doorway`: crop a door region from the original-resolution frame, detect people
  in the crop and map the boxes back to full-frame normalised coordinates, so the
  results are ordinary observation records that the existing tracking replay,
  reports and Stage 4B tooling read unchanged.
* `trackers`: Ultralytics BoT-SORT (optionally with appearance Re-ID) behind the
  Stage 4A adapter, for replaying existing detections.

Nothing here changes production defaults, shared contracts or the camera
configuration; see docs/stage_4a_1_verification.md.
"""
