from datetime import UTC, datetime

from engineering_pulse.analyzers.drift_logic import (
    ConfigKeyState,
    DependencyPoint,
    missed_upgrades,
    missing_keys,
    unticketed_drifts,
)
from engineering_pulse.connectors.config_extract import config_profile, is_config_path
from engineering_pulse.connectors.manifests import parse_gradle_dependencies, parse_package_json
from engineering_pulse.finding_types import FindingType


def _point(
    repository: str,
    version: str,
    *,
    previous: str | None,
    when: str,
    revision: str = "abc",
    jira: tuple[str, ...] = (),
) -> DependencyPoint:
    return DependencyPoint(
        repository=repository,
        coordinate="com.acme:shared-lib",
        version=version,
        previous_version=previous,
        revision=revision,
        evidence_id=f"ev-{repository}-{revision}",
        observed_at=datetime.fromisoformat(when),
        jira_keys=jira,
        pull_requests=(),
    )


def test_inconsistent_versions_without_an_upgrade_are_not_missed() -> None:
    points = [
        _point("svc-a", "1.0.0", previous=None, when="2026-11-01T00:00:00+00:00", revision="a"),
        _point("svc-b", "2.0.0", previous=None, when="2026-11-02T00:00:00+00:00", revision="b"),
    ]
    assert missed_upgrades(points) == []


def test_repo_that_stayed_behind_an_upgrade_is_missed() -> None:
    points = [
        _point("svc-orders", "2.4.0", previous=None, when="2026-09-01T00:00:00+00:00", revision="old"),
        _point(
            "svc-orders",
            "3.0.0",
            previous="2.4.0",
            when="2026-11-20T00:00:00+00:00",
            revision="new",
            jira=("ENG-100",),
        ),
        _point("svc-payments", "2.4.0", previous=None, when="2026-09-01T00:00:00+00:00", revision="pay"),
        _point("svc-notify", "3.0.0", previous=None, when="2026-09-01T00:00:00+00:00", revision="note"),
    ]
    missed = missed_upgrades(points)
    assert [item.repository for item in missed] == ["svc-payments"]
    assert missed[0].upgraded_version == "3.0.0"
    assert missed[0].current_version == "2.4.0"
    assert missed[0].jira_keys == ("ENG-100",)
    assert missed[0].upgrade_revisions == ("new",)


def test_missing_profile_key_and_unticketed_endpoint() -> None:
    early = datetime(2026, 9, 1, tzinfo=UTC)
    later = datetime(2026, 11, 26, tzinfo=UTC)
    states = [
        ConfigKeyState("svc-payments", "default", "checkout.timeout", "hash-timeout", "a", "e1", early, ()),
        ConfigKeyState("svc-payments", "default", "checkout.endpoint", "hash-old", "a", "e1", early, ()),
        ConfigKeyState("svc-payments", "prod", "checkout.endpoint", "hash-new", "b", "e2", later, ()),
        ConfigKeyState("svc-payments", "default", "service.id", "hash-service", "a", "e1", early, ()),
        ConfigKeyState("svc-payments", "prod", "service.id", "hash-service", "b", "e2", later, ()),
    ]
    missing = missing_keys(states)
    assert any(item.key_path == "checkout.timeout" and item.profile == "prod" for item in missing)
    drifts = unticketed_drifts(states)
    assert any(item.key_path == "checkout.endpoint" and item.endpoint_or_host for item in drifts)


def test_ticketed_hash_change_is_not_unticketed_drift() -> None:
    early = datetime(2026, 9, 1, tzinfo=UTC)
    later = datetime(2026, 11, 20, tzinfo=UTC)
    states = [
        ConfigKeyState("svc", "default", "checkout.endpoint", "one", "a", "e1", early, ()),
        ConfigKeyState("svc", "prod", "checkout.endpoint", "two", "b", "e2", later, ("ENG-100",)),
    ]
    assert unticketed_drifts(states) == []


def test_gradle_and_package_json_coordinates() -> None:
    gradle = parse_gradle_dependencies("dependencies { implementation 'com.acme:gradle-lib:1.0.0' }\n")
    assert gradle["com.acme:gradle-lib"].version == "1.0.0"
    npm = parse_package_json('{"dependencies": {"lodash": "^4.17.21"}}')
    assert npm["npm:lodash"].version == "4.17.21"
    assert is_config_path("src/main/resources/application-prod.yml")
    assert config_profile("src/main/resources/application-prod.yml") == "prod"
    assert config_profile("src/main/resources/application.yml") == "default"


def test_milestone_2_types_and_no_doc_staleness() -> None:
    assert FindingType.DEPENDENCY_UPGRADE_MISSED.value == "DEPENDENCY_UPGRADE_MISSED"
    assert FindingType.CONFIG_KEY_MISSING_IN_ENV.value == "CONFIG_KEY_MISSING_IN_ENV"
    assert FindingType.CONFIG_DRIFT_UNTICKETED.value == "CONFIG_DRIFT_UNTICKETED"
    names = {item.value for item in FindingType}
    assert "DOC_STALE_VS_CODE" not in names
    assert "DOCUMENTATION_STALE" not in names
