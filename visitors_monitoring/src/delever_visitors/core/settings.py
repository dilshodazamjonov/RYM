"""Centralised, typed application settings.

Settings come from (highest precedence first): explicit keyword arguments,
environment variables with the `DELEVER_VISITORS_` prefix, and an optional
dotenv file passed to `load_settings`. Nothing is read or created at import
time, and no credentials, GPU, footage or model files are required to build a
`Settings` instance.

Path rules
----------
* `project_root` must be absolute. When not configured it is derived from this
  file's location in the source tree (editable install). A non-editable install
  must set `DELEVER_VISITORS_PROJECT_ROOT`.
* Every other directory setting may be relative; relative values are resolved
  against `project_root`, never against the process working directory.
* Directories are not created here. Callers that write output create the
  directories they need explicitly.

Camera calibration (entrance lines, cashier zones, table polygons) is per
camera JSON under `camera_config_dir` and is deliberately not part of these
global settings.
"""

from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import (
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from delever_visitors.core.errors import ProjectRootNotFoundError

ENV_PREFIX: Final = "DELEVER_VISITORS_"

AppEnvironment = Literal["development", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

Probability = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
PlaybackSpeed = Annotated[float, Field(gt=0.0, allow_inf_nan=False)]

_INFERENCE_DEVICE_PATTERN: Final = r"^(auto|cpu|cuda(:\d+)?)$"
_POSTGRES_SCHEMES: Final = ("postgresql://", "postgresql+")


def default_project_root() -> Path:
    """Return visitors_monitoring/ derived from this file's source location.

    Layout: <root>/src/delever_visitors/core/settings.py -> parents[3] is <root>.
    Raises when the derived directory does not look like the project (for
    example after a non-editable install into site-packages).
    """
    candidate = Path(__file__).resolve().parents[3]
    if not (candidate / "pyproject.toml").is_file():
        raise ProjectRootNotFoundError(
            f"Cannot derive the project root from the package location ({candidate}). "
            f"Set {ENV_PREFIX}PROJECT_ROOT to the absolute visitors_monitoring/ path."
        )
    return candidate


def default_env_file() -> Path:
    """Location of the optional local dotenv file: <project_root>/.env."""
    return default_project_root() / ".env"


class Settings(BaseSettings):
    """Global runtime configuration shared by API, worker and analytics."""

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        case_sensitive=False,
        extra="forbid",
        frozen=True,
        validate_default=True,
        # Never echo raw input (e.g. a database URL with a password) in errors.
        hide_input_in_errors=True,
        # `model_dir` is a legitimate name; pydantic<2.10 would warn about "model_".
        protected_namespaces=(),
    )

    # --- Application ---------------------------------------------------------
    app_env: AppEnvironment = "development"
    debug: bool = False
    log_level: LogLevel = "INFO"

    # --- API -----------------------------------------------------------------
    api_host: str = Field(default="127.0.0.1", min_length=1)
    api_port: int = Field(default=8000, ge=1, le=65535)
    cors_allowed_origins: tuple[str, ...] = ("http://localhost:5173",)

    # --- Database (Stage 2) ----------------------------------------------------
    # Optional until the backend needs it; stored as a secret so it is masked in
    # repr() and model dumps. `postgresql://` is upgraded to the psycopg 3
    # driver (`postgresql+psycopg://`) when the engine is created.
    database_url: SecretStr | None = None
    # Connection pool per process (API or worker). Small defaults suit a laptop.
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_max_overflow: int = Field(default=5, ge=0, le=50)
    # libpq connect timeout; also bounds the /ready database probe.
    database_connect_timeout_s: int = Field(default=5, ge=1, le=60)

    # --- Resource locations ----------------------------------------------------
    # project_root must stay the first path field: validators below read it.
    project_root: Path = Field(default_factory=default_project_root)
    camera_config_dir: Path = Path("config/cameras")
    data_dir: Path = Path("data")
    model_dir: Path = Path("models")
    output_dir: Path = Path("outputs")
    # Local person-detector weights (Stage 3), e.g. models/visitors/<file>.pt.
    # Unset by default: no weights file is assumed to exist. Relative paths
    # resolve against project_root; URLs and model names are rejected later.
    person_model_path: Path | None = None

    # --- Inference -----------------------------------------------------------
    inference_device: str = Field(default="auto", pattern=_INFERENCE_DEVICE_PATTERN)
    # Starting points only; not validated against real footage yet.
    person_detection_confidence: Probability = 0.30
    table_detection_confidence: Probability = 0.25
    # Non-maximum-suppression IoU threshold for the person detector.
    person_detection_iou: Probability = 0.45
    # Square inference size in pixels (Ultralytics `imgsz`); multiple of 32.
    inference_image_size: int = Field(default=640, ge=32, le=2048, multiple_of=32)
    # Frames per second of *video time* sent to the detector (not playback speed).
    inference_target_fps: float = Field(default=10.0, gt=0.0, le=240.0, allow_inf_nan=False)
    # FP16 inference; only honoured on CUDA devices.
    inference_half_precision: bool = False

    # --- Incidents -------------------------------------------------------------
    # Delay for cleaning incidents this application derives itself. It is never
    # applied to `cleaning_opened` events already emitted by the table pipeline,
    # which owns its own timer (its sample config uses 60 000 ms).
    cleaning_alert_delay_ms: int = Field(default=30_000, ge=1_000, le=3_600_000)
    # Stage 7: after a staff "Mark as cleaned", how long the camera may keep reporting the
    # table as not clear before a review request appears. Stored with each completion, so a
    # later change never rewrites earlier completions.
    cleaning_verification_grace_ms: int = Field(default=30_000, ge=0, le=3_600_000)
    # Stage 8B.1 (MVP): the employee's "Mark as cleaned" closes the task. Camera verification
    # after a completion (Stage 7/8B: pending, grace period, review when the camera still
    # sees the table uncleared) is kept for future use behind this switch, off by default.
    enable_camera_verification: bool = False

    # --- Recorded playback -------------------------------------------------------
    playback_speeds: tuple[PlaybackSpeed, ...] = (1.0, 2.0, 5.0, 10.0)
    default_playback_speed: PlaybackSpeed = 1.0

    # --- Feature switches ------------------------------------------------------
    # Stage 5B.2 routes (replay sessions, staff incident actions, run media, queue,
    # heatmap and journey analytics). Off by default: they need migration 0002,
    # and the Stage 5B.1 routes behave identically with the switch on or off.
    enable_stage_5b2: bool = False

    # --- Validators ------------------------------------------------------------
    @field_validator("log_level", mode="before")
    @classmethod
    def normalise_log_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("inference_device", mode="before")
    @classmethod
    def normalise_device(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("cors_allowed_origins")
    @classmethod
    def check_origins(cls, origins: tuple[str, ...]) -> tuple[str, ...]:
        normalised: list[str] = []
        for origin in origins:
            cleaned = origin.strip().rstrip("/")
            if cleaned != "*" and not cleaned.startswith(("http://", "https://")):
                raise ValueError("each allowed origin must be '*' or start with http(s)://")
            normalised.append(cleaned)
        return tuple(normalised)

    @field_validator("database_url")
    @classmethod
    def check_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(_POSTGRES_SCHEMES):
            raise ValueError("database_url must use a postgresql:// or postgresql+<driver>:// URL")
        return value

    @field_validator("project_root")
    @classmethod
    def check_project_root(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("project_root must be an absolute path")
        return value

    @field_validator("camera_config_dir", "data_dir", "model_dir", "output_dir")
    @classmethod
    def resolve_against_project_root(cls, value: Path, info: ValidationInfo) -> Path:
        if value.is_absolute():
            return value
        root = info.data.get("project_root")
        # If project_root itself failed validation its error is already reported.
        return root / value if isinstance(root, Path) else value

    @field_validator("person_model_path")
    @classmethod
    def resolve_model_path(cls, value: Path | None, info: ValidationInfo) -> Path | None:
        if value is None or value.is_absolute():
            return value
        root = info.data.get("project_root")
        return root / value if isinstance(root, Path) else value

    @field_validator("playback_speeds")
    @classmethod
    def check_playback_speeds(cls, speeds: tuple[float, ...]) -> tuple[float, ...]:
        if not speeds:
            raise ValueError("playback_speeds must contain at least one speed")
        if len(set(speeds)) != len(speeds):
            raise ValueError("playback_speeds must not contain duplicates")
        return tuple(sorted(speeds))

    @model_validator(mode="after")
    def check_default_speed(self) -> Self:
        if self.default_playback_speed not in self.playback_speeds:
            raise ValueError("default_playback_speed must be one of playback_speeds")
        return self

    # --- Derived locations (no filesystem access) ------------------------------
    @property
    def visitor_models_dir(self) -> Path:
        return self.model_dir / "visitors"

    @property
    def table_models_dir(self) -> Path:
        return self.model_dir / "tables"

    @property
    def videos_output_dir(self) -> Path:
        return self.output_dir / "videos"

    @property
    def observations_output_dir(self) -> Path:
        return self.output_dir / "observations"

    @property
    def snapshots_output_dir(self) -> Path:
        return self.output_dir / "snapshots"

    @property
    def reports_output_dir(self) -> Path:
        return self.output_dir / "reports"

    @property
    def logs_output_dir(self) -> Path:
        return self.output_dir / "logs"


def load_settings(*, env_file: Path | None = None) -> Settings:
    """Build settings from the environment and, optionally, a dotenv file.

    No dotenv file is read unless `env_file` is given; entry points typically
    pass `default_env_file()`. A missing dotenv file is ignored. Environment
    variables override dotenv values.
    """
    return Settings(_env_file=env_file)
