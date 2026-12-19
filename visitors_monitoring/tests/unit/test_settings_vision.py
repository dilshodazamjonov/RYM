"""Stage 3 inference settings."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from delever_visitors.core.settings import ENV_PREFIX, Settings


def test_inference_defaults(tmp_path: Path) -> None:
    settings = Settings(project_root=tmp_path)

    assert settings.person_model_path is None  # no weights are assumed to exist
    assert settings.person_detection_iou == pytest.approx(0.45)
    assert settings.inference_image_size == 640
    assert settings.inference_target_fps == 10.0
    assert settings.inference_half_precision is False
    assert settings.observations_output_dir == tmp_path / "outputs" / "observations"


def test_relative_model_path_resolves_against_project_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(f"{ENV_PREFIX}PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv(f"{ENV_PREFIX}PERSON_MODEL_PATH", "models/visitors/person.pt")

    settings = Settings()

    assert settings.person_model_path == tmp_path / "models" / "visitors" / "person.pt"
    assert not tmp_path.joinpath("models").exists()  # settings never create anything


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("inference_image_size", 100),
        ("inference_image_size", 0),
        ("inference_image_size", 4096),
        ("inference_target_fps", 0.0),
        ("inference_target_fps", 500.0),
        ("inference_target_fps", float("nan")),
        ("person_detection_iou", 1.5),
    ],
)
def test_invalid_inference_settings(field: str, value: float) -> None:
    with pytest.raises(ValidationError, match=field):
        Settings.model_validate({field: value})
