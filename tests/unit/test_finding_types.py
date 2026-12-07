from engineering_pulse.finding_types import FindingType, config_finding_type
from engineering_pulse.settings import REPO_ROOT


def test_names_are_uppercase_snake_case() -> None:
    for item in FindingType:
        assert item.value == item.name
        assert item.value.isupper()
        assert " " not in item.value


def test_required_types_exist() -> None:
    assert FindingType.DEPENDENCY_VERSION_INCONSISTENT.value == "DEPENDENCY_VERSION_INCONSISTENT"
    assert FindingType.CONFIG_ENDPOINT_CHANGED.value == "CONFIG_ENDPOINT_CHANGED"
    assert FindingType.SECRET_IN_HISTORY_ROTATE.value == "SECRET_IN_HISTORY_ROTATE"


def test_endpoint_keys_use_their_own_type() -> None:
    assert config_finding_type("spring.endpoint", "added") is FindingType.CONFIG_ENDPOINT_CHANGED
    assert config_finding_type("spring.datasource.password", "value_changed") is FindingType.CONFIG_VALUE_CHANGED


def test_data_model_lists_every_finding_type() -> None:
    document = (REPO_ROOT / "docs" / "data-model.md").read_text(encoding="utf-8")
    for item in FindingType:
        assert f"`{item.value}`" in document
