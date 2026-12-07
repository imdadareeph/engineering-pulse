"""SQLAlchemy models for the milestone 1 schema.

The Alembic migration is the source of truth for constraints that SQLAlchemy
cannot express directly (NULLS NOT DISTINCT, append-only triggers).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def _uuid() -> Any:
    return mapped_column(PGUUID(as_uuid=True), primary_key=True)


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[UUID] = _uuid()
    slug: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("organization_id", "slug"),)

    id: Mapped[UUID] = _uuid()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))
    slug: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class Principal(Base):
    __tablename__ = "principals"

    id: Mapped[UUID] = _uuid()
    external_id: Mapped[str] = mapped_column(Text, unique=True)
    display_name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[UUID] = _uuid()
    name: Mapped[str] = mapped_column(Text, unique=True)
    description: Mapped[str] = mapped_column(Text)


class RoleAssignment(Base):
    __tablename__ = "role_assignments"

    id: Mapped[UUID] = _uuid()
    principal_id: Mapped[UUID] = mapped_column(ForeignKey("principals.id"))
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"))
    project_id: Mapped[UUID | None] = mapped_column(ForeignKey("projects.id"), nullable=True)


class PrincipalGroup(Base):
    __tablename__ = "principal_groups"
    __table_args__ = (UniqueConstraint("principal_id", "group_name", "source_type"),)

    id: Mapped[UUID] = _uuid()
    principal_id: Mapped[UUID] = mapped_column(ForeignKey("principals.id"))
    group_name: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(Text)


class Connector(Base):
    __tablename__ = "connectors"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    id: Mapped[UUID] = _uuid()
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(Text)
    deployment: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    keyring_item: Mapped[str | None] = mapped_column(Text, nullable=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[UUID] = _uuid()
    connector_id: Mapped[UUID] = mapped_column(ForeignKey("connectors.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(Text)
    records_seen: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class SyncCursor(Base):
    __tablename__ = "sync_cursors"

    connector_id: Mapped[UUID] = mapped_column(ForeignKey("connectors.id"), primary_key=True)
    cursor_value: Mapped[dict[str, Any]] = mapped_column(JSONB)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(Text)


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    id: Mapped[UUID] = _uuid()
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(Text)
    mirror_path: Mapped[str] = mapped_column(Text)
    default_branch: Mapped[str | None] = mapped_column(Text, nullable=True)


class Evidence(Base):
    __tablename__ = "evidence"

    id: Mapped[UUID] = _uuid()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))
    source_type: Mapped[str] = mapped_column(Text)
    uri: Mapped[str] = mapped_column(Text)
    revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str] = mapped_column(Text)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resource_type: Mapped[str] = mapped_column(Text)
    resource_id: Mapped[str] = mapped_column(Text)
    acl_resource_type: Mapped[str] = mapped_column(Text)
    acl_resource_id: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    redacted_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB)


class EngineeringEvent(Base):
    __tablename__ = "engineering_events"

    id: Mapped[UUID] = _uuid()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    source_type: Mapped[str] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text)
    resource_type: Mapped[str] = mapped_column(Text)
    resource_id: Mapped[str] = mapped_column(Text)
    event_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    actor: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB)
    source_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(Text, unique=True)
    evidence_id: Mapped[UUID] = mapped_column(ForeignKey("evidence.id"))
    acl_resource_type: Mapped[str] = mapped_column(Text)
    acl_resource_id: Mapped[str] = mapped_column(Text)


class JiraIssue(Base):
    __tablename__ = "jira_issues"

    id: Mapped[UUID] = _uuid()
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    issue_key: Mapped[str] = mapped_column(Text, unique=True)
    summary: Mapped[str] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text, nullable=True)
    issue_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    evidence_id: Mapped[UUID | None] = mapped_column(ForeignKey("evidence.id"), nullable=True)
    acl_resource_type: Mapped[str] = mapped_column(Text)
    acl_resource_id: Mapped[str] = mapped_column(Text)


class ConfluencePage(Base):
    __tablename__ = "confluence_pages"

    id: Mapped[UUID] = _uuid()
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    page_id: Mapped[str] = mapped_column(Text, unique=True)
    space_key: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    version: Mapped[int | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acl_resource_type: Mapped[str] = mapped_column(Text)
    acl_resource_id: Mapped[str] = mapped_column(Text)


class DocumentRevision(Base):
    __tablename__ = "document_revisions"
    __table_args__ = (UniqueConstraint("page_id", "version"),)

    id: Mapped[UUID] = _uuid()
    page_row_id: Mapped[UUID] = mapped_column("page_id", ForeignKey("confluence_pages.id"))
    version: Mapped[int]
    revised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    evidence_id: Mapped[UUID] = mapped_column(ForeignKey("evidence.id"))


class ConfigurationRecord(Base):
    __tablename__ = "configurations"
    __table_args__ = (
        UniqueConstraint("repository_id", "file_path", "key_path", "source_revision"),
    )

    id: Mapped[UUID] = _uuid()
    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id"))
    file_path: Mapped[str] = mapped_column(Text)
    key_path: Mapped[str] = mapped_column(Text)
    value_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    previous_value_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    change_type: Mapped[str] = mapped_column(Text)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    source_revision: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"

    id: Mapped[UUID] = _uuid()
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    module: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(Text)
    model_provider: Mapped[str] = mapped_column(Text)
    model_name: Mapped[str] = mapped_column(Text)


class Finding(Base):
    __tablename__ = "findings"

    id: Mapped[UUID] = _uuid()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    fingerprint: Mapped[str] = mapped_column(Text, unique=True)
    finding_type: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Numeric(6, 2))
    impact_score: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    risk_score: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    status: Mapped[str] = mapped_column(Text, default="open")
    evidence_class: Mapped[str] = mapped_column(Text)
    policy_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB)
    acl_resource_type: Mapped[str] = mapped_column(Text)
    acl_resource_id: Mapped[str] = mapped_column(Text)


class FindingObservation(Base):
    __tablename__ = "finding_observations"
    __table_args__ = (UniqueConstraint("finding_id", "analysis_run_id"),)

    id: Mapped[UUID] = _uuid()
    finding_id: Mapped[UUID] = mapped_column(ForeignKey("findings.id"))
    analysis_run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_runs.id"))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    confidence: Mapped[float] = mapped_column(Numeric(6, 2))
    impact_score: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    risk_score: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    severity: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    evidence_class: Mapped[str] = mapped_column(Text)


class FindingEvidence(Base):
    __tablename__ = "finding_evidence"

    finding_id: Mapped[UUID] = mapped_column(ForeignKey("findings.id"), primary_key=True)
    evidence_id: Mapped[UUID] = mapped_column(ForeignKey("evidence.id"), primary_key=True)
    contribution: Mapped[float] = mapped_column(Numeric(6, 2), default=1)
    citation_status: Mapped[str] = mapped_column(Text, default="verified")


class AccessEntry(Base):
    __tablename__ = "access_entries"

    id: Mapped[UUID] = _uuid()
    resource_type: Mapped[str] = mapped_column(Text)
    resource_id: Mapped[str] = mapped_column(Text)
    principal_id: Mapped[UUID | None] = mapped_column(ForeignKey("principals.id"), nullable=True)
    group_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    permission: Mapped[str] = mapped_column(Text, default="read")
    source_type: Mapped[str] = mapped_column(Text)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    principal_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(Text)
    resource_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    resource_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[UUID] = _uuid()
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    analysis_run_id: Mapped[UUID | None] = mapped_column(ForeignKey("analysis_runs.id"), nullable=True)
    report_type: Mapped[str] = mapped_column(Text)
    requested_by: Mapped[UUID | None] = mapped_column(ForeignKey("principals.id"), nullable=True)
    access_scope: Mapped[list[str]] = mapped_column(JSONB)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class ReportFinding(Base):
    __tablename__ = "report_findings"

    report_id: Mapped[UUID] = mapped_column(ForeignKey("reports.id"), primary_key=True)
    finding_id: Mapped[UUID] = mapped_column(ForeignKey("findings.id"), primary_key=True)


class GraphNode(Base):
    __tablename__ = "graph_nodes"

    id: Mapped[UUID] = _uuid()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))
    kind: Mapped[str] = mapped_column(Text)
    natural_key: Mapped[str] = mapped_column(Text, unique=True)
    label: Mapped[str] = mapped_column(Text)
    acl_resource_type: Mapped[str] = mapped_column(Text)
    acl_resource_id: Mapped[str] = mapped_column(Text)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB)


class GraphEdge(Base):
    __tablename__ = "graph_edges"

    id: Mapped[UUID] = _uuid()
    src_id: Mapped[UUID] = mapped_column(ForeignKey("graph_nodes.id"))
    dst_id: Mapped[UUID] = mapped_column(ForeignKey("graph_nodes.id"))
    kind: Mapped[str] = mapped_column(Text)
    provenance: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Numeric(6, 2))
    source_revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    evidence_id: Mapped[UUID | None] = mapped_column(ForeignKey("evidence.id"), nullable=True)


class Embedding(Base):
    __tablename__ = "embeddings"
    __table_args__ = (UniqueConstraint("evidence_id", "collection"),)

    id: Mapped[UUID] = _uuid()
    evidence_id: Mapped[UUID] = mapped_column(ForeignKey("evidence.id"))
    collection: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(Text)
    embed_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    embed_dimensions: Mapped[int | None] = mapped_column(nullable=True)
    acl_resource_type: Mapped[str] = mapped_column(Text)
    acl_resource_id: Mapped[str] = mapped_column(Text)
