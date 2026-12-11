"""Change Radar: events in a window, explicit Jira links, and a validated briefing."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from engineering_pulse.finding_types import FindingType
from engineering_pulse.ingestion.store import add_observation, upsert_finding
from engineering_pulse.llm.allowlist import REMOTE_PROVIDERS
from engineering_pulse.llm.base import LanguageModel
from engineering_pulse.llm.claude_cli import ClaudeCliError, ClaudeToolsError
from engineering_pulse.llm.facts import build_facts, deterministic_summary
from engineering_pulse.llm.guard import GuardedModel, ProviderPayloadError, RemoteLLMDisabled
from engineering_pulse.llm.restricted import opted_in_scopes, restricted_scope_ids, summarize_remote_facts
from engineering_pulse.models import AnalysisRun, Evidence, Finding, JiraIssue, Report, ReportFinding
from engineering_pulse.scoring import CONFIDENCE_DIRECT, score_change
from engineering_pulse.security.acl import acl_exists_sql
from engineering_pulse.security.audit import write_audit
from engineering_pulse.security.citations import (
    extract_citation_ids,
    narrative_contains_hidden_id,
    narrative_is_usable,
    validate_citations,
)
from engineering_pulse.security.projection import (
    load_caller_scope,
    load_finding_evidence,
    project_finding_view,
    project_report_content,
)
from engineering_pulse.security.redactor import assert_no_secrets, secret_hits
from engineering_pulse.util import canonical_json, finding_fingerprint, new_id, utcnow


def _rows(session: Session, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(sql), params).mappings()]


def generate_change_radar(
    session: Session,
    *,
    principal_id: UUID,
    principal_external_id: str,
    organization_id: UUID,
    project_id: UUID,
    start: datetime,
    end: datetime,
    label: str,
    model: LanguageModel,
    repository: str | None = None,
    finding_type: str | None = None,
) -> dict[str, Any]:
    scope = load_caller_scope(session, principal_id)
    visible = scope["visible"]
    event_acl = acl_exists_sql("e.acl_resource_type", "e.acl_resource_id")
    params = {
        "principal_id": principal_id,
        "start": start,
        "end": end,
        "project_id": project_id,
        "repository": repository,
    }
    events = _rows(
        session,
        f"""
        SELECT e.id, e.event_type, e.resource_id, e.title, e.event_timestamp,
               e.attributes, e.source_revision, e.evidence_id, e.acl_resource_id
        FROM engineering_events e
        WHERE e.project_id = :project_id
          AND e.event_timestamp >= :start
          AND e.event_timestamp < :end
          AND (CAST(:repository AS text) IS NULL OR e.acl_resource_id = :repository)
          AND {event_acl}
        ORDER BY e.event_timestamp
        """,
        params,
    )
    commits = [event for event in events if event["event_type"] == "COMMIT"]
    previous_start = start - (end - start)
    previous = _rows(
        session,
        f"""
        SELECT count(*) AS commits
        FROM engineering_events e
        WHERE e.project_id = :project_id
          AND e.event_type = 'COMMIT'
          AND e.event_timestamp >= :previous_start
          AND e.event_timestamp < :start
          AND (CAST(:repository AS text) IS NULL OR e.acl_resource_id = :repository)
          AND {event_acl}
        """,
        {**params, "previous_start": previous_start},
    )
    previous_commits = int(previous[0]["commits"]) if previous else 0
    classifications: dict[str, int] = {}
    for commit in commits:
        kind = str((commit["attributes"] or {}).get("change_class") or "other")
        classifications[kind] = classifications.get(kind, 0) + 1
        if not (commit["attributes"] or {}).get("jira_keys"):
            _commit_without_jira(
                session,
                organization_id=organization_id,
                project_id=project_id,
                commit=commit,
            )

    jira_links = _visible_links(session, commits, visible)
    config_changes: list[dict[str, str]] = []
    for event in events:
        if not str(event["event_type"]).startswith("CONFIG_"):
            continue
        attrs = event["attributes"] or {}
        path = attrs.get("path")
        key_path = attrs.get("key_path")
        change_type = attrs.get("change_type")
        if isinstance(path, str) and isinstance(key_path, str) and isinstance(change_type, str):
            config_changes.append({"path": path, "key_path": key_path, "change_type": change_type})
    dependency_changes = [
        {
            "coordinate": (event["attributes"] or {}).get("coordinate"),
            "previous_version": (event["attributes"] or {}).get("previous_version"),
            "new_version": (event["attributes"] or {}).get("new_version"),
            "change_class": (event["attributes"] or {}).get("change_class"),
        }
        for event in events
        if event["event_type"] == "DEPENDENCY_CHANGED"
    ]
    findings = _visible_findings(
        session,
        principal_id,
        project_id,
        start,
        end,
        repository=repository,
        finding_type=finding_type,
    )
    secret_names = {item.value for item in FindingType.secret_types()}
    secret_findings = [finding for finding in findings if finding["finding_type"] in secret_names]
    allowed_ids = _allowed_ids(commits, jira_links, events)
    facts = build_facts(
        window_label=label,
        commit_count=len(commits),
        repository_count=len({commit["acl_resource_id"] for commit in commits}),
        jira_links=jira_links,
        config_changes=config_changes,
        secret_finding_count=len(secret_findings),
        current_commits=len(commits),
        previous_commits=previous_commits,
        classifications=classifications,
        allowed_ids=allowed_ids,
    )
    full_scopes = sorted(
        {str(item["acl_resource_id"]) for item in commits + events if item.get("acl_resource_id")}
    )
    if getattr(model, "provider", "") in REMOTE_PROVIDERS:
        facts, full_scopes = summarize_remote_facts(
            facts=facts,
            commits=commits,
            events=events,
            findings=findings,
            restricted=restricted_scope_ids(session),
            opted_in=opted_in_scopes(),
        )
    if isinstance(model, GuardedModel):
        model.scopes_sent_in_full = full_scopes
    summary, narrative_source, flagged = _narrate(session, model, facts, principal_id)
    assert_no_secrets(summary, context="radar-summary")
    assert_no_secrets(canonical_json(facts), context="radar-facts")

    run = AnalysisRun(
        id=new_id(),
        project_id=project_id,
        module="change_radar",
        started_at=utcnow(),
        finished_at=utcnow(),
        status="succeeded",
        model_provider=model.provider,
        model_name=model.model_name,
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

    evidence_refs = _evidence_uris(session, principal_id, [event["evidence_id"] for event in events])
    content: dict[str, Any] = {
        "report_type": "change_radar",
        "window": {"start": start.isoformat(), "end": end.isoformat(), "label": label},
        "principal": principal_external_id,
        "narrative_source": narrative_source,
        "summary": summary,
        "change_count": len(commits),
        "repository_activity": _activity(commits),
        "changes": [
            {
                "event_type": event["event_type"],
                "repository": event["acl_resource_id"],
                "resource_id": event["resource_id"],
                "title": event["title"],
                "timestamp": event["event_timestamp"].isoformat(),
                "change_class": (event["attributes"] or {}).get("change_class"),
            }
            for event in events
        ],
        "jira_correlation": jira_links,
        "configuration_changes": config_changes,
        "dependency_changes": dependency_changes,
        "secret_exposure": [
            {
                "title": finding["title"],
                "description": finding["description"],
                "severity": finding["severity"],
                "evidence_class": finding["evidence_class"],
            }
            for finding in secret_findings
        ],
        "comparison": {
            "previous_window_start": previous_start.isoformat(),
            "current_commits": len(commits),
            "previous_commits": previous_commits,
            "delta": len(commits) - previous_commits,
        },
        "classifications": classifications,
        "findings": [
            {
                "id": str(finding["id"]),
                "finding_type": finding["finding_type"],
                "repository": finding.get("repository"),
                "title": finding["title"],
                "description": finding["description"],
                "severity": finding["severity"],
                "confidence": float(finding["confidence"]),
                "evidence_class": finding["evidence_class"],
                "policy_rationale": finding["policy_rationale"],
            }
            for finding in findings
        ],
        "evidence_references": evidence_refs,
        "flagged_citations": flagged,
        "sync_completeness": {"status": "complete"},
        "model": _reported_model(model, narrative_source),
    }
    content = project_report_content(
        content,
        visible,
        visible_jira=scope["jira"],
        visible_pages=scope["pages"],
    )
    assert_no_secrets(canonical_json(content), context="radar-report")
    report = Report(
        id=new_id(),
        project_id=project_id,
        analysis_run_id=run.id,
        report_type="change_radar",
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
        detail={"report_type": "change_radar", "window": label, "change_count": len(commits)},
        session=session,
    )
    return content


def _commit_without_jira(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    commit: dict[str, Any],
) -> None:
    scored = score_change(
        repositories=1,
        services=0,
        dependency_change=None,
        service_tier="standard",
        kinds={"code"},
        teams=1,
        confidence=CONFIDENCE_DIRECT,
    )
    sha = str(commit["resource_id"])
    upsert_finding(
        session,
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=finding_fingerprint(FindingType.COMMIT_WITHOUT_JIRA.value, sha),
        finding_type=FindingType.COMMIT_WITHOUT_JIRA.value,
        title=f"Commit {sha[:12]} has no explicit Jira key",
        description=(
            f"Commit {sha[:12]} does not contain a configured Jira key in its subject, body, or branch names. "
            "This is an observation of the text, not proof that no ticket exists."
        ),
        severity=scored.severity,
        confidence=scored.confidence,
        impact_score=scored.impact,
        risk_score=scored.risk,
        evidence_class="verified",
        policy_rationale=None,
        acl_resource_type="repository",
        acl_resource_id=str(commit["acl_resource_id"]),
        metadata={"revision": sha},
        evidence_id=commit["evidence_id"],
    )


def _visible_links(
    session: Session,
    commits: list[dict[str, Any]],
    visible: set[str],
) -> list[dict[str, str]]:
    issues = {row.issue_key: row for row in session.scalars(select(JiraIssue)).all()}
    links: list[dict[str, str]] = []
    for commit in commits:
        pull_requests = list((commit["attributes"] or {}).get("pull_requests") or [])
        for key in (commit["attributes"] or {}).get("jira_keys") or []:
            issue = issues.get(key)
            if issue is None:
                continue
            if f"{issue.acl_resource_type}:{issue.acl_resource_id}" not in visible:
                continue
            links.append(
                {
                    "jira_key": key,
                    "revision": str(commit["resource_id"]),
                    "pull_request": pull_requests[0] if pull_requests else "",
                }
            )
    return links


def _visible_findings(
    session: Session,
    principal_id: UUID,
    project_id: UUID,
    start: datetime,
    end: datetime,
    repository: str | None = None,
    finding_type: str | None = None,
) -> list[dict[str, Any]]:
    finding_acl = acl_exists_sql("f.acl_resource_type", "f.acl_resource_id")
    evidence_acl = acl_exists_sql("ev.acl_resource_type", "ev.acl_resource_id")
    rows = _rows(
        session,
        f"""
        SELECT f.id, f.finding_type, f.title, f.description, f.severity, f.confidence,
               f.impact_score, f.risk_score, f.evidence_class, f.policy_rationale,
               f.acl_resource_id AS repository
        FROM findings f
        WHERE f.project_id = :project_id
          AND f.status = 'open'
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
            AND (
              f.finding_type IN ('SECRET_IN_HISTORY_ROTATE', 'SECRET_IN_SOURCE_ROTATE')
              OR EXISTS (
                  SELECT 1
                  FROM finding_evidence fe
                  JOIN evidence ev ON ev.id = fe.evidence_id
                  WHERE fe.finding_id = f.id
                    AND ev.captured_at >= :start
                    AND ev.captured_at < :end
              )
          )
        ORDER BY f.severity, f.title
        """,
        {
            "principal_id": principal_id,
            "project_id": project_id,
            "start": start,
            "end": end,
            "repository": repository,
            "finding_type": finding_type,
        },
    )
    scope = load_caller_scope(session, principal_id)
    evidence = load_finding_evidence(session, [row["id"] for row in rows])
    projected: list[dict[str, Any]] = []
    for row in rows:
        stored = session.get(Finding, row["id"])
        if stored is not None:
            row["description"] = stored.description
            row["metadata"] = stored.metadata_json
        row["evidence"] = evidence.get(row["id"], [])
        view = project_finding_view(
            row,
            scope["visible"],
            visible_jira=scope["jira"],
            visible_pages=scope["pages"],
        )
        if view is None:
            continue
        row["title"] = view["title"]
        row["description"] = view["description"]
        projected.append(row)
    return projected


def _allowed_ids(
    commits: list[dict[str, Any]],
    links: list[dict[str, str]],
    events: list[dict[str, Any]],
) -> list[str]:
    ids: list[str] = []
    for commit in commits:
        ids.append(str(commit["resource_id"]))
        ids.extend(str(item) for item in (commit["attributes"] or {}).get("pull_requests") or [])
    for link in links:
        ids.append(link["jira_key"])
        if link["pull_request"]:
            ids.append(link["pull_request"])
    for event in events:
        if event["event_type"] == "JIRA_ISSUE_UPDATED":
            ids.append(str(event["resource_id"]))
        if event["event_type"] == "CONFLUENCE_PAGE_REVISED":
            ids.append(str(event["resource_id"]))
    unique: list[str] = []
    for item in ids:
        if item and item not in unique:
            unique.append(item)
    return unique


def _reported_model(model: LanguageModel, narrative_source: str) -> dict[str, str]:
    if narrative_source == "deterministic_fallback":
        return {"provider": "deterministic", "model": "fallback"}
    return {"provider": model.provider, "model": model.model_name or "unset"}


def _narrate(
    session: Session,
    model: LanguageModel,
    facts: dict[str, Any],
    principal_id: UUID,
) -> tuple[str, str, list[str]]:
    fallback = deterministic_summary(facts)
    try:
        raw = model.brief(facts)
    except (ClaudeCliError, ClaudeToolsError, RemoteLLMDisabled, ProviderPayloadError):
        raise
    except Exception:
        return fallback, "deterministic_fallback", []
    parsed = _parse_json(raw)
    flagged: list[str] = []
    if parsed is not None:
        tokens = [str(token) for token in (parsed.get("cited_ids") or [])]
        tokens.extend(extract_citation_ids(str(parsed.get("summary") or "")))
        checked = validate_citations(session, tokens, principal_id)
        flagged = [token for token in checked.dropped if not secret_hits(token)]
        candidate = str(parsed.get("summary") or "")
        usable = narrative_is_usable(candidate, change_count=int(facts["commit_count"]))
        hidden = narrative_contains_hidden_id(session, principal_id, candidate)
        if usable and not hidden:
            return candidate, model.provider, flagged
    return fallback, "deterministic_fallback", flagged


def _parse_json(raw: str) -> dict[str, Any] | None:
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            loaded = json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            return None
    if isinstance(loaded, dict):
        return loaded
    return None


def _activity(commits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for commit in commits:
        name = str(commit["acl_resource_id"])
        counts[name] = counts.get(name, 0) + 1
    return [{"repository": name, "commits": count} for name, count in sorted(counts.items())]


def _evidence_uris(session: Session, principal_id: UUID, evidence_ids: list[Any]) -> list[str]:
    # Evidence ids come from events that already passed the caller's ACL.
    del principal_id
    if not evidence_ids:
        return []
    rows = session.scalars(select(Evidence.uri).where(Evidence.id.in_(evidence_ids)).order_by(Evidence.uri)).all()
    return [str(row) for row in rows]
