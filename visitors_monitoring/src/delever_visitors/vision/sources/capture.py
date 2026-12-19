"""Minimal decoder interface and its OpenCV implementation.

The `Capture` protocol isolates OpenCV: sources depend on it, tests replace it
with fakes, and `cv2` is imported only when `OpenCVCapture` is constructed.
"""

import math
from collections.abc import Callable
from enum import Enum
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

from delever_visitors.vision.optional_deps import import_cv2


class CaptureProperty(Enum):
    POS_MSEC = "CAP_PROP_POS_MSEC"
    POS_FRAMES = "CAP_PROP_POS_FRAMES"
    FRAME_WIDTH = "CAP_PROP_FRAME_WIDTH"
    FRAME_HEIGHT = "CAP_PROP_FRAME_HEIGHT"
    FPS = "CAP_PROP_FPS"
    FRAME_COUNT = "CAP_PROP_FRAME_COUNT"


class Capture(Protocol):
    def is_opened(self) -> bool: ...

    def read(self) -> tuple[bool, Any]:
        """(True, image) for a decoded frame; (False, None) at end or on failure."""
        ...

    def get(self, prop: CaptureProperty) -> float | None:
        """Property value, or None when the backend does not provide it."""
        ...

    def backend_name(self) -> str | None: ...

    def release(self) -> None: ...


CaptureFactory = Callable[[str | int], Capture]


class OpenCVCapture:
    """`cv2.VideoCapture` behind the `Capture` protocol."""

    def __init__(self, target: str | int) -> None:
        self._cv2 = import_cv2()
        self._capture: Any = self._cv2.VideoCapture(target)

    def is_opened(self) -> bool:
        return bool(self._capture.isOpened())

    def read(self) -> tuple[bool, Any]:
        ok, image = self._capture.read()
        return bool(ok), (image if ok else None)

    def get(self, prop: CaptureProperty) -> float | None:
        value = float(self._capture.get(getattr(self._cv2, prop.value)))
        return value if math.isfinite(value) else None

    def backend_name(self) -> str | None:
        try:
            return str(self._capture.getBackendName())
        except Exception:  # noqa: BLE001 - older OpenCV builds lack the call
            return None

    def release(self) -> None:
        self._capture.release()


def open_opencv_capture(target: str | int) -> Capture:
    """Default `CaptureFactory`."""
    return OpenCVCapture(target)


def redact_source(target: str | int) -> str:
    """Printable source label without credentials or query tokens."""
    if isinstance(target, int):
        return f"webcam:{target}"
    if "://" not in target:
        return target
    try:
        parts = urlsplit(target)
        port = parts.port
    except ValueError:
        return "<unparseable stream URL>"
    host = parts.hostname or ""
    if port is not None:
        host = f"{host}:{port}"
    netloc = f"***@{host}" if parts.username or parts.password else host
    query = "***" if parts.query else ""
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))
