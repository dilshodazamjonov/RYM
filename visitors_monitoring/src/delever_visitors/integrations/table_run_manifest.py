"""Adapter for the table pipeline's run manifest (producer contract 1.1).

The producer writes one manifest per run next to its events JSONL
(`unoccupied_tables/scripts/run_live_process.py --out-manifest`). It states which
recording the events come from and how `ts_ms` was computed, so the importer can
refuse events of a different recording before they meet another producer's events
in the same run. Example:

    {"manifest_version": "1.1", "run_id": "tbl_g421_main", "camera_id": "G421",
     "clip_id": "g421_1720_cafe_lobby",
     "recording": {"media_id": "2018-03-07.17-20-00.17-25-00.school.G421.r13.avi",
                   "sha256": "722ab1b4...", "frame_count": 9001, "fps": 30.0,
                   "width": 1920, "height": 1072, "duration_ms": 300000},
     "timeline": {"ts_convention": "frame_index", "offset_ms": 0, "sample_fps": 2.0},
     "config": {"file": "g421_1720_cafe_lobby.json", "sha256": "..."},
     "producer": {"package": "delever-vision", "contract_version": "1.1",
                  "detector": "coco_yolo11n"}}

`ts_convention: "frame_index"` means `ts_ms = round(frame_index * 1000 / fps)` with
frame 0 at 0 ms, the same timeline as this project's decoder timestamps for a
constant-frame-rate recording. Only `offset_ms: 0` is accepted: a non-zero offset is
never invented. No file named in the manifest is opened here.
"""

import json
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, Strict, ValidationError

from delever_visitors.core.errors import ExternalEventFormatError
from delever_visitors.domain.primitives import DurationMs, Identifier

MANIFEST_VERSION: Final = "1.1"
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
FileName = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[^/\\]+$")]


class _Model(BaseModel):
    # Producers may add provenance; only the fields below are interpreted.
    model_config = ConfigDict(frozen=True, extra="ignore")


class ManifestRecording(_Model):
    media_id: FileName = Field(description="Recording file name, no directory.")
    sha256: Sha256
    frame_count: Annotated[int, Strict(), Field(ge=1)] | None = None
    fps: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None
    width: Annotated[int, Strict(), Field(ge=1)] | None = None
    height: Annotated[int, Strict(), Field(ge=1)] | None = None
    duration_ms: DurationMs | None = None


class ManifestTimeline(_Model):
    ts_convention: Literal["frame_index"]
    offset_ms: Literal[0]
    sample_fps: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None


class TableRunManifest(_Model):
    manifest_version: Literal["1.1"]
    run_id: Identifier
    camera_id: Identifier
    clip_id: Identifier | None = None
    recording: ManifestRecording
    timeline: ManifestTimeline

    def recording_identity(self) -> dict[str, JsonValue]:
        """What run metadata keeps about the recording (no paths)."""
        return {
            "media_id": self.recording.media_id,
            "sha256": self.recording.sha256,
            "frame_count": self.recording.frame_count,
            "fps": self.recording.fps,
            "width": self.recording.width,
            "height": self.recording.height,
            "ts_convention": self.timeline.ts_convention,
            "offset_ms": self.timeline.offset_ms,
            "manifest_version": self.manifest_version,
        }


def parse_table_run_manifest(text: str, *, source_name: str) -> TableRunManifest:
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise ExternalEventFormatError(source_name, 0, f"invalid JSON: {exc}") from exc
    try:
        return TableRunManifest.model_validate(document)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in error['loc']) or '<manifest>'}: {error['msg']}"
            for error in exc.errors(include_url=False, include_input=False)
        )
        raise ExternalEventFormatError(source_name, 0, details) from exc


def read_table_run_manifest(path: Path) -> TableRunManifest:
    return parse_table_run_manifest(path.read_text(encoding="utf-8-sig"), source_name=str(path))
