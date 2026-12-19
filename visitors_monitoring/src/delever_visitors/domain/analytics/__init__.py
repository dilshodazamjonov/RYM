"""Deterministic analytics projections over stored operational events (Stage 5B.1).

Pure Python and Pydantic only: no FastAPI, SQLAlchemy, database, YOLO, ByteTrack,
OpenCV or GPU. The application layer loads the events of one run and hands them to
these functions; the API serialises the returned models unchanged.

* `timeline`    - which recording instant a request is evaluated at (`as_of_ms`).
* `inventory`   - validated table inventory (zone, seats) from run metadata.
* `replay`      - one ordered pass over the events: table states, cleaning
                  incidents and visitor counts as of a recording timestamp.
* `projection`  - turns a finished replay into the response models.
* `timeseries`  - bucketed event counts and state values for charts.
* `models`      - the response models (the frontend contract, docs/analytics.md).

Every function evaluates the run at one recording timestamp `as_of_ms` and only
uses events with `ts_ms <= as_of_ms`, applied in `(ts_ms, event_id)` order.
Ingestion time and the system clock are never read.
"""
