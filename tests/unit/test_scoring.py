from engineering_pulse.scoring import (
    impact_score,
    risk_score,
    score_change,
    severity_for,
    version_change_class,
)


def test_impact_formula_uses_documented_weights() -> None:
    # Impact = 0.30*B + 0.25*D + 0.20*S + 0.15*R + 0.10*O
    assert impact_score(blast=100, dependency=100, service=100, operational=100, reach=100) == 100
    assert impact_score(blast=0, dependency=0, service=0, operational=0, reach=0) == 0
    assert impact_score(blast=50, dependency=40, service=50, operational=80, reach=20) == round(
        0.30 * 50 + 0.25 * 40 + 0.20 * 50 + 0.15 * 80 + 0.10 * 20, 2
    )


def test_risk_is_impact_scaled_by_confidence() -> None:
    assert risk_score(80, 50) == 40
    assert risk_score(80, 100) == 80


def test_secret_policy_overrides_severity() -> None:
    assert severity_for(10, policy_override="secret_in_history_requires_rotation") == "critical"
    assert severity_for(10) == "low"
    assert severity_for(60) == "high"


def test_version_classes() -> None:
    assert version_change_class("2.4.0", "3.0.0") == "major"
    assert version_change_class("2.4.0", "2.5.0") == "minor"
    assert version_change_class("2.4.0", "2.4.1") == "patch"


def test_score_change_is_bounded() -> None:
    scored = score_change(
        repositories=1,
        services=1,
        dependency_change="major",
        service_tier="standard",
        kinds={"config_runtime"},
        teams=1,
        confidence=100,
    )
    assert 0 <= scored.impact <= 100
    assert scored.risk == scored.impact
