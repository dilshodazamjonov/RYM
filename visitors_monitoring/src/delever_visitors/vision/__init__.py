"""Video processing and person-detection worker (Stage 3).

Independent of FastAPI and PostgreSQL. Heavy libraries (OpenCV, PyTorch,
Ultralytics) are imported lazily inside the functions that need them, so
importing any `delever_visitors.vision` module loads no model, opens no video
and initialises no GPU. Install them with `uv sync --extra backend --extra vision`.

Run with `python -m delever_visitors.vision {inspect,validate,detect} ...`.
"""
