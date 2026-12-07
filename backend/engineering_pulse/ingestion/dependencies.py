"""Cross-repository dependency version comparison.

A finding lists only repositories the finding's readers can all see. A caller who
cannot see svc-vault therefore gets the other repositories, not the restricted
version. A difference that exists only because of a restricted repository is not
stored on a finding that caller can open.
"""

from __future__ import annotations

import re
from collections import defaultdict
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from engineering_pulse.finding_types import FindingType
from engineering_pulse.ingestion.store import upsert_finding
from engineering_pulse.models import Finding, FindingEvidence, FindingObservation, ReportFinding
from engineering_pulse.scoring import CONFIDENCE_PARSED_DEPENDENCY, score_change
from engineering_pulse.util import finding_fingerprint

_PAIR = re.compile(r"([A-Za-z][\w.-]*)=([0-9][\w+-]*(?:\.[\w+-]+)*)")
_INCONSISTENT = FindingType.DEPENDENCY_VERSION_INCONSISTENT.value


def project_inconsistency(description: str, visible_repos: set[str]) -> str | None:
    """Drop declarations for repositories the caller cannot see.

    Returns None when fewer than two visible versions remain, so a finding whose
    only disagreement is restricted is omitted entirely.
    """
    pairs = _PAIR.findall(description)
    if not pairs:
        return description
    kept: list[tuple[str, str]] = []
    seen: set[str] = set()
    for repo, version in pairs:
        if repo not in visible_repos or repo in seen:
            continue
        seen.add(repo)
        kept.append((repo, version))
    if len(kept) < 2 or len({version for _, version in kept}) < 2:
        return None
    joined = ", ".join(f"{repo}={version}" for repo, version in kept)
    coordinate = description.split(" is not on one version", 1)[0].strip()
    if not coordinate or any(char.isspace() for char in coordinate):
        coordinate = "This library"
    return (
        f"{coordinate} is not on one version. Observed declarations: {joined}. "
        "This is a verified comparison of parsed build files."
    )


def record_dependency_inconsistencies(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
) -> int:
    """Emit one finding per repository, covering only repos its readers can see."""
    rows = session.execute(
        text(
            """
            SELECT DISTINCT ON (e.acl_resource_id, e.attributes->>'coordinate')
                e.acl_resource_id AS repository,
                e.attributes->>'coordinate' AS coordinate,
                e.attributes->>'new_version' AS version,
                e.attributes->>'path' AS path,
                e.evidence_id AS evidence_id
            FROM engineering_events e
            WHERE e.project_id = :project_id
              AND e.event_type = 'DEPENDENCY_CHANGED'
              AND e.attributes->>'coordinate' IS NOT NULL
              AND e.attributes->>'new_version' IS NOT NULL
            ORDER BY e.acl_resource_id, e.attributes->>'coordinate', e.event_timestamp DESC
            """
        ),
        {"project_id": project_id},
    ).mappings()
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in rows:
        grouped[str(row["coordinate"])].append(dict(row))
    readers = _repository_readers(session)
    keep: set[str] = set()
    written = 0
    for coordinate, declarations in grouped.items():
        by_repo = {str(item["repository"]): item for item in declarations}
        for repository in sorted(by_repo):
            cohort = _cohort(repository, by_repo, readers)
            versions = {str(item["version"]) for item in cohort}
            if len(cohort) < 2 or len(versions) < 2:
                continue
            ordered = sorted(cohort, key=lambda item: str(item["repository"]))
            version_list = ", ".join(f"{item['repository']}={item['version']}" for item in ordered)
            paths = ", ".join(
                f"{item['repository']} {item['path']}"
                for item in ordered
                if item.get("path")
            )
            description = (
                f"{coordinate} is not on one version. Observed declarations: {version_list}. "
                "This is a verified comparison of parsed build files."
            )
            if paths:
                description = f"{description} Build files: {paths}."
            scored = score_change(
                repositories=len(ordered),
                services=len(ordered),
                dependency_change="major",
                service_tier="standard",
                kinds={"code"},
                teams=1,
                confidence=CONFIDENCE_PARSED_DEPENDENCY,
            )
            fingerprint = finding_fingerprint(_INCONSISTENT, f"{coordinate}|{repository}")
            keep.add(fingerprint)
            evidence_ids = [_as_uuid(item["evidence_id"]) for item in ordered]
            finding_id = upsert_finding(
                session,
                organization_id=organization_id,
                project_id=project_id,
                fingerprint=fingerprint,
                finding_type=_INCONSISTENT,
                title=f"{coordinate} versions disagree across repositories",
                description=description,
                severity=scored.severity,
                confidence=scored.confidence,
                impact_score=scored.impact,
                risk_score=scored.risk,
                evidence_class="verified",
                policy_rationale=None,
                acl_resource_type="repository",
                acl_resource_id=repository,
                metadata={
                    "coordinate": coordinate,
                    "declarations": version_list,
                    "repositories": [str(item["repository"]) for item in ordered],
                },
                evidence_id=None,
            )
            _replace_evidence(session, finding_id, evidence_ids)
            written += 1
    _drop_stale(session, project_id, keep)
    from engineering_pulse.ingestion.milestone2 import record_milestone2_findings

    record_milestone2_findings(session, organization_id=organization_id, project_id=project_id)
    return written


def _cohort(
    repository: str,
    by_repo: dict[str, dict[str, object]],
    readers: dict[str, frozenset[str]],
) -> list[dict[str, object]]:
    """Declarations whose readers include everyone who can read ``repository``."""
    audience = readers.get(repository, frozenset())
    visible: list[dict[str, object]] = []
    for name, item in by_repo.items():
        if audience <= readers.get(name, frozenset()):
            visible.append(item)
    return visible


def resource_readers(session: Session, resource_type: str) -> dict[str, frozenset[str]]:
    """Principals who can read each resource of one type, keyed by resource id."""
    rows = session.execute(
        text(
            """
            SELECT a.resource_id AS resource_id, pr.external_id AS external_id
            FROM access_entries a
            LEFT JOIN principal_groups g
              ON a.principal_id IS NULL AND g.group_name = a.group_name
            JOIN principals pr ON pr.id = COALESCE(a.principal_id, g.principal_id)
            WHERE a.permission = 'read'
              AND a.resource_type = :resource_type
            """
        ),
        {"resource_type": resource_type},
    ).all()
    grouped: dict[str, set[str]] = defaultdict(set)
    for resource_id, external_id in rows:
        grouped[str(resource_id)].add(str(external_id))
    return {name: frozenset(members) for name, members in grouped.items()}


def _repository_readers(session: Session) -> dict[str, frozenset[str]]:
    return resource_readers(session, "repository")


def _as_uuid(value: object) -> UUID:
    if isinstance(value, UUID):
        return value
    return UUID(str(value))


def _replace_evidence(session: Session, finding_id: UUID, evidence_ids: list[UUID]) -> None:
    session.execute(delete(FindingEvidence).where(FindingEvidence.finding_id == finding_id))
    for evidence_id in dict.fromkeys(evidence_ids):
        session.add(
            FindingEvidence(
                finding_id=finding_id,
                evidence_id=evidence_id,
                contribution=1,
                citation_status="verified",
            )
        )
    session.flush()


def _drop_stale(session: Session, project_id: UUID, keep: set[str]) -> None:
    stale = session.scalars(
        select(Finding).where(Finding.project_id == project_id, Finding.finding_type == _INCONSISTENT)
    ).all()
    for finding in stale:
        if finding.fingerprint in keep:
            continue
        session.execute(delete(ReportFinding).where(ReportFinding.finding_id == finding.id))
        session.execute(delete(FindingObservation).where(FindingObservation.finding_id == finding.id))
        session.execute(delete(FindingEvidence).where(FindingEvidence.finding_id == finding.id))
        session.delete(finding)
    session.flush()
