"""Cross-source drift on the existing event and finding model.

The report links each finding to the Jira issues, Confluence pages, and commits
that mention the same library or config key. It does not decide that a page is
stale. That stays with the Knowledge milestone.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from engineering_pulse.analyzers.drift_logic import (
    ConfigKeyState,
    DependencyPoint,
    MissedUpgrade,
    MissingKey,
    UnticketedDrift,
    missed_upgrades,
    missing_keys,
    unticketed_drifts,
)
from engineering_pulse.finding_types import FindingType
from engineering_pulse.ingestion.dependencies import record_dependency_inconsistencies
from engineering_pulse.ingestion.store import add_observation, upsert_finding
from engineering_pulse.models import AnalysisRun, Finding, JiraIssue, Report, ReportFinding
from engineering_pulse.scoring import CONFIDENCE_DIRECT, CONFIDENCE_PARSED_DEPENDENCY, score_change
from engineering_pulse.security.acl import acl_exists_sql, visible_resource_keys
from engineering_pulse.security.audit import write_audit
from engineering_pulse.security.redactor import assert_no_secrets
from engineering_pulse.util import canonical_json, finding_fingerprint, new_id, utcnow

DRIFT_TYPES = (
    FindingType.DEPENDENCY_VERSION_INCONSISTENT.value,
    FindingType.DEPENDENCY_UPGRADE_MISSED.value,
    FindingType.CONFIG_KEY_MISSING_IN_ENV.value,
    FindingType.CONFIG_DRIFT_UNTICKETED.value,
)


def _rows(session: Session, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(sql), params).mappings()]


def _as_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value if item)


def _uuid(value: object) -> UUID:
    if isinstance(value, UUID):
        return value
    return UUID(str(value))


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
    written = _write_drift_findings(
        session,
        organization_id=organization_id,
        project_id=project_id,
    )
    visible = visible_resource_keys(session, principal_id)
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
        links = evidence.get(finding["id"], [])
        metadata = dict(finding["metadata"] or {})
        payload_findings.append(
            {
                "id": str(finding["id"]),
                "finding_type": finding["finding_type"],
                "title": finding["title"],
                "description": finding["description"],
                "severity": finding["severity"],
                "confidence": float(finding["confidence"]),
                "evidence_class": finding["evidence_class"],
                "repository": finding["repository"],
                "metadata": metadata,
                "evidence": links,
                "correlation": {
                    "jira_keys": list(metadata.get("jira_keys") or []),
                    "confluence_pages": list(metadata.get("confluence_pages") or []),
                    "commits": list(metadata.get("commits") or []),
                    "pull_requests": list(metadata.get("pull_requests") or []),
                },
            }
        )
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


def _write_drift_findings(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
) -> int:
    commits = _commit_index(session, project_id)
    points = _dependency_points(session, project_id, commits)
    states = _config_states(session, project_id, commits)
    pages = _pages(session, project_id)
    issue_rows = session.scalars(select(JiraIssue).where(JiraIssue.project_id == project_id))
    issues = {row.issue_key: row for row in issue_rows}
    written = 0
    for missed in missed_upgrades(points):
        _write_missed(session, organization_id, project_id, missed, issues, pages)
        written += 1
    for missing in missing_keys(states):
        _write_missing(session, organization_id, project_id, missing, pages)
        written += 1
    for drifted in unticketed_drifts(states):
        _write_unticketed(session, organization_id, project_id, drifted, pages)
        written += 1
    return written


def _commit_index(session: Session, project_id: UUID) -> dict[str, dict[str, Any]]:
    rows = _rows(
        session,
        """
        SELECT resource_id, attributes, evidence_id
        FROM engineering_events
        WHERE project_id = :project_id AND event_type = 'COMMIT'
        """,
        {"project_id": project_id},
    )
    index: dict[str, dict[str, Any]] = {}
    for row in rows:
        index[str(row["resource_id"])] = row
    return index


def _dependency_points(
    session: Session,
    project_id: UUID,
    commits: dict[str, dict[str, Any]],
) -> list[DependencyPoint]:
    rows = _rows(
        session,
        """
        SELECT acl_resource_id, attributes, source_revision, evidence_id, event_timestamp
        FROM engineering_events
        WHERE project_id = :project_id
          AND event_type = 'DEPENDENCY_CHANGED'
          AND attributes->>'coordinate' IS NOT NULL
          AND attributes->>'new_version' IS NOT NULL
        """,
        {"project_id": project_id},
    )
    points: list[DependencyPoint] = []
    for row in rows:
        attributes = row["attributes"] or {}
        revision = str(row["source_revision"] or "")
        commit = commits.get(revision, {})
        commit_attributes = commit.get("attributes") or {}
        previous = attributes.get("previous_version")
        points.append(
            DependencyPoint(
                repository=str(row["acl_resource_id"]),
                coordinate=str(attributes["coordinate"]),
                version=str(attributes["new_version"]),
                previous_version=str(previous) if previous else None,
                revision=revision,
                evidence_id=str(row["evidence_id"]),
                observed_at=row["event_timestamp"],
                jira_keys=_as_tuple(commit_attributes.get("jira_keys")),
                pull_requests=_as_tuple(commit_attributes.get("pull_requests")),
            )
        )
    return points


def _config_states(
    session: Session,
    project_id: UUID,
    commits: dict[str, dict[str, Any]],
) -> list[ConfigKeyState]:
    from engineering_pulse.connectors.config_extract import config_profile

    rows = _rows(
        session,
        """
        SELECT r.name AS repository,
               c.file_path,
               c.key_path,
               c.value_hash,
               c.change_type,
               c.source_revision,
               c.observed_at,
               e.evidence_id
        FROM configurations c
        JOIN repositories r ON r.id = c.repository_id
        LEFT JOIN engineering_events e
          ON e.project_id = r.project_id
         AND e.source_revision = c.source_revision
         AND e.resource_id = r.name || ':' || c.file_path || ':' || c.key_path
         AND e.event_type IN ('CONFIG_KEY_ADDED', 'CONFIG_KEY_REMOVED', 'CONFIG_VALUE_CHANGED')
        WHERE r.project_id = :project_id
          AND c.change_type <> 'removed'
          AND c.value_hash IS NOT NULL
        """,
        {"project_id": project_id},
    )
    states: list[ConfigKeyState] = []
    for row in rows:
        if row["evidence_id"] is None:
            continue
        revision = str(row["source_revision"])
        commit = commits.get(revision, {})
        commit_attributes = commit.get("attributes") or {}
        states.append(
            ConfigKeyState(
                repository=str(row["repository"]),
                profile=config_profile(str(row["file_path"])),
                key_path=str(row["key_path"]),
                value_hash=str(row["value_hash"]),
                revision=revision,
                evidence_id=str(row["evidence_id"]),
                observed_at=row["observed_at"],
                jira_keys=_as_tuple(commit_attributes.get("jira_keys")),
            )
        )
    return states


def _pages(session: Session, project_id: UUID) -> list[dict[str, Any]]:
    return _rows(
        session,
        """
        SELECT p.page_id, e.id AS evidence_id, e.redacted_excerpt
        FROM confluence_pages p
        JOIN document_revisions d ON d.page_id = p.id
        JOIN evidence e ON e.id = d.evidence_id
        WHERE p.project_id = :project_id
        """,
        {"project_id": project_id},
    )


def _matching_pages(pages: list[dict[str, Any]], needles: list[str]) -> list[dict[str, Any]]:
    needed = [needle.lower() for needle in needles if len(needle) >= 4]
    if not needed:
        return []
    matched: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in pages:
        excerpt = str(page.get("redacted_excerpt") or "").lower()
        if not any(needle in excerpt for needle in needed):
            continue
        page_id = str(page["page_id"])
        if page_id in seen:
            continue
        seen.add(page_id)
        matched.append(page)
    return sorted(matched, key=lambda page: str(page["page_id"]))


def _link_pages(pages: list[dict[str, Any]]) -> tuple[list[str], list[UUID]]:
    return [str(page["page_id"]) for page in pages], [_uuid(page["evidence_id"]) for page in pages]


def _issue_evidence(issues: dict[str, JiraIssue], keys: tuple[str, ...]) -> list[UUID]:
    linked: list[UUID] = []
    for key in keys:
        issue = issues.get(key)
        if issue is not None and issue.evidence_id is not None:
            linked.append(issue.evidence_id)
    return linked


def _write_scored(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    fingerprint: str,
    finding_type: str,
    title: str,
    description: str,
    repository: str,
    metadata: dict[str, Any],
    evidence_ids: list[UUID],
    kinds: set[str],
    dependency_change: str | None,
) -> None:
    scored = score_change(
        repositories=1,
        services=1,
        dependency_change=dependency_change,
        service_tier="standard",
        kinds=kinds,
        teams=1,
        confidence=CONFIDENCE_PARSED_DEPENDENCY if dependency_change else CONFIDENCE_DIRECT,
    )
    primary = evidence_ids[0] if evidence_ids else None
    upsert_finding(
        session,
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=fingerprint,
        finding_type=finding_type,
        title=title,
        description=description,
        severity=scored.severity,
        confidence=scored.confidence,
        impact_score=scored.impact,
        risk_score=scored.risk,
        evidence_class="verified",
        policy_rationale=None,
        acl_resource_type="repository",
        acl_resource_id=repository,
        metadata=metadata,
        evidence_id=primary,
    )
    if len(evidence_ids) > 1:
        row = session.scalar(select(Finding).where(Finding.fingerprint == fingerprint))
        if row is not None:
            for evidence_id in evidence_ids[1:]:
                upsert_finding(
                    session,
                    organization_id=organization_id,
                    project_id=project_id,
                    fingerprint=fingerprint,
                    finding_type=finding_type,
                    title=title,
                    description=description,
                    severity=scored.severity,
                    confidence=scored.confidence,
                    impact_score=scored.impact,
                    risk_score=scored.risk,
                    evidence_class="verified",
                    policy_rationale=None,
                    acl_resource_type="repository",
                    acl_resource_id=repository,
                    metadata=metadata,
                    evidence_id=evidence_id,
                )


def _write_missed(
    session: Session,
    organization_id: UUID,
    project_id: UUID,
    item: MissedUpgrade,
    issues: dict[str, JiraIssue],
    pages: list[dict[str, Any]],
) -> None:
    artifact = item.coordinate.split(":")[-1]
    matched = _matching_pages(pages, [item.coordinate, artifact])
    page_ids, page_evidence = _link_pages(matched)
    tickets = ", ".join(item.jira_keys) if item.jira_keys else "none"
    pulls = ", ".join(item.pull_requests) if item.pull_requests else "none"
    confluence = ", ".join(page_ids) if page_ids else "none"
    description = (
        f"{item.coordinate} is {item.current_version} in {item.repository}. "
        f"{', '.join(item.upgrade_repositories)} upgraded it to {item.upgraded_version}. "
        f"Commits: {', '.join(item.upgrade_revisions)}. Jira: {tickets}. "
        f"Pull requests: {pulls}. Confluence: {confluence}."
    )
    metadata = {
        "coordinate": item.coordinate,
        "repository": item.repository,
        "current_version": item.current_version,
        "upgraded_version": item.upgraded_version,
        "upgrade_repositories": list(item.upgrade_repositories),
        "jira_keys": list(item.jira_keys),
        "commits": list(item.upgrade_revisions),
        "pull_requests": list(item.pull_requests),
        "confluence_pages": page_ids,
    }
    evidence = [_uuid(item.current_evidence_id), *[_uuid(item_id) for item_id in item.upgrade_evidence_ids]]
    evidence.extend(_issue_evidence(issues, item.jira_keys))
    evidence.extend(page_evidence)
    _write_scored(
        session,
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=finding_fingerprint(
            FindingType.DEPENDENCY_UPGRADE_MISSED.value,
            f"{item.coordinate}|{item.repository}",
        ),
        finding_type=FindingType.DEPENDENCY_UPGRADE_MISSED.value,
        title=f"{item.coordinate} upgrade to {item.upgraded_version} missed by {item.repository}",
        description=description,
        repository=item.repository,
        metadata=metadata,
        evidence_ids=_unique(evidence),
        kinds={"code"},
        dependency_change="major",
    )


def _write_missing(
    session: Session,
    organization_id: UUID,
    project_id: UUID,
    item: MissingKey,
    pages: list[dict[str, Any]],
) -> None:
    matched = _matching_pages(pages, [item.key_path])
    page_ids, page_evidence = _link_pages(matched)
    confluence = ", ".join(page_ids) if page_ids else "none"
    where = (
        f"{item.present_repository} profile {item.present_profile}"
        if item.shared_service and item.present_repository != item.repository
        else f"profile {item.present_profile}"
    )
    description = (
        f"{item.key_path} is present in {where} and missing in {item.repository} profile {item.profile}. "
        f"Values are not stored. Confluence: {confluence}."
    )
    metadata = {
        "repository": item.repository,
        "profile": item.profile,
        "key_path": item.key_path,
        "present_repository": item.present_repository,
        "present_profile": item.present_profile,
        "commits": [item.present_revision],
        "jira_keys": [],
        "pull_requests": [],
        "confluence_pages": page_ids,
        "shared_service": item.shared_service,
    }
    _write_scored(
        session,
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=finding_fingerprint(
            FindingType.CONFIG_KEY_MISSING_IN_ENV.value,
            f"{item.repository}|{item.profile}|{item.key_path}",
        ),
        finding_type=FindingType.CONFIG_KEY_MISSING_IN_ENV.value,
        title=f"{item.key_path} missing in {item.repository} {item.profile}",
        description=description,
        repository=item.repository,
        metadata=metadata,
        evidence_ids=_unique([_uuid(item.present_evidence_id), _uuid(item.anchor_evidence_id), *page_evidence]),
        kinds={"config_runtime"},
        dependency_change=None,
    )


def _write_unticketed(
    session: Session,
    organization_id: UUID,
    project_id: UUID,
    item: UnticketedDrift,
    pages: list[dict[str, Any]],
) -> None:
    matched = _matching_pages(pages, [item.key_path])
    page_ids, page_evidence = _link_pages(matched)
    confluence = ", ".join(page_ids) if page_ids else "none"
    reflected = ""
    if item.endpoint_or_host:
        reflected = (
            f" The endpoint or host hash in {item.other_repository} profile {item.other_profile} "
            "was not updated to the same hash."
        )
    description = (
        f"{item.key_path} salted hash in {item.repository} profile {item.profile} "
        f"differs from {item.other_repository} profile {item.other_profile}. "
        f"Commit {item.revision} has no Jira key. The raw value is not stored.{reflected} "
        f"Confluence: {confluence}."
    )
    metadata = {
        "repository": item.repository,
        "profile": item.profile,
        "key_path": item.key_path,
        "value_hash": item.value_hash,
        "other_repository": item.other_repository,
        "other_profile": item.other_profile,
        "other_value_hash": item.other_value_hash,
        "commits": [item.revision],
        "jira_keys": [],
        "pull_requests": [],
        "confluence_pages": page_ids,
        "endpoint_or_host": item.endpoint_or_host,
    }
    _write_scored(
        session,
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=finding_fingerprint(
            FindingType.CONFIG_DRIFT_UNTICKETED.value,
            f"{item.repository}|{item.profile}|{item.key_path}",
        ),
        finding_type=FindingType.CONFIG_DRIFT_UNTICKETED.value,
        title=f"{item.key_path} drifted in {item.repository} {item.profile} without a ticket",
        description=description,
        repository=item.repository,
        metadata=metadata,
        evidence_ids=_unique([_uuid(item.evidence_id), _uuid(item.other_evidence_id), *page_evidence]),
        kinds={"config_runtime"},
        dependency_change=None,
    )


def _unique(evidence_ids: list[UUID]) -> list[UUID]:
    seen: list[UUID] = []
    for evidence_id in evidence_ids:
        if evidence_id not in seen:
            seen.append(evidence_id)
    return seen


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
        SELECT fe.finding_id, e.uri, e.source_type, e.resource_id, e.revision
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
            }
        )
    return grouped
