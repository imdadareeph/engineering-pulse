"""Link commits and pull requests to Jira issues by explicit key."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from engineering_pulse.graph.postgres import PostgresGraphStore
from engineering_pulse.ingestion.store import upsert_evidence
from engineering_pulse.models import EngineeringEvent, JiraIssue


def correlate_jira(session: Session, *, organization_id: UUID) -> list[dict[str, str]]:
    issues = {row.issue_key: row for row in session.scalars(select(JiraIssue)).all()}
    graph = PostgresGraphStore()
    links: list[dict[str, str]] = []
    events = session.scalars(select(EngineeringEvent).where(EngineeringEvent.event_type == "COMMIT")).all()
    for event in events:
        keys = list((event.attributes or {}).get("jira_keys") or [])
        pull_requests = list((event.attributes or {}).get("pull_requests") or [])
        for key in keys:
            issue = issues.get(key)
            if issue is None:
                continue
            evidence_id, _hits = upsert_evidence(
                session,
                organization_id=organization_id,
                source_type="git",
                uri=f"git://correlation/{event.resource_id}/{key}",
                revision=event.source_revision,
                resource_type="correlation",
                resource_id=f"{event.resource_id}:{key}",
                acl_resource_type=event.acl_resource_type,
                acl_resource_id=event.acl_resource_id,
                title=f"{event.resource_id[:12]} references {key}",
                excerpt=f"Explicit Jira key {key} in commit or branch",
                metadata={"jira_key": key, "commit": event.resource_id},
            )
            commit_node = graph.upsert_node(
                session,
                organization_id=organization_id,
                kind="commit",
                natural_key=f"commit:{event.resource_id}",
                label=event.resource_id[:12],
                acl_resource_type=event.acl_resource_type,
                acl_resource_id=event.acl_resource_id,
            )
            issue_node = graph.upsert_node(
                session,
                organization_id=organization_id,
                kind="jira_issue",
                natural_key=f"jira_issue:{key}",
                label=key,
                acl_resource_type=issue.acl_resource_type,
                acl_resource_id=issue.acl_resource_id,
            )
            graph.add_edge(
                session,
                src_id=commit_node,
                dst_id=issue_node,
                kind="REFERENCES",
                provenance="observed",
                confidence=100,
                source_revision=event.source_revision,
                evidence_id=evidence_id,
            )
            for pull_request in pull_requests:
                pr_node = graph.upsert_node(
                    session,
                    organization_id=organization_id,
                    kind="pull_request",
                    natural_key=f"pull_request:{event.acl_resource_id}:{pull_request}",
                    label=pull_request,
                    acl_resource_type=event.acl_resource_type,
                    acl_resource_id=event.acl_resource_id,
                )
                graph.add_edge(
                    session,
                    src_id=pr_node,
                    dst_id=issue_node,
                    kind="IMPLEMENTS",
                    provenance="observed",
                    confidence=100,
                    source_revision=event.source_revision,
                    evidence_id=evidence_id,
                )
            links.append(
                {
                    "jira_key": key,
                    "revision": event.resource_id,
                    "pull_request": pull_requests[0] if pull_requests else "",
                }
            )
    return links
