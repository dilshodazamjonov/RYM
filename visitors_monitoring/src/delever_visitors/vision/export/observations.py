"""Output locations and the streaming observation JSONL writer.

Layout (relative to the output directory, default `outputs/`):

    observations/<run_id>/<camera_id>.jsonl           completed observations
    observations/<run_id>/<camera_id>.jsonl.partial   being written / interrupted
    reports/<run_id>/<camera_id>.json                 run summary (any status)
    videos/<run_id>/<camera_id>.annotated.mp4         optional debug video

Completion rule: observations are written to `.partial` and atomically renamed
to `.jsonl` only after the run finished successfully. A `.jsonl` file is
therefore always complete; an interrupted run leaves only `.partial` and a
report whose `status` is not `completed`.

Existing outputs are never replaced unless `overwrite=True`; a leftover
`.partial` (crash or concurrent worker) also blocks a new run until then.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import IO, Final, Self

from delever_visitors.core.errors import OutputExistsError
from delever_visitors.domain.frame_observations import FrameObservationRecord, dump_frame_record

# Identifiers become file and directory names: keep them portable on Windows.
_SAFE_PATH_COMPONENT: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_WINDOWS_RESERVED: Final = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def safe_path_component(name: str, value: str) -> str:
    """Validate an identifier used as a file or directory name."""
    if (
        not _SAFE_PATH_COMPONENT.fullmatch(value)
        or value.endswith(".")
        or value.split(".")[0].upper() in _WINDOWS_RESERVED
    ):
        raise ValueError(
            f"{name} {value!r} cannot be used in output paths: use 1-128 letters, digits, "
            "'.', '_' or '-', starting with a letter or digit"
        )
    return value


@dataclass(frozen=True, slots=True)
class OutputPaths:
    observations: Path
    observations_partial: Path
    report: Path
    annotated_video: Path

    @property
    def annotated_video_partial(self) -> Path:
        return self.annotated_video.with_name(
            self.annotated_video.name.replace(".annotated.mp4", ".annotated.partial.mp4")
        )

    @classmethod
    def for_run(cls, output_dir: Path, run_id: str, camera_id: str) -> Self:
        run = safe_path_component("run_id", run_id)
        camera = safe_path_component("camera_id", camera_id)
        observations = output_dir / "observations" / run / f"{camera}.jsonl"
        return cls(
            observations=observations,
            observations_partial=observations.with_name(f"{camera}.jsonl.partial"),
            report=output_dir / "reports" / run / f"{camera}.json",
            annotated_video=output_dir / "videos" / run / f"{camera}.annotated.mp4",
        )

    def existing(self) -> list[Path]:
        candidates = (
            self.observations,
            self.observations_partial,
            self.report,
            self.annotated_video,
            self.annotated_video_partial,
        )
        return [path for path in candidates if path.exists()]

    def prepare(self, *, overwrite: bool) -> None:
        """Refuse to touch existing outputs unless `overwrite`; create directories."""
        existing = self.existing()
        if existing and not overwrite:
            names = ", ".join(str(path) for path in existing)
            raise OutputExistsError(
                f"Output already exists ({names}). A '.partial' file means an earlier run was "
                "interrupted or is still running. Use --overwrite to replace it."
            )
        for path in existing:
            path.unlink()
        for directory in {self.observations.parent, self.report.parent}:
            directory.mkdir(parents=True, exist_ok=True)


class ObservationJsonlWriter:
    """Appends one JSON line per processed frame; finalised by atomic rename."""

    def __init__(self, paths: OutputPaths) -> None:
        self._paths = paths
        self._handle: IO[str] | None = None
        self.records = 0
        self.detections = 0
        self.finalized = False

    def open(self) -> None:
        # "x" fails if the partial file exists: two writers never share a file.
        self._handle = self._paths.observations_partial.open("x", encoding="utf-8", newline="\n")

    def write(self, record: FrameObservationRecord) -> None:
        if self._handle is None:
            raise RuntimeError("ObservationJsonlWriter is not open")
        self._handle.write(dump_frame_record(record))
        self._handle.write("\n")
        self.records += 1
        self.detections += len(record.detections)

    def finalize(self) -> Path:
        """Flush to disk and publish the complete file."""
        handle = self._require_handle()
        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        self._handle = None
        os.replace(self._paths.observations_partial, self._paths.observations)
        self.finalized = True
        return self._paths.observations

    def abort(self) -> None:
        """Close without publishing; the `.partial` file stays for inspection."""
        if self._handle is not None:
            handle, self._handle = self._handle, None
            handle.close()

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if not self.finalized:
            self.abort()

    def _require_handle(self) -> IO[str]:
        if self._handle is None:
            raise RuntimeError("ObservationJsonlWriter is not open")
        return self._handle
