"""Dependency isolation of the vision package, checked in fresh interpreters.

A meta-path blocker makes OpenCV, NumPy, PyTorch and Ultralytics unimportable,
simulating an environment without the `vision` extra.
"""

import subprocess
import sys

import pytest

VISION_LIBRARIES = ("cv2", "numpy", "torch", "torchvision", "ultralytics")

_BLOCKER = f"""
import sys

class _Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in {VISION_LIBRARIES!r}:
            raise ImportError("blocked for test: " + name)
        return None

sys.meta_path.insert(0, _Block())
"""


def run_python(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", _BLOCKER + code],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


@pytest.mark.parametrize(
    "module",
    [
        "delever_visitors.api.app",
        "delever_visitors.domain.frame_observations",
        "delever_visitors.vision.worker",
        "delever_visitors.vision.pipeline",
        "delever_visitors.vision.detection.yolo",
        "delever_visitors.vision.sources.live",
        "delever_visitors.vision.export.annotated",
        "delever_visitors.vision.calibration",
        "delever_visitors.domain.tracks",
        "delever_visitors.vision.tracking.bytetrack",
        "delever_visitors.vision.tracking.annotate",
        "delever_visitors.vision.tracking.run",
    ],
)
def test_modules_import_without_vision_libraries(module: str) -> None:
    completed = run_python(f"import {module}\nprint('imported')")

    assert completed.returncode == 0, completed.stderr
    assert "imported" in completed.stdout


def test_missing_library_gives_a_clear_error() -> None:
    code = """
from delever_visitors.core.errors import OptionalDependencyError
from delever_visitors.vision.optional_deps import (
    import_bytetrack, import_cv2, import_torch, import_ultralytics,
)
for loader in (import_cv2, import_torch, import_ultralytics, import_bytetrack):
    try:
        loader()
    except OptionalDependencyError as exc:
        assert "uv sync --extra backend --extra vision" in str(exc)
    else:
        raise SystemExit("expected OptionalDependencyError")
print("clear errors")
"""
    completed = run_python(code)

    assert completed.returncode == 0, completed.stderr
    assert "clear errors" in completed.stdout


def test_backend_never_imports_the_vision_package() -> None:
    completed = run_python(
        "import sys, delever_visitors.api.app\n"
        "print(any(name.startswith('delever_visitors.vision') for name in sys.modules))"
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "False"


def test_importing_the_worker_loads_no_model_or_library() -> None:
    # Without the blocker: even when the libraries are installed, importing the
    # worker must not import them (they load lazily when a command runs).
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, delever_visitors.vision.worker\n"
            f"print(sorted(set(n.split('.')[0] for n in sys.modules) & set({VISION_LIBRARIES!r})))",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "[]"
