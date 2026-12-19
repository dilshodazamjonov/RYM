"""Lazy imports of the optional vision libraries.

Each function imports its library only when called and returns it untyped, so
the rest of the package type-checks with or without the `vision` extra
installed and nothing heavy is loaded at import time.
"""

import importlib
import os
from typing import Any

from delever_visitors.core.errors import OptionalDependencyError

_INSTALL_HINT = "Install the vision extra: uv sync --extra backend --extra vision"


def import_cv2() -> Any:
    try:
        import cv2
    except ImportError as exc:
        raise OptionalDependencyError(f"OpenCV (cv2) is not installed. {_INSTALL_HINT}") from exc
    return cv2


def import_numpy() -> Any:
    try:
        import numpy
    except ImportError as exc:
        raise OptionalDependencyError(f"NumPy is not installed. {_INSTALL_HINT}") from exc
    return numpy


def import_torch() -> Any:
    try:
        import torch
    except ImportError as exc:
        raise OptionalDependencyError(f"PyTorch is not installed. {_INSTALL_HINT}") from exc
    return torch


def import_ultralytics() -> Any:
    """Import Ultralytics in offline mode.

    The environment flags are read by Ultralytics at import time. They stop it
    from downloading weights or assets and from auto-installing packages
    (best effort: they rely on Ultralytics honouring them). Existing values set
    by the user are kept.
    """
    os.environ.setdefault("YOLO_OFFLINE", "True")
    os.environ.setdefault("YOLO_AUTOINSTALL", "False")
    os.environ.setdefault("YOLO_VERBOSE", "False")
    try:
        import ultralytics
    except ImportError as exc:
        raise OptionalDependencyError(f"Ultralytics is not installed. {_INSTALL_HINT}") from exc
    return ultralytics


def import_bytetrack() -> Any:
    """Ultralytics' ByteTrack module (`BYTETracker`, `TrackState`), imported offline.

    `lap` (the assignment solver ByteTrack uses) is checked here so a missing
    package is reported clearly instead of Ultralytics trying to install it.
    """
    import_ultralytics()
    try:
        importlib.import_module("lap")
    except ImportError as exc:
        raise OptionalDependencyError(
            f"lap (ByteTrack's assignment solver) is not installed. {_INSTALL_HINT}"
        ) from exc
    try:
        return importlib.import_module("ultralytics.trackers.byte_tracker")
    except ImportError as exc:
        raise OptionalDependencyError(
            f"This Ultralytics version has no ByteTrack module. {_INSTALL_HINT}"
        ) from exc
