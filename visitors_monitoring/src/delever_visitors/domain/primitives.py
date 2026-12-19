"""Reusable constrained types shared by event and observation contracts.

Identifiers are opaque strings (e.g. "demo1", "hall", "P03", "T04",
"inc_T04_76000_d086020f"); UUIDs are not required. They must be non-empty and
contain no whitespace.

Integer fields are strict: booleans, floats such as 2000.0 and numeric strings
are rejected so timestamps keep exact integer-millisecond semantics.
"""

from typing import Annotated

from pydantic import BeforeValidator, Field, Strict, StringConstraints


def _reject_bool(value: object) -> object:
    # Pydantic's lax float mode would otherwise turn True into 1.0.
    if isinstance(value, bool):
        raise ValueError("boolean is not a valid number")
    return value


Identifier = Annotated[str, StringConstraints(min_length=1, max_length=256, pattern=r"^\S+$")]
"""Opaque, whitespace-free identifier."""

Label = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^\S(.*\S)?$")]
"""Free-form label without leading/trailing whitespace (may contain inner spaces)."""

TimestampMs = Annotated[int, Strict(), Field(ge=0)]
"""Non-negative integer milliseconds on the run timeline (see events module)."""

DurationMs = Annotated[int, Strict(), Field(ge=0)]
"""Non-negative integer duration in milliseconds."""

FrameIndex = Annotated[int, Strict(), Field(ge=0)]
"""Zero-based index of a decoded frame within a run."""

Confidence = Annotated[
    float, BeforeValidator(_reject_bool), Field(ge=0.0, le=1.0, allow_inf_nan=False)
]
"""Probability-like score in [0, 1]."""

NormalizedCoordinate = Annotated[
    float, BeforeValidator(_reject_bool), Field(ge=0.0, le=1.0, allow_inf_nan=False)
]
"""Finite coordinate as a fraction of frame width or height, in [0, 1]."""
