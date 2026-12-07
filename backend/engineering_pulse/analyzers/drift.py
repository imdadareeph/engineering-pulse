"""Cross-source drift on the existing event and finding model.

The report links each finding to the Jira issues, Confluence pages, and commits
that mention the same library or config key. It does not decide that a page is
stale. That stays with the Knowledge milestone.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from engineering_pulse.finding_types import FindingType
from engineering_pulse.ingestion.dependencies import record_dependency_inconsistencies
from engineering_pulse.ingestion.store import add_observation
from engineering_pulse.models import AnalysisRun, Report, ReportFinding
from engineering_pulse.security.acl import acl_exists_sql
from engineering_pulse.security.audit import write_audit
from engineering_pulse.security.projection import load_caller_scope, project_finding_view, project_report_content
from engineering_pulse.security.redactor import assert_no_secrets
from engineering_pulse.util import canonical_json, new_id, utcnow

DRIFT_TYPES = (
    FindingType.DEPENDENCY_VERSION_INCONSISTENT.value,
    FindingType.DEPENDENCY_UPGRADE_MISSED.value,
    FindingType.CONFIG_KEY_MISSING_IN_ENV.value,
    FindingType.CONFIG_DRIFT_UNTICKETED.value,
)


def _rows(session: Session, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(sql), params).mappings()]


def generate_drift(
    session: Session,
    *,
    principal_id: UUID,
    principal_external_id: str,
    organization_id: UUID,
    project_id: UUID,
    start: datetime,
    end: datetime,
    label: str,
    repository: str | None = None,
    finding_type: str | None = None,
) -> dict[str, Any]:
    record_dependency_inconsistencies(session, organization_id=organization_id, project_id=project_id)
    written = 0
    scope = load_caller_scope(session, principal_id)
    visible = scope["visible"]
    findings = _visible_drift_findings(
        session,
        principal_id=principal_id,
        project_id=project_id,
        start=start,
        end=end,
        repository=repository,
        finding_type=finding_type,
    )
    evidence = _evidence_for_findings(session, [row["id"] for row in findings])
    run = AnalysisRun(
        id=new_id(),
        project_id=project_id,
        module="drift",
        started_at=utcnow(),
        finished_at=utcnow(),
        status="succeeded",
        model_provider="deterministic",
        model_name="drift-rules",
    )
    session.add(run)
    session.flush()
    for finding in findings:
        add_observation(
            session,
            finding_id=finding["id"],
            analysis_run_id=run.id,
            confidence=float(finding["confidence"]),
            impact_score=float(finding["impact_score"]) if finding["impact_score"] is not None else None,
            risk_score=float(finding["risk_score"]) if finding["risk_score"] is not None else None,
            severity=str(finding["severity"]),
            description=str(finding["description"]),
            evidence_class=str(finding["evidence_class"]),
        )

    payload_findings = []
    for finding in findings:
        view = project_finding_view(
            {
                "id": str(finding["id"]),
                "finding_type": finding["finding_type"],
                "title": finding["title"],
                "description": finding["description"],
                "severity": finding["severity"],
                "confidence": float(finding["confidence"]),
                "evidence_class": finding["evidence_class"],
                "repository": finding["repository"],
                "metadata": finding["metadata"] or {},
                "evidence": evidence.get(finding["id"], []),
            },
            visible,
            visible_jira=scope["jira"],
            visible_pages=scope["pages"],
        )
        if view is not None:
            payload_findings.append(view)
    counts: dict[str, int] = {}
    for finding in payload_findings:
        kind = str(finding["finding_type"])
        counts[kind] = counts.get(kind, 0) + 1
    summary = _summary(counts, label)
    content: dict[str, Any] = {
        "report_type": "drift",
        "window": {"start": start.isoformat(), "end": end.isoformat(), "label": label},
        "principal": principal_external_id,
        "filters": {"repository": repository, "finding_type": finding_type},
        "summary": summary,
        "finding_counts": counts,
        "findings": payload_findings,
        "evidence_references": sorted({item["uri"] for finding in payload_findings for item in finding["evidence"]}),
        "model": {"provider": "deterministic", "model": "drift-rules"},
        "findings_written": written,
    }
    content = project_report_content(
        content,
        visible,
        visible_jira=scope["jira"],
        visible_pages=scope["pages"],
    )
    assert_no_secrets(canonical_json(content), context="drift-report")
    report = Report(
        id=new_id(),
        project_id=project_id,
        analysis_run_id=run.id,
        report_type="drift",
        requested_by=principal_id,
        access_scope=sorted(visible),
        window_start=start,
        window_end=end,
        content=content,
    )
    session.add(report)
    session.flush()
    for finding in findings:
        session.add(ReportFinding(report_id=report.id, finding_id=finding["id"]))
    session.flush()
    content["report_id"] = str(report.id)
    report.content = content
    write_audit(
        principal_id=principal_id,
        action="report_generate",
        resource_type="report",
        resource_id=str(report.id),
        detail={"report_type": "drift", "window": label, "finding_count": len(payload_findings)},
        session=session,
    )
    return content


def _summary(counts: dict[str, int], label: str) -> str:
    if not counts:
        return f"No drift findings are visible in {label}."
    parts = [f"{counts[kind]} {kind}" for kind in sorted(counts)]
    return f"Drift in {label}: " + ", ".join(parts) + "."


def _visible_drift_findings(
    session: Session,
    *,
    principal_id: UUID,
    project_id: UUID,
    start: datetime,
    end: datetime,
    repository: str | None,
    finding_type: str | None,
) -> list[dict[str, Any]]:
    finding_acl = acl_exists_sql("f.acl_resource_type", "f.acl_resource_id")
    evidence_acl = acl_exists_sql("ev.acl_resource_type", "ev.acl_resource_id")
    rows = _rows(
        session,
        f"""
        SELECT f.id, f.finding_type, f.title, f.description, f.severity, f.confidence,
               f.impact_score, f.risk_score, f.evidence_class, f.metadata AS metadata,
               f.acl_resource_id AS repository
        FROM findings f
        WHERE f.project_id = :project_id
          AND f.status = 'open'
          AND f.finding_type = ANY(:finding_types)
          AND (CAST(:repository AS text) IS NULL OR f.acl_resource_id = :repository)
          AND (CAST(:finding_type AS text) IS NULL OR f.finding_type = :finding_type)
          AND {finding_acl}
          AND NOT EXISTS (
              SELECT 1
              FROM finding_evidence fe
              JOIN evidence ev ON ev.id = fe.evidence_id
              WHERE fe.finding_id = f.id
                AND NOT ({evidence_acl})
          )
          AND EXISTS (
              SELECT 1
              FROM finding_evidence fe
              JOIN evidence ev ON ev.id = fe.evidence_id
              WHERE fe.finding_id = f.id
                AND ev.captured_at >= :start
                AND ev.captured_at < :end
          )
        ORDER BY f.finding_type, f.title
        """,
        {
            "principal_id": principal_id,
            "project_id": project_id,
            "start": start,
            "end": end,
            "finding_types": list(DRIFT_TYPES),
            "repository": repository,
            "finding_type": finding_type,
        },
    )
    return rows


def _evidence_for_findings(session: Session, finding_ids: list[Any]) -> dict[Any, list[dict[str, str]]]:
    if not finding_ids:
        return {}
    linked = _rows(
        session,
        """
        SELECT fe.finding_id, e.uri, e.source_type, e.resource_id, e.revision,
               e.acl_resource_type, e.acl_resource_id
        FROM finding_evidence fe
        JOIN evidence e ON e.id = fe.evidence_id
        WHERE fe.finding_id = ANY(:finding_ids)
        ORDER BY e.source_type, e.uri
        """,
        {"finding_ids": finding_ids},
    )
    grouped: dict[Any, list[dict[str, str]]] = {}
    for row in linked:
        grouped.setdefault(row["finding_id"], []).append(
            {
                "uri": str(row["uri"]),
                "source_type": str(row["source_type"]),
                "resource_id": str(row["resource_id"]),
                "revision": str(row["revision"] or ""),
                "acl_resource_type": str(row["acl_resource_type"] or ""),
                "acl_resource_id": str(row["acl_resource_id"] or ""),
            }
        )
    return grouped
