"""Initial schema: events, evidence, findings, access control, audit log.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-07

Requires PostgreSQL 15+ for UNIQUE NULLS NOT DISTINCT and pgvector.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE organizations (
    id UUID PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE projects (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (organization_id, slug)
);

CREATE TABLE principals (
    id UUID PRIMARY KEY,
    external_id TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE roles (
    id UUID PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL
);

CREATE TABLE role_assignments (
    id UUID PRIMARY KEY,
    principal_id UUID NOT NULL REFERENCES principals(id),
    role_id UUID NOT NULL REFERENCES roles(id),
    project_id UUID REFERENCES projects(id),
    UNIQUE NULLS NOT DISTINCT (principal_id, role_id, project_id)
);

CREATE TABLE principal_groups (
    id UUID PRIMARY KEY,
    principal_id UUID NOT NULL REFERENCES principals(id),
    group_name TEXT NOT NULL,
    source_type TEXT NOT NULL,
    UNIQUE (principal_id, group_name, source_type)
);

CREATE TABLE connectors (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    source_type TEXT NOT NULL,
    deployment TEXT,
    base_url TEXT,
    keyring_item TEXT,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (project_id, name)
);

CREATE TABLE sync_runs (
    id UUID PRIMARY KEY,
    connector_id UUID NOT NULL REFERENCES connectors(id),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status TEXT NOT NULL,
    records_seen INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE sync_cursors (
    connector_id UUID PRIMARY KEY REFERENCES connectors(id),
    cursor_value JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_success_at TIMESTAMPTZ,
    last_attempt_at TIMESTAMPTZ,
    status TEXT NOT NULL
);

CREATE TABLE repositories (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    mirror_path TEXT NOT NULL,
    default_branch TEXT,
    UNIQUE (project_id, name)
);

CREATE TABLE evidence (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    source_type TEXT NOT NULL,
    uri TEXT NOT NULL,
    revision TEXT,
    content_hash TEXT NOT NULL,
    captured_at TIMESTAMPTZ NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    acl_resource_type TEXT NOT NULL,
    acl_resource_id TEXT NOT NULL,
    title TEXT,
    redacted_excerpt TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE NULLS NOT DISTINCT (source_type, uri, revision, content_hash)
);

CREATE TABLE engineering_events (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    project_id UUID NOT NULL REFERENCES projects(id),
    source_type TEXT NOT NULL,
    event_type TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    event_timestamp TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor TEXT,
    title TEXT,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_revision TEXT,
    content_hash TEXT NOT NULL,
    fingerprint TEXT NOT NULL UNIQUE,
    evidence_id UUID NOT NULL REFERENCES evidence(id),
    acl_resource_type TEXT NOT NULL,
    acl_resource_id TEXT NOT NULL,
    UNIQUE NULLS NOT DISTINCT (
        source_type, resource_id, source_revision, event_type, content_hash
    )
);

CREATE INDEX idx_event_timestamp ON engineering_events (event_timestamp);
CREATE INDEX idx_event_type ON engineering_events (event_type);
CREATE INDEX idx_event_attributes ON engineering_events USING GIN (attributes);
CREATE INDEX idx_event_acl ON engineering_events (acl_resource_type, acl_resource_id);

CREATE TABLE jira_issues (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id),
    issue_key TEXT NOT NULL UNIQUE,
    summary TEXT NOT NULL,
    status TEXT,
    issue_type TEXT,
    updated_at TIMESTAMPTZ,
    evidence_id UUID REFERENCES evidence(id),
    acl_resource_type TEXT NOT NULL,
    acl_resource_id TEXT NOT NULL
);

CREATE TABLE confluence_pages (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id),
    page_id TEXT NOT NULL UNIQUE,
    space_key TEXT NOT NULL,
    title TEXT NOT NULL,
    version INTEGER,
    updated_at TIMESTAMPTZ,
    acl_resource_type TEXT NOT NULL,
    acl_resource_id TEXT NOT NULL
);

CREATE TABLE document_revisions (
    id UUID PRIMARY KEY,
    page_id UUID NOT NULL REFERENCES confluence_pages(id),
    version INTEGER NOT NULL,
    revised_at TIMESTAMPTZ,
    evidence_id UUID NOT NULL REFERENCES evidence(id),
    UNIQUE (page_id, version)
);

CREATE TABLE configurations (
    id UUID PRIMARY KEY,
    repository_id UUID NOT NULL REFERENCES repositories(id),
    file_path TEXT NOT NULL,
    key_path TEXT NOT NULL,
    value_hash TEXT,
    previous_value_hash TEXT,
    change_type TEXT NOT NULL,
    sensitive BOOLEAN NOT NULL DEFAULT FALSE,
    source_revision TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    UNIQUE (repository_id, file_path, key_path, source_revision)
);

CREATE TABLE analysis_runs (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id),
    module TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status TEXT NOT NULL,
    model_provider TEXT NOT NULL,
    model_name TEXT NOT NULL
);

CREATE TABLE findings (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    project_id UUID NOT NULL REFERENCES projects(id),
    fingerprint TEXT NOT NULL UNIQUE,
    finding_type TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    severity TEXT NOT NULL,
    confidence NUMERIC(6,2) NOT NULL,
    impact_score NUMERIC(6,2),
    risk_score NUMERIC(6,2),
    status TEXT NOT NULL DEFAULT 'open',
    evidence_class TEXT NOT NULL,
    policy_rationale TEXT,
    first_observed_at TIMESTAMPTZ NOT NULL,
    last_observed_at TIMESTAMPTZ NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    acl_resource_type TEXT NOT NULL,
    acl_resource_id TEXT NOT NULL,
    CONSTRAINT findings_evidence_class_chk CHECK (evidence_class IN ('verified', 'inference'))
);

CREATE TABLE finding_observations (
    id UUID PRIMARY KEY,
    finding_id UUID NOT NULL REFERENCES findings(id),
    analysis_run_id UUID NOT NULL REFERENCES analysis_runs(id),
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    confidence NUMERIC(6,2) NOT NULL,
    impact_score NUMERIC(6,2),
    risk_score NUMERIC(6,2),
    severity TEXT NOT NULL,
    description TEXT NOT NULL,
    evidence_class TEXT NOT NULL,
    UNIQUE (finding_id, analysis_run_id),
    CONSTRAINT observation_evidence_class_chk CHECK (evidence_class IN ('verified', 'inference'))
);

CREATE TABLE finding_evidence (
    finding_id UUID NOT NULL REFERENCES findings(id),
    evidence_id UUID NOT NULL REFERENCES evidence(id),
    contribution NUMERIC(6,2) NOT NULL DEFAULT 1,
    citation_status TEXT NOT NULL DEFAULT 'verified',
    PRIMARY KEY (finding_id, evidence_id)
);

CREATE TABLE access_entries (
    id UUID PRIMARY KEY,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    principal_id UUID REFERENCES principals(id),
    group_name TEXT,
    permission TEXT NOT NULL DEFAULT 'read',
    source_type TEXT NOT NULL,
    synced_at TIMESTAMPTZ NOT NULL,
    UNIQUE NULLS NOT DISTINCT (resource_type, resource_id, principal_id, group_name, permission)
);

CREATE INDEX idx_access_resource ON access_entries (resource_type, resource_id);

CREATE TABLE audit_log (
    id BIGSERIAL PRIMARY KEY,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    principal_id UUID,
    action TEXT NOT NULL,
    resource_type TEXT,
    resource_id TEXT,
    detail JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX idx_audit_occurred ON audit_log (occurred_at);

CREATE TABLE reports (
    id UUID PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id),
    analysis_run_id UUID REFERENCES analysis_runs(id),
    report_type TEXT NOT NULL,
    requested_by UUID REFERENCES principals(id),
    access_scope JSONB NOT NULL,
    window_start TIMESTAMPTZ NOT NULL,
    window_end TIMESTAMPTZ NOT NULL,
    content JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE report_findings (
    report_id UUID NOT NULL REFERENCES reports(id),
    finding_id UUID NOT NULL REFERENCES findings(id),
    PRIMARY KEY (report_id, finding_id)
);

CREATE TABLE graph_nodes (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    kind TEXT NOT NULL,
    natural_key TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    acl_resource_type TEXT NOT NULL,
    acl_resource_id TEXT NOT NULL,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE graph_edges (
    id UUID PRIMARY KEY,
    src_id UUID NOT NULL REFERENCES graph_nodes(id),
    dst_id UUID NOT NULL REFERENCES graph_nodes(id),
    kind TEXT NOT NULL,
    provenance TEXT NOT NULL,
    confidence NUMERIC(6,2) NOT NULL,
    source_revision TEXT,
    valid_from TIMESTAMPTZ NOT NULL,
    valid_to TIMESTAMPTZ,
    evidence_id UUID REFERENCES evidence(id),
    CONSTRAINT graph_provenance_chk CHECK (provenance IN ('observed', 'documented', 'inferred'))
);

CREATE UNIQUE INDEX uq_graph_edge_current
    ON graph_edges (src_id, dst_id, kind)
    WHERE valid_to IS NULL;

CREATE TABLE embeddings (
    id UUID PRIMARY KEY,
    evidence_id UUID NOT NULL REFERENCES evidence(id),
    collection TEXT NOT NULL,
    embedding vector(384) NOT NULL,
    content_hash TEXT NOT NULL,
    acl_resource_type TEXT NOT NULL,
    acl_resource_id TEXT NOT NULL,
    UNIQUE (evidence_id, collection)
);

CREATE OR REPLACE FUNCTION engineering_pulse_reject_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'append-only table % cannot be modified', TG_TABLE_NAME;
END;
$$;

CREATE TRIGGER evidence_append_only
    BEFORE UPDATE OR DELETE ON evidence
    FOR EACH ROW EXECUTE FUNCTION engineering_pulse_reject_mutation();

CREATE TRIGGER audit_log_append_only
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION engineering_pulse_reject_mutation();

INSERT INTO roles (id, name, description) VALUES
    ('00000000-0000-4000-8000-000000000001', 'administrator',
     'Configure sources and run synchronization. Does not grant data visibility.'),
    ('00000000-0000-4000-8000-000000000002', 'engineering_lead',
     'Generate reports and read data the principal is allowed to see.'),
    ('00000000-0000-4000-8000-000000000003', 'architect',
     'Generate reports and read data the principal is allowed to see.'),
    ('00000000-0000-4000-8000-000000000004', 'developer',
     'Generate reports and read data the principal is allowed to see.'),
    ('00000000-0000-4000-8000-000000000005', 'auditor',
     'Read the audit log and data the principal is allowed to see.')
ON CONFLICT (name) DO NOTHING;
"""


def upgrade() -> None:
    op.execute(SCHEMA)


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS embeddings, graph_edges, graph_nodes, report_findings, reports,
            audit_log, access_entries, finding_evidence, finding_observations, findings,
            analysis_runs, configurations, document_revisions, confluence_pages, jira_issues,
            engineering_events, evidence, repositories, sync_cursors, sync_runs, connectors,
            principal_groups, role_assignments, roles, principals, projects, organizations
            CASCADE;
        DROP FUNCTION IF EXISTS engineering_pulse_reject_mutation();
        """
    )
