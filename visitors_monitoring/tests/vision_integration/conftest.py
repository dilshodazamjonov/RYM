"""Optional vision integration tests (marker `vision`).

* Synthetic tests need the `vision` extra (OpenCV + NumPy); they generate a
  tiny video in a temporary directory and are skipped when the libraries are
  missing. No model, GPU or downloaded file is used.
* Real-input tests also need files you provide, passed in the shell (not in
  `.env`, whose unknown keys the settings reject):

      DELEVER_VISITORS_TEST_VIDEO=/abs/path/to/clip.mp4
      DELEVER_VISITORS_TEST_WEIGHTS=/abs/path/to/person_detector.pt
      DELEVER_VISITORS_TEST_DEVICE=cpu        # or cuda:0 on the RTX 4060 machine

Run with `uv run pytest -m vision -v`.
"""

import os
from pathlib import Path
from typing import Any, Final

import pytest

# Read at import time: tests/conftest.py removes DELEVER_VISITORS_* variables
# before every test.
_VIDEO: Final = os.environ.get("DELEVER_VISITORS_TEST_VIDEO")
_WEIGHTS: Final = os.environ.get("DELEVER_VISITORS_TEST_WEIGHTS")
_DEVICE: Final = os.environ.get("DELEVER_VISITORS_TEST_DEVICE", "cpu")


@pytest.fixture
def cv2_module() -> Any:
    return pytest.importorskip("cv2", reason="OpenCV (vision extra) is not installed")


@pytest.fixture
def numpy_module() -> Any:
    return pytest.importorskip("numpy", reason="NumPy (vision extra) is not installed")


@pytest.fixture
def real_video(cv2_module: Any) -> Path:
    if not _VIDEO:
        pytest.skip("DELEVER_VISITORS_TEST_VIDEO is not set")
    path = Path(_VIDEO).expanduser()
    if not path.is_file():
        pytest.fail(f"DELEVER_VISITORS_TEST_VIDEO does not point to a file: {path}")
    return path


@pytest.fixture
def real_weights() -> Path:
    if not _WEIGHTS:
        pytest.skip("DELEVER_VISITORS_TEST_WEIGHTS is not set")
    pytest.importorskip("ultralytics", reason="Ultralytics (vision extra) is not installed")
    return Path(_WEIGHTS).expanduser()


@pytest.fixture
def test_device() -> str:
    return _DEVICE
