"""Idempotent persistence for evidence, events, findings, and access grants."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from engineering_pulse.models import (
    AccessEntry,
    ConfigurationRecord,
    Evidence,
    Finding,
    FindingEvidence,
    FindingObservation,
    Principal,
    PrincipalGroup,
    Project,
)
from engineering_pulse.models import EngineeringEvent as EngineeringEventRow
from engineering_pulse.security.redactor import assert_no_secrets, prepare_untrusted
from engineering_pulse.util import canonical_json, event_fingerprint, new_id, sha256_text, utcnow


def clean_text(value: str | None, *, context: str) -> tuple[str | None, list[Any]]:
    if value is None:
        return None, []
    cleaned, hits = prepare_untrusted(value, context=context)
    return cleaned, hits


def upsert_evidence(
    session: Session,
    *,
    organization_id: UUID,
    source_type: str,
    uri: str,
    revision: str | None,
    resource_type: str,
    resource_id: str,
    acl_resource_type: str,
    acl_resource_id: str,
    title: str | None,
    excerpt: str | None,
    metadata: dict[str, Any] | None = None,
    captured_at: datetime | None = None,
) -> tuple[UUID, list[Any]]:
    safe_title, title_hits = clean_text(title, context=f"evidence-title:{uri}")
    safe_excerpt, excerpt_hits = clean_text(excerpt, context=f"evidence-excerpt:{uri}")
    metadata = metadata or {}
    assert_no_secrets(canonical_json(metadata), context=f"evidence-metadata:{uri}")
    content_hash = sha256_text(
        canonical_json({"title": safe_title, "excerpt": safe_excerpt, "uri": uri, "revision": revision})
    )
    stmt = select(Evidence).where(
        Evidence.source_type == source_type,
        Evidence.uri == uri,
        Evidence.content_hash == content_hash,
    )
    if revision is None:
        stmt = stmt.where(Evidence.revision.is_(None))
    else:
        stmt = stmt.where(Evidence.revision == revision)
    existing = session.scalar(stmt)
    if existing is not None:
        return existing.id, title_hits + excerpt_hits
    row = Evidence(
        id=new_id(),
        organization_id=organization_id,
        source_type=source_type,
        uri=uri,
        revision=revision,
        content_hash=content_hash,
        captured_at=captured_at or utcnow(),
        resource_type=resource_type,
        resource_id=resource_id,
        acl_resource_type=acl_resource_type,
        acl_resource_id=acl_resource_id,
        title=safe_title,
        redacted_excerpt=safe_excerpt,
        metadata_json=metadata,
    )
    session.add(row)
    session.flush()
    return row.id, title_hits + excerpt_hits


def upsert_event(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    source_type: str,
    event_type: str,
    resource_type: str,
    resource_id: str,
    event_timestamp: datetime,
    actor: str | None,
    title: str | None,
    attributes: dict[str, Any],
    source_revision: str | None,
    evidence_id: UUID,
    acl_resource_type: str,
    acl_resource_id: str,
) -> UUID:
    safe_title, _hits = clean_text(title, context=f"event-title:{resource_id}")
    assert_no_secrets(canonical_json(attributes), context=f"event-attributes:{resource_id}")
    content_hash = sha256_text(
        canonical_json(
            {
                "event_type": event_type,
                "resource_id": resource_id,
                "title": safe_title,
                "attributes": attributes,
                "source_revision": source_revision,
            }
        )
    )
    fingerprint = event_fingerprint(
        source_type, resource_id, source_revision, event_type, content_hash
    )
    existing = session.scalar(
        select(EngineeringEventRow).where(EngineeringEventRow.fingerprint == fingerprint)
    )
    if existing is not None:
        return existing.id
    row = EngineeringEventRow(
        id=new_id(),
        organization_id=organization_id,
        project_id=project_id,
        source_type=source_type,
        event_type=event_type,
        resource_type=resource_type,
        resource_id=resource_id,
        event_timestamp=event_timestamp,
        ingested_at=utcnow(),
        actor=actor,
        title=safe_title,
        attributes=attributes,
        source_revision=source_revision,
        content_hash=content_hash,
        fingerprint=fingerprint,
        evidence_id=evidence_id,
        acl_resource_type=acl_resource_type,
        acl_resource_id=acl_resource_id,
    )
    session.add(row)
    session.flush()
    return row.id


def upsert_finding(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    fingerprint: str,
    finding_type: str,
    title: str,
    description: str,
    severity: str,
    confidence: float,
    impact_score: float,
    risk_score: float,
    evidence_class: str,
    policy_rationale: str | None,
    acl_resource_type: str,
    acl_resource_id: str,
    metadata: dict[str, Any],
    evidence_id: UUID | None,
) -> UUID:
    assert_no_secrets(title, context="finding-title")
    assert_no_secrets(description, context="finding-description")
    assert_no_secrets(canonical_json(metadata), context="finding-metadata")
    now = utcnow()
    existing = session.scalar(select(Finding).where(Finding.fingerprint == fingerprint))
    if existing is None:
        existing = Finding(
            id=new_id(),
            organization_id=organization_id,
            project_id=project_id,
            fingerprint=fingerprint,
            finding_type=finding_type,
            title=title,
            description=description,
            severity=severity,
            confidence=confidence,
            impact_score=impact_score,
            risk_score=risk_score,
            status="open",
            evidence_class=evidence_class,
            policy_rationale=policy_rationale,
            first_observed_at=now,
            last_observed_at=now,
            metadata_json=metadata,
            acl_resource_type=acl_resource_type,
            acl_resource_id=acl_resource_id,
        )
        session.add(existing)
        session.flush()
    else:
        existing.last_observed_at = now
        existing.title = title
        existing.severity = severity
        existing.confidence = confidence
        existing.impact_score = impact_score
        existing.risk_score = risk_score
        existing.description = description
        existing.evidence_class = evidence_class
        existing.policy_rationale = policy_rationale
        existing.metadata_json = metadata
        existing.acl_resource_type = acl_resource_type
        existing.acl_resource_id = acl_resource_id
    if evidence_id is not None:
        linked = session.scalar(
            select(FindingEvidence).where(
                FindingEvidence.finding_id == existing.id,
                FindingEvidence.evidence_id == evidence_id,
            )
        )
        if linked is None:
            session.add(
                FindingEvidence(
                    finding_id=existing.id,
                    evidence_id=evidence_id,
                    contribution=1,
                    citation_status="verified",
                )
            )
            session.flush()
    return existing.id


def add_observation(
    session: Session,
    *,
    finding_id: UUID,
    analysis_run_id: UUID,
    confidence: float,
    impact_score: float | None,
    risk_score: float | None,
    severity: str,
    description: str,
    evidence_class: str,
) -> None:
    existing = session.scalar(
        select(FindingObservation).where(
            FindingObservation.finding_id == finding_id,
            FindingObservation.analysis_run_id == analysis_run_id,
        )
    )
    if existing is not None:
        return
    session.add(
        FindingObservation(
            id=new_id(),
            finding_id=finding_id,
            analysis_run_id=analysis_run_id,
            observed_at=utcnow(),
            confidence=confidence,
            impact_score=impact_score,
            risk_score=risk_score,
            severity=severity,
            description=description,
            evidence_class=evidence_class,
        )
    )
    session.flush()


def upsert_configuration(
    session: Session,
    *,
    repository_id: UUID,
    file_path: str,
    key_path: str,
    value_hash: str | None,
    previous_value_hash: str | None,
    change_type: str,
    sensitive: bool,
    source_revision: str,
    observed_at: datetime,
) -> None:
    existing = session.scalar(
        select(ConfigurationRecord).where(
            ConfigurationRecord.repository_id == repository_id,
            ConfigurationRecord.file_path == file_path,
            ConfigurationRecord.key_path == key_path,
            ConfigurationRecord.source_revision == source_revision,
        )
    )
    if existing is not None:
        return
    session.add(
        ConfigurationRecord(
            id=new_id(),
            repository_id=repository_id,
            file_path=file_path,
            key_path=key_path,
            value_hash=value_hash,
            previous_value_hash=previous_value_hash,
            change_type=change_type,
            sensitive=sensitive,
            source_revision=source_revision,
            observed_at=observed_at,
        )
    )
    session.flush()


def get_or_create_principal(session: Session, external_id: str, display_name: str | None = None) -> Principal:
    existing = session.scalar(select(Principal).where(Principal.external_id == external_id))
    if existing is not None:
        return existing
    principal = Principal(id=new_id(), external_id=external_id, display_name=display_name or external_id)
    session.add(principal)
    session.flush()
    return principal


def replace_access(
    session: Session,
    *,
    source_type: str,
    grants: list[dict[str, Any]],
) -> int:
    """Replace one source's access list and group membership.

    grants: {resource_type, resource_id, group_name, members: [external_id], principal_external_id?}
    """
    session.execute(delete(AccessEntry).where(AccessEntry.source_type == source_type))
    session.execute(delete(PrincipalGroup).where(PrincipalGroup.source_type == source_type))
    written = 0
    seen_groups: set[tuple[UUID, str]] = set()
    now = utcnow()
    for grant in grants:
        members = list(grant.get("members") or [])
        principal_external_id = grant.get("principal_external_id")
        group_name = grant.get("group_name")
        if principal_external_id:
            principal = get_or_create_principal(session, str(principal_external_id))
            session.add(
                AccessEntry(
                    id=new_id(),
                    resource_type=grant["resource_type"],
                    resource_id=grant["resource_id"],
                    principal_id=principal.id,
                    group_name=None,
                    permission="read",
                    source_type=source_type,
                    synced_at=now,
                )
            )
            written += 1
        if group_name:
            session.add(
                AccessEntry(
                    id=new_id(),
                    resource_type=grant["resource_type"],
                    resource_id=grant["resource_id"],
                    principal_id=None,
                    group_name=str(group_name),
                    permission="read",
                    source_type=source_type,
                    synced_at=now,
                )
            )
            written += 1
            for member in members:
                principal = get_or_create_principal(session, str(member))
                key = (principal.id, str(group_name))
                if key in seen_groups:
                    continue
                seen_groups.add(key)
                session.add(
                    PrincipalGroup(
                        id=new_id(),
                        principal_id=principal.id,
                        group_name=str(group_name),
                        source_type=source_type,
                    )
                )
    session.flush()
    from engineering_pulse.ingestion.dependencies import record_dependency_inconsistencies

    for project in session.scalars(select(Project)).all():
        record_dependency_inconsistencies(
            session,
            organization_id=project.organization_id,
            project_id=project.id,
        )
    return written
