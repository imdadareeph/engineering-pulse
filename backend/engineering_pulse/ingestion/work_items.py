"""Normalize Jira issues and Confluence revisions into events and access grants."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from engineering_pulse.connectors.confluence import NormalizedPage, grants_for_page, normalize_page
from engineering_pulse.connectors.jira import NormalizedIssue, normalize_issue
from engineering_pulse.graph.postgres import PostgresGraphStore
from engineering_pulse.ingestion.git_ingest import _secret_finding
from engineering_pulse.ingestion.store import replace_access, upsert_event, upsert_evidence
from engineering_pulse.models import ConfluencePage, DocumentRevision, JiraIssue
from engineering_pulse.security.redactor import prepare_untrusted, secret_hits
from engineering_pulse.util import new_id


def ingest_jira_issues(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    issues: list[dict[str, Any]],
    role_grants: list[dict[str, Any]],
) -> dict[str, int]:
    replace_access(session, source_type="jira", grants=role_grants)
    count = 0
    for raw in issues:
        issue = raw if isinstance(raw, NormalizedIssue) else normalize_issue(raw)
        acl_type = "jira_issue" if issue.security_groups else "jira_project"
        acl_id = issue.key if issue.security_groups else issue.project_key
        hits = secret_hits(f"{issue.summary}\n{issue.description}")
        safe_summary, _summary_hits = prepare_untrusted(issue.summary, context=f"jira-summary:{issue.key}")
        evidence_id, _prepared = upsert_evidence(
            session,
            organization_id=organization_id,
            source_type="jira",
            uri=f"jira://{issue.project_key}/issue/{issue.key}",
            revision=issue.issue_id,
            resource_type="jira_issue",
            resource_id=issue.key,
            acl_resource_type=acl_type,
            acl_resource_id=acl_id,
            title=safe_summary,
            excerpt=issue.description,
            metadata={"status": issue.status, "issue_type": issue.issue_type},
            captured_at=issue.updated_at,
        )
        existing = session.scalar(select(JiraIssue).where(JiraIssue.issue_key == issue.key))
        if existing is None:
            session.add(
                JiraIssue(
                    id=new_id(),
                    project_id=project_id,
                    issue_key=issue.key,
                    summary=safe_summary,
                    status=issue.status,
                    issue_type=issue.issue_type,
                    updated_at=issue.updated_at,
                    evidence_id=evidence_id,
                    acl_resource_type=acl_type,
                    acl_resource_id=acl_id,
                )
            )
            session.flush()
        upsert_event(
            session,
            organization_id=organization_id,
            project_id=project_id,
            source_type="jira",
            event_type="JIRA_ISSUE_UPDATED",
            resource_type="jira_issue",
            resource_id=issue.key,
            event_timestamp=issue.updated_at,
            actor=None,
            title=safe_summary,
            attributes={"status": issue.status, "issue_type": issue.issue_type, "project_key": issue.project_key},
            source_revision=issue.issue_id,
            evidence_id=evidence_id,
            acl_resource_type=acl_type,
            acl_resource_id=acl_id,
        )
        for history in issue.changelog:
            for item in history.get("items") or []:
                if item.get("field") != "status":
                    continue
                upsert_event(
                    session,
                    organization_id=organization_id,
                    project_id=project_id,
                    source_type="jira",
                    event_type="JIRA_TRANSITION",
                    resource_type="jira_issue",
                    resource_id=issue.key,
                    event_timestamp=issue.updated_at,
                    actor=(history.get("author") or {}).get("displayName"),
                    title=f"{issue.key} {item.get('fromString')} -> {item.get('toString')}",
                    attributes={
                        "from": item.get("fromString"),
                        "to": item.get("toString"),
                    },
                    source_revision=f"{issue.issue_id}:{item.get('fromString')}:{item.get('toString')}",
                    evidence_id=evidence_id,
                    acl_resource_type=acl_type,
                    acl_resource_id=acl_id,
                )
        for hit in hits:
            _secret_finding(
                session,
                organization_id=organization_id,
                project_id=project_id,
                hit=hit,
                repo_name=issue.key,
                sha=issue.issue_id,
                location=f"jira:{issue.key}",
                evidence_id=evidence_id,
                acl_resource_type=acl_type,
                acl_resource_id=acl_id,
                source_kind="jira",
            )
        if issue.security_groups:
            replace_issue_acl = [
                {
                    "resource_type": "jira_issue",
                    "resource_id": issue.key,
                    "group_name": f"jira:{issue.project_key}:{group}",
                    "members": [],
                    "principal_external_id": None,
                }
                for group in issue.security_groups
            ]
            # Additive: do not wipe project roles. Insert directly.
            _add_grants(session, source_type="jira", grants=replace_issue_acl)
        count += 1
    return {"issues": count}


def _add_grants(session: Session, *, source_type: str, grants: list[dict[str, Any]]) -> None:
    from datetime import datetime

    from engineering_pulse.models import AccessEntry
    from engineering_pulse.util import utcnow

    now: datetime = utcnow()
    for grant in grants:
        session.add(
            AccessEntry(
                id=new_id(),
                resource_type=grant["resource_type"],
                resource_id=grant["resource_id"],
                principal_id=None,
                group_name=grant.get("group_name"),
                permission="read",
                source_type=source_type,
                synced_at=now,
            )
        )
    session.flush()


def ingest_confluence_pages(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    pages: list[dict[str, Any]],
    membership: dict[str, list[str]],
) -> dict[str, int]:
    """membership maps group name -> principal external ids, from the fixture or API."""
    graph = PostgresGraphStore()
    grants: list[dict[str, Any]] = []
    count = 0
    for raw in pages:
        page = raw if isinstance(raw, NormalizedPage) else normalize_page(raw)
        safe_title, _title_hits = prepare_untrusted(page.title, context=f"confluence-title:{page.page_id}")
        for grant in grants_for_page(page):
            raw_group = grant.group_name.split(":")[-1] if grant.group_name else ""
            grants.append(
                {
                    "resource_type": grant.resource_type,
                    "resource_id": grant.resource_id,
                    "group_name": grant.group_name,
                    "members": membership.get(raw_group, []),
                    "principal_external_id": None,
                }
            )
        existing = session.scalar(select(ConfluencePage).where(ConfluencePage.page_id == page.page_id))
        if existing is None:
            existing = ConfluencePage(
                id=new_id(),
                project_id=project_id,
                page_id=page.page_id,
                space_key=page.space_key,
                title=safe_title,
                version=page.version,
                updated_at=page.updated_at,
                acl_resource_type="confluence_page",
                acl_resource_id=page.page_id,
            )
            session.add(existing)
            session.flush()
        graph.upsert_node(
            session,
            organization_id=organization_id,
            kind="confluence_page",
            natural_key=f"confluence_page:{page.page_id}",
            label=safe_title,
            acl_resource_type="confluence_page",
            acl_resource_id=page.page_id,
        )
        for revision in page.revisions:
            hits = secret_hits(revision.body)
            evidence_id, _prepared = upsert_evidence(
                session,
                organization_id=organization_id,
                source_type="confluence",
                uri=f"confluence://{page.space_key}/page/{page.page_id}?version={revision.version}",
                revision=str(revision.version),
                resource_type="confluence_page",
                resource_id=page.page_id,
                acl_resource_type="confluence_page",
                acl_resource_id=page.page_id,
                title=safe_title,
                excerpt=revision.body,
                metadata={"space_key": page.space_key, "version": revision.version},
                captured_at=revision.revised_at,
            )
            already = session.scalar(
                select(DocumentRevision).where(
                    DocumentRevision.page_row_id == existing.id,
                    DocumentRevision.version == revision.version,
                )
            )
            if already is None:
                session.add(
                    DocumentRevision(
                        id=new_id(),
                        page_row_id=existing.id,
                        version=revision.version,
                        revised_at=revision.revised_at,
                        evidence_id=evidence_id,
                    )
                )
                session.flush()
            upsert_event(
                session,
                organization_id=organization_id,
                project_id=project_id,
                source_type="confluence",
                event_type="CONFLUENCE_PAGE_REVISED",
                resource_type="confluence_page",
                resource_id=page.page_id,
                event_timestamp=revision.revised_at,
                actor=None,
                title=safe_title,
                attributes={"space_key": page.space_key, "version": revision.version},
                source_revision=str(revision.version),
                evidence_id=evidence_id,
                acl_resource_type="confluence_page",
                acl_resource_id=page.page_id,
            )
            for hit in hits:
                _secret_finding(
                    session,
                    organization_id=organization_id,
                    project_id=project_id,
                    hit=hit,
                    repo_name=page.space_key,
                    sha=str(revision.version),
                    location=f"confluence:{page.page_id}",
                    evidence_id=evidence_id,
                    acl_resource_type="confluence_page",
                    acl_resource_id=page.page_id,
                    source_kind="confluence",
                )
        count += 1
    replace_access(session, source_type="confluence", grants=grants)
    return {"pages": count}
