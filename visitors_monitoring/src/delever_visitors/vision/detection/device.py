"""Inference device selection.

* `auto` uses `cuda:0` when PyTorch sees a CUDA device, otherwise `cpu`.
* `cpu` always works (no GPU query).
* `cuda` means `cuda:0`; `cuda:<n>` must exist. An explicitly requested GPU that
  is unavailable is an error, never a silent CPU fallback.

Half precision (FP16) is only used on CUDA. Requesting it with an explicit CPU
device is an error; with `auto` resolving to CPU it is switched off.

No CUDA-specific PyTorch build is assumed: a CPU-only build simply reports no
CUDA device.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from delever_visitors.core.errors import InferenceDeviceError
from delever_visitors.vision.optional_deps import import_torch

_CUDA_DEVICE: Final = re.compile(r"cuda:(\d+)")


@dataclass(frozen=True, slots=True)
class CudaInfo:
    available: bool
    device_count: int
    names: tuple[str, ...] = ()


def probe_cuda() -> CudaInfo:
    """Ask PyTorch which CUDA devices exist (imports torch)."""
    torch = import_torch()
    if not bool(torch.cuda.is_available()):
        return CudaInfo(available=False, device_count=0)
    count = int(torch.cuda.device_count())
    names = tuple(str(torch.cuda.get_device_name(index)) for index in range(count))
    return CudaInfo(available=count > 0, device_count=count, names=names)


def select_device(requested: str, cuda_probe: Callable[[], CudaInfo] = probe_cuda) -> str:
    """Resolve a device request to `cpu` or `cuda:<n>`; the probe runs only if needed."""
    value = requested.strip().lower()
    if value == "cpu":
        return "cpu"
    if value == "auto":
        info = cuda_probe()
        return "cuda:0" if info.available and info.device_count > 0 else "cpu"
    if value == "cuda":
        value = "cuda:0"
    match = _CUDA_DEVICE.fullmatch(value)
    if match is None:
        raise InferenceDeviceError(
            f"Unsupported device {requested!r}; use auto, cpu, cuda or cuda:<index>"
        )
    index = int(match.group(1))
    info = cuda_probe()
    if not info.available:
        raise InferenceDeviceError(
            f"Device {requested!r} was requested but PyTorch reports no CUDA device "
            "(CPU-only PyTorch build, missing NVIDIA driver or no GPU). "
            "Use --device cpu or install a CUDA-enabled PyTorch build."
        )
    if index >= info.device_count:
        raise InferenceDeviceError(
            f"Device {requested!r} does not exist; PyTorch sees {info.device_count} CUDA device(s)"
        )
    return f"cuda:{index}"


def resolve_half_precision(half: bool, requested: str, device: str) -> bool:
    """Whether FP16 inference is used on the resolved device."""
    if not half:
        return False
    if device.startswith("cuda"):
        return True
    if requested.strip().lower() == "auto":
        return False
    raise InferenceDeviceError(
        "Half precision needs a CUDA device; drop --half or use --device cuda"
    )
