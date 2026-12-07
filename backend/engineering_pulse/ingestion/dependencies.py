"""Cross-repository dependency version comparison."""

from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from engineering_pulse.finding_types import FindingType
from engineering_pulse.ingestion.store import upsert_finding
from engineering_pulse.scoring import CONFIDENCE_PARSED_DEPENDENCY, score_change
from engineering_pulse.util import finding_fingerprint


def record_dependency_inconsistencies(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
) -> int:
    """Emit DEPENDENCY_VERSION_INCONSISTENT when repositories disagree on a version.

    The latest declaration in each repository is the one that counts. A single
    repository changing version over time is DEPENDENCY_VERSION_CHANGED, not this.
    """
    rows = session.execute(
        text(
            """
            SELECT DISTINCT ON (e.acl_resource_id, e.attributes->>'coordinate')
                e.acl_resource_id AS repository,
                e.attributes->>'coordinate' AS coordinate,
                e.attributes->>'new_version' AS version,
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
    written = 0
    for coordinate, declarations in grouped.items():
        versions = {str(item["version"]) for item in declarations}
        if len(versions) < 2 or len(declarations) < 2:
            continue
        ordered = sorted(declarations, key=lambda item: str(item["repository"]))
        version_list = ", ".join(
            f"{item['repository']}={item['version']}" for item in ordered
        )
        scored = score_change(
            repositories=len(ordered),
            services=len(ordered),
            dependency_change="major",
            service_tier="standard",
            kinds={"code"},
            teams=1,
            confidence=CONFIDENCE_PARSED_DEPENDENCY,
        )
        natural = "|".join(f"{item['repository']}:{item['version']}" for item in ordered)
        for item in ordered:
            raw_evidence = item["evidence_id"]
            evidence_id = raw_evidence if isinstance(raw_evidence, UUID) else UUID(str(raw_evidence))
            upsert_finding(
                session,
                organization_id=organization_id,
                project_id=project_id,
                fingerprint=finding_fingerprint(
                    FindingType.DEPENDENCY_VERSION_INCONSISTENT.value,
                    f"{coordinate}|{natural}",
                ),
                finding_type=FindingType.DEPENDENCY_VERSION_INCONSISTENT.value,
                title=f"{coordinate} versions disagree across repositories",
                description=(
                    f"{coordinate} is not on one version. Observed declarations: {version_list}. "
                    "This is a verified comparison of parsed build files."
                ),
                severity=scored.severity,
                confidence=scored.confidence,
                impact_score=scored.impact,
                risk_score=scored.risk,
                evidence_class="verified",
                policy_rationale=None,
                acl_resource_type="repository",
                acl_resource_id=str(item["repository"]),
                metadata={"coordinate": coordinate, "declarations": version_list},
                evidence_id=evidence_id,
            )
        written += 1
    return written
