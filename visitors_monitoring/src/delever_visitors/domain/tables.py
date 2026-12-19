"""Normalised table states and the table model's label mapping.

The trained table detector predicts three classes. They map to the
application's normalised states as follows:

    occupied          -> occupied
    unoccupied_clean  -> clear
    unoccupied_dirty  -> dirty

`unknown` is never a model class: it represents unreliable or insufficient
observations (occlusion, low confidence, camera dropout) and is decided by the
table state machine, which Otabek's pipeline owns.

An unrecognised label raises `UnrecognizedModelLabelError`; it is never
silently treated as a clean table. The exact class-index mapping must still be
checked against the delivered `data.yaml` in Stage 8.
"""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from delever_visitors.core.errors import UnrecognizedModelLabelError


class TableState(StrEnum):
    OCCUPIED = "occupied"
    CLEAR = "clear"
    DIRTY = "dirty"
    UNKNOWN = "unknown"


TABLE_MODEL_LABELS: Final[Mapping[str, TableState]] = MappingProxyType(
    {
        "occupied": TableState.OCCUPIED,
        "unoccupied_clean": TableState.CLEAR,
        "unoccupied_dirty": TableState.DIRTY,
    }
)


def normalize_table_label(label: str) -> TableState:
    """Map a raw table-model class name to a normalised `TableState`.

    Matching ignores surrounding whitespace and letter case only; no fuzzy
    aliases are accepted.
    """
    state = TABLE_MODEL_LABELS.get(label.strip().lower())
    if state is None:
        raise UnrecognizedModelLabelError(label, tuple(TABLE_MODEL_LABELS))
    return state
