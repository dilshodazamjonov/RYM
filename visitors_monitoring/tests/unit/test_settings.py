from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from delever_visitors.core.settings import (
    ENV_PREFIX,
    Settings,
    default_project_root,
    load_settings,
)

# tests/unit/test_settings.py -> parents[2] is visitors_monitoring/
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def set_env(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(f"{ENV_PREFIX}{name}", value)


# --- Defaults -------------------------------------------------------------------


def test_defaults() -> None:
    settings = Settings()

    assert settings.app_env == "development"
    assert settings.debug is False
    assert settings.log_level == "INFO"
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8000
    assert settings.database_url is None
    assert settings.cors_allowed_origins == ("http://localhost:5173",)
    assert settings.inference_device == "auto"
    assert settings.person_detection_confidence == pytest.approx(0.30)
    assert settings.table_detection_confidence == pytest.approx(0.25)
    assert settings.cleaning_alert_delay_ms == 30_000
    assert settings.playback_speeds == (1.0, 2.0, 5.0, 10.0)
    assert settings.default_playback_speed == 1.0


def test_settings_construction_creates_no_directories(tmp_path: Path) -> None:
    Settings(project_root=tmp_path)

    assert list(tmp_path.iterdir()) == []


# --- Portable resource paths ----------------------------------------------------


def test_default_project_root_is_this_project() -> None:
    assert default_project_root() == PROJECT_ROOT
    assert (PROJECT_ROOT / "pyproject.toml").is_file()


def test_relative_paths_resolve_against_project_root(tmp_path: Path) -> None:
    settings = Settings(project_root=tmp_path)

    assert settings.camera_config_dir == tmp_path / "config" / "cameras"
    assert settings.data_dir == tmp_path / "data"
    assert settings.model_dir == tmp_path / "models"
    assert settings.output_dir == tmp_path / "outputs"
    assert settings.visitor_models_dir == tmp_path / "models" / "visitors"
    assert settings.table_models_dir == tmp_path / "models" / "tables"
    assert settings.snapshots_output_dir == tmp_path / "outputs" / "snapshots"
    assert settings.logs_output_dir == tmp_path / "outputs" / "logs"


def test_paths_do_not_depend_on_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    settings = Settings()

    assert settings.project_root == PROJECT_ROOT
    assert settings.data_dir == PROJECT_ROOT / "data"


def test_absolute_resource_path_is_kept(tmp_path: Path) -> None:
    shared = tmp_path / "shared-datasets"

    settings = Settings(project_root=tmp_path / "root", data_dir=shared)

    assert settings.data_dir == shared


def test_relative_project_root_is_rejected() -> None:
    with pytest.raises(ValidationError, match="absolute"):
        Settings(project_root=Path("relative/root"))


# --- Environment overrides ------------------------------------------------------


def test_environment_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_env(monkeypatch, "APP_ENV", "production")
    set_env(monkeypatch, "DEBUG", "true")
    set_env(monkeypatch, "LOG_LEVEL", "debug")
    set_env(monkeypatch, "API_PORT", "9001")
    set_env(monkeypatch, "PROJECT_ROOT", str(tmp_path))
    set_env(monkeypatch, "DATA_DIR", "datasets")
    set_env(monkeypatch, "INFERENCE_DEVICE", "CUDA:0")
    origins = '["http://localhost:5173/", "https://demo.test"]'
    set_env(monkeypatch, "CORS_ALLOWED_ORIGINS", origins)
    set_env(monkeypatch, "CLEANING_ALERT_DELAY_MS", "45000")
    set_env(monkeypatch, "PLAYBACK_SPEEDS", "[1, 2, 5, 10]")
    set_env(monkeypatch, "DEFAULT_PLAYBACK_SPEED", "5")

    settings = Settings()

    assert settings.app_env == "production"
    assert settings.debug is True
    assert settings.log_level == "DEBUG"
    assert settings.api_port == 9001
    assert settings.project_root == tmp_path
    assert settings.data_dir == tmp_path / "datasets"
    assert settings.inference_device == "cuda:0"
    assert settings.cors_allowed_origins == ("http://localhost:5173", "https://demo.test")
    assert settings.cleaning_alert_delay_ms == 45_000
    assert settings.default_playback_speed == 5.0


def test_dotenv_file_is_loaded_and_environment_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"{ENV_PREFIX}API_PORT=8100\n{ENV_PREFIX}LOG_LEVEL=WARNING\n", encoding="utf-8"
    )

    assert load_settings(env_file=env_file).api_port == 8100

    set_env(monkeypatch, "API_PORT", "8200")
    settings = load_settings(env_file=env_file)
    assert settings.api_port == 8200
    assert settings.log_level == "WARNING"


def test_missing_dotenv_file_is_ignored(tmp_path: Path) -> None:
    assert load_settings(env_file=tmp_path / "absent.env").api_port == 8000


def test_invalid_log_level_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    set_env(monkeypatch, "LOG_LEVEL", "verbose")

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("device", ["gpu", "cuda:", "cuda:x", "tpu"])
def test_invalid_inference_device(monkeypatch: pytest.MonkeyPatch, device: str) -> None:
    set_env(monkeypatch, "INFERENCE_DEVICE", device)

    with pytest.raises(ValidationError):
        Settings()


# --- Ports ------------------------------------------------------------------------


@pytest.mark.parametrize("port", [0, -1, 65_536])
def test_invalid_ports(port: int) -> None:
    with pytest.raises(ValidationError):
        Settings(api_port=port)


@pytest.mark.parametrize("port", [1, 65_535])
def test_port_boundaries(port: int) -> None:
    assert Settings(api_port=port).api_port == port


# --- Confidence thresholds --------------------------------------------------------


@pytest.mark.parametrize("field", ["PERSON_DETECTION_CONFIDENCE", "TABLE_DETECTION_CONFIDENCE"])
@pytest.mark.parametrize("value", ["-0.01", "1.01", "nan", "inf"])
def test_invalid_confidence_thresholds(
    monkeypatch: pytest.MonkeyPatch, field: str, value: str
) -> None:
    set_env(monkeypatch, field, value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("value", [0.0, 1.0])
def test_confidence_threshold_boundaries(value: float) -> None:
    settings = Settings(person_detection_confidence=value, table_detection_confidence=value)

    assert settings.person_detection_confidence == value
    assert settings.table_detection_confidence == value


# --- Durations ----------------------------------------------------------------------


@pytest.mark.parametrize("delay_ms", [-1, 0, 999, 3_600_001])
def test_invalid_cleaning_alert_delay(delay_ms: int) -> None:
    with pytest.raises(ValidationError):
        Settings(cleaning_alert_delay_ms=delay_ms)


def test_non_integer_cleaning_delay_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    set_env(monkeypatch, "CLEANING_ALERT_DELAY_MS", "30.5")

    with pytest.raises(ValidationError):
        Settings()


# --- Playback -----------------------------------------------------------------------


def test_playback_speeds_are_sorted() -> None:
    settings = Settings(playback_speeds=(10.0, 1.0, 5.0, 2.0), default_playback_speed=2.0)

    assert settings.playback_speeds == (1.0, 2.0, 5.0, 10.0)
    assert settings.default_playback_speed == 2.0


@pytest.mark.parametrize(
    "speeds",
    [(), (1.0, 1.0, 2.0), (0.0, 1.0), (-2.0, 1.0), (1.0, float("inf")), (1.0, float("nan"))],
)
def test_invalid_playback_speeds(speeds: tuple[float, ...]) -> None:
    with pytest.raises(ValidationError):
        Settings(playback_speeds=speeds)


def test_default_playback_speed_must_be_offered() -> None:
    with pytest.raises(ValidationError, match="default_playback_speed"):
        Settings(playback_speeds=(1.0, 2.0), default_playback_speed=5.0)


# --- Secrets ------------------------------------------------------------------------


def test_database_url_is_secret() -> None:
    url = "postgresql+psycopg://delever:top-secret-pw@localhost:5432/delever_visitors"

    settings = Settings(database_url=SecretStr(url))

    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == url
    assert "top-secret-pw" not in repr(settings)
    assert "top-secret-pw" not in settings.model_dump_json()


def test_non_postgres_database_url_is_rejected_without_echoing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_env(monkeypatch, "DATABASE_URL", "mysql://user:top-secret-pw@localhost/db")

    with pytest.raises(ValidationError) as excinfo:
        Settings()

    assert "top-secret-pw" not in str(excinfo.value)
