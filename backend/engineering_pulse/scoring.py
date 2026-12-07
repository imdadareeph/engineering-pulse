"""Impact, risk, and severity.

The pasted spec lost the variable names on the impact formula. They are:

    Impact = 0.30*B + 0.25*D + 0.20*S + 0.15*R + 0.10*O

    B  blast radius
    D  dependency criticality
    S  service criticality
    R  operational relevance
    O  organizational reach

Each input is normalized to 0–100 before weighting.

    Risk = Impact * (Confidence / 100)

A secret found in git history forces severity to critical. The numeric risk is
still stored, with policy rationale `secret_in_history_requires_rotation`.
"""

from __future__ import annotations

from dataclasses import dataclass

WEIGHT_BLAST = 0.30
WEIGHT_DEPENDENCY = 0.25
WEIGHT_SERVICE = 0.20
WEIGHT_OPERATIONAL = 0.15
WEIGHT_REACH = 0.10

CONFIDENCE_DIRECT = 100.0
CONFIDENCE_EXPLICIT_LINK = 100.0
CONFIDENCE_PARSED_DEPENDENCY = 100.0
CONFIDENCE_DOCUMENTED = 95.0
CONFIDENCE_LLM_MIN = 30.0
CONFIDENCE_LLM_MAX = 50.0


@dataclass(frozen=True)
class Score:
    blast_radius: float
    dependency_criticality: float
    service_criticality: float
    operational_relevance: float
    organizational_reach: float
    impact: float
    confidence: float
    risk: float
    severity: str
    policy_rationale: str | None


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def blast_radius(*, repositories: int, services: int) -> float:
    """10 points per repository and 15 per affected service, capped at 100."""
    return _clamp(10.0 * repositories + 15.0 * services)


def dependency_criticality(change: str | None) -> float:
    """change is one of patch, minor, major, added, removed, or None."""
    return {
        "patch": 40.0,
        "minor": 70.0,
        "major": 100.0,
        "removed": 100.0,
        "added": 50.0,
    }.get(change or "", 0.0)


def service_criticality(tier: str | None) -> float:
    return {"critical": 90.0, "standard": 50.0, "library": 30.0}.get(tier or "standard", 50.0)


def operational_relevance(kinds: set[str]) -> float:
    if "config_runtime" in kinds:
        return 80.0
    if "api_contract" in kinds:
        return 60.0
    if "code" in kinds:
        return 40.0
    if "docs" in kinds:
        return 20.0
    return 30.0


def organizational_reach(*, teams: int) -> float:
    return _clamp(20.0 * teams)


def version_key(value: str) -> tuple[int, ...]:
    """Comparable numeric prefix of a Maven, Gradle, or npm version."""
    numbers: list[int] = []
    for piece in value.replace("-", ".").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        if digits == "":
            break
        numbers.append(int(digits))
    parts = numbers or [0]
    width = max(len(parts), 3)
    return tuple(parts + [0] * (width - len(parts)))


def version_is_newer(previous: str, current: str) -> bool:
    """True when ``current`` is a strictly newer version than ``previous``."""
    return version_key(current) > version_key(previous)


def version_change_class(previous: str, current: str) -> str:
    old = version_key(previous)
    new = version_key(current)
    width = max(len(old), len(new))
    old = old + (0,) * (width - len(old))
    new = new + (0,) * (width - len(new))
    if new[0] != old[0]:
        return "major"
    if new[1] != old[1]:
        return "minor"
    return "patch"


def impact_score(
    *,
    blast: float,
    dependency: float,
    service: float,
    operational: float,
    reach: float,
) -> float:
    raw = (
        WEIGHT_BLAST * _clamp(blast)
        + WEIGHT_DEPENDENCY * _clamp(dependency)
        + WEIGHT_SERVICE * _clamp(service)
        + WEIGHT_OPERATIONAL * _clamp(operational)
        + WEIGHT_REACH * _clamp(reach)
    )
    return round(raw, 2)


def risk_score(impact: float, confidence: float) -> float:
    return round(impact * (_clamp(confidence) / 100.0), 2)


_SECRET_POLICIES = frozenset(
    {
        "secret_in_history_requires_rotation",
        "secret_in_source_requires_rotation",
    }
)


def severity_for(risk: float, *, policy_override: str | None = None) -> str:
    if policy_override in _SECRET_POLICIES:
        return "critical"
    if risk >= 80:
        return "critical"
    if risk >= 60:
        return "high"
    if risk >= 35:
        return "medium"
    return "low"


def score_change(
    *,
    repositories: int,
    services: int,
    dependency_change: str | None,
    service_tier: str | None,
    kinds: set[str],
    teams: int,
    confidence: float,
    policy_override: str | None = None,
) -> Score:
    blast = blast_radius(repositories=repositories, services=services)
    dependency = dependency_criticality(dependency_change)
    service = service_criticality(service_tier)
    operational = operational_relevance(kinds)
    reach = organizational_reach(teams=teams)
    impact = impact_score(
        blast=blast,
        dependency=dependency,
        service=service,
        operational=operational,
        reach=reach,
    )
    risk = risk_score(impact, confidence)
    return Score(
        blast_radius=blast,
        dependency_criticality=dependency,
        service_criticality=service,
        operational_relevance=operational,
        organizational_reach=reach,
        impact=impact,
        confidence=confidence,
        risk=risk,
        severity=severity_for(risk, policy_override=policy_override),
        policy_rationale=policy_override,
    )
