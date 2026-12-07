"""Load the fixture organization and normalize it into the event model."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from engineering_pulse.graph.postgres import PostgresGraphStore
from engineering_pulse.ingestion.correlate import correlate_jira
from engineering_pulse.ingestion.dependencies import record_dependency_inconsistencies
from engineering_pulse.ingestion.git_ingest import ingest_git_repository
from engineering_pulse.ingestion.store import get_or_create_principal, replace_access
from engineering_pulse.ingestion.work_items import ingest_confluence_pages, ingest_jira_issues
from engineering_pulse.models import (
    Connector,
    GraphNode,
    Organization,
    Project,
    Role,
    RoleAssignment,
    SyncCursor,
    SyncRun,
)
from engineering_pulse.security.keychain import get_config_salt
from engineering_pulse.settings import REPO_ROOT, Settings, get_settings
from engineering_pulse.util import new_id, utcnow

ROLE_IDS = {
    "administrator": UUID("00000000-0000-4000-8000-000000000001"),
    "engineering_lead": UUID("00000000-0000-4000-8000-000000000002"),
    "architect": UUID("00000000-0000-4000-8000-000000000003"),
    "developer": UUID("00000000-0000-4000-8000-000000000004"),
    "auditor": UUID("00000000-0000-4000-8000-000000000005"),
}


def ensure_roles(session: Session) -> None:
    descriptions = {
        "administrator": "Configure sources and run synchronization. Does not grant data visibility.",
        "engineering_lead": "Generate reports and read data the principal is allowed to see.",
        "architect": "Generate reports and read data the principal is allowed to see.",
        "developer": "Generate reports and read data the principal is allowed to see.",
        "auditor": "Read the audit log and data the principal is allowed to see.",
    }
    for name, role_id in ROLE_IDS.items():
        if session.get(Role, role_id) is None:
            session.add(Role(id=role_id, name=name, description=descriptions[name]))
    session.flush()


def load_sources(path: Path | None = None) -> dict[str, Any]:
    source = path or (REPO_ROOT / "config" / "sources.yaml")
    loaded = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("sources.yaml must be a mapping")
    return loaded


def _resolve(value: str) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return REPO_ROOT / path


def build_fixture_repository(destination: Path, *, kind: str = "payments") -> None:
    script = REPO_ROOT / "scripts" / "build_fixture_repo.py"
    spec = importlib.util.spec_from_file_location("build_fixture_repo", script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    builder_name = "build_ledger" if kind == "ledger" else "build"
    builder = getattr(module, builder_name)
    builder(destination)


def configured_repositories(sources: dict[str, Any]) -> list[dict[str, Any]]:
    if sources.get("repositories"):
        return list(sources["repositories"])
    return [dict(sources["repository"])]


def _upsert_org(session: Session, slug: str, name: str) -> Organization:
    existing = session.scalar(select(Organization).where(Organization.slug == slug))
    if existing is not None:
        return existing
    org = Organization(id=new_id(), slug=slug, name=name)
    session.add(org)
    session.flush()
    return org


def _upsert_project(session: Session, organization_id: UUID, slug: str, name: str) -> Project:
    existing = session.scalar(
        select(Project).where(Project.organization_id == organization_id, Project.slug == slug)
    )
    if existing is not None:
        return existing
    project = Project(id=new_id(), organization_id=organization_id, slug=slug, name=name)
    session.add(project)
    session.flush()
    return project


def _assign_roles(session: Session, project_id: UUID, people: list[dict[str, str]]) -> None:
    for person in people:
        principal = get_or_create_principal(session, person["external_id"], person.get("display_name"))
        role = session.scalar(select(Role).where(Role.name == person["role"]))
        if role is None:
            raise RuntimeError(f"unknown role {person['role']}")
        existing = session.scalar(
            select(RoleAssignment).where(
                RoleAssignment.principal_id == principal.id,
                RoleAssignment.role_id == role.id,
                RoleAssignment.project_id == project_id,
            )
        )
        if existing is None:
            session.add(
                RoleAssignment(
                    id=new_id(),
                    principal_id=principal.id,
                    role_id=role.id,
                    project_id=project_id,
                )
            )
    session.flush()


def _connector(
    session: Session,
    *,
    project_id: UUID,
    name: str,
    source_type: str,
    deployment: str | None,
    base_url: str | None,
    keyring_item: str | None,
    config: dict[str, Any],
) -> Connector:
    existing = session.scalar(
        select(Connector).where(Connector.project_id == project_id, Connector.name == name)
    )
    if existing is not None:
        return existing
    row = Connector(
        id=new_id(),
        project_id=project_id,
        name=name,
        source_type=source_type,
        deployment=deployment,
        base_url=base_url,
        keyring_item=keyring_item,
        config=config,
    )
    session.add(row)
    session.flush()
    return row


def _finish_sync(session: Session, connector_id: UUID, records: int) -> None:
    now = utcnow()
    session.add(
        SyncRun(
            id=new_id(),
            connector_id=connector_id,
            started_at=now,
            finished_at=now,
            status="succeeded",
            records_seen=records,
            error=None,
        )
    )
    existing = session.get(SyncCursor, connector_id)
    if existing is None:
        session.add(
            SyncCursor(
                connector_id=connector_id,
                cursor_value={"mode": "fixture"},
                last_success_at=now,
                last_attempt_at=now,
                status="succeeded",
            )
        )
    else:
        existing.last_success_at = now
        existing.last_attempt_at = now
        existing.status = "succeeded"
    session.flush()


def link_repository_pages(session: Session, organization_id: UUID, repo_name: str) -> None:
    graph = PostgresGraphStore()
    repo = session.scalar(select(GraphNode).where(GraphNode.natural_key == f"repository:{repo_name}"))
    if repo is None:
        return
    pages = session.scalars(select(GraphNode).where(GraphNode.kind == "confluence_page")).all()
    for page in pages:
        graph.add_edge(
            session,
            src_id=page.id,
            dst_id=repo.id,
            kind="DOCUMENTS",
            provenance="documented",
            confidence=95,
            source_revision=None,
            evidence_id=None,
        )


def git_access_grants(manifest: dict[str, Any], repo_name: str | None = None) -> list[dict[str, Any]]:
    repo = repo_name or str(manifest["repository"])
    overrides = manifest.get("repository_groups") or {}
    allowed: set[str] | None = None
    if repo_name and repo in overrides:
        allowed = {str(item) for item in overrides[repo]}
    grants = []
    for group, spec in (manifest.get("groups") or {}).items():
        if allowed is not None and group not in allowed:
            continue
        grants.append(
            {
                "resource_type": "repository",
                "resource_id": repo,
                "group_name": f"git:{repo}:{group}",
                "members": list(spec.get("members") or []),
                "principal_external_id": None,
            }
        )
    return grants


def jira_role_grants(payload: dict[str, Any], project_key: str) -> list[dict[str, Any]]:
    grants = []
    for role, members in (payload.get("roles") or {}).items():
        grants.append(
            {
                "resource_type": "jira_project",
                "resource_id": project_key,
                "group_name": f"jira:{project_key}:{role}",
                "members": list(members),
                "principal_external_id": None,
            }
        )
    return grants


def ingest_demo(
    session: Session,
    *,
    settings: Settings | None = None,
    data_dir: Path | None = None,
    sources_path: Path | None = None,
) -> dict[str, Any]:
    current = settings or get_settings()
    root = data_dir or current.data_dir
    sources = load_sources(sources_path)
    ensure_roles(session)
    org = _upsert_org(session, sources["organization"]["slug"], sources["organization"]["name"])
    project = _upsert_project(session, org.id, sources["project"]["slug"], sources["project"]["name"])
    _assign_roles(session, project.id, list(sources.get("principals") or []))

    repos = configured_repositories(sources)
    salt = get_config_salt()
    manifest = yaml.safe_load(_resolve(str(sources["git_access_manifest"])).read_text(encoding="utf-8"))
    git_commits = 0
    grants: list[dict[str, Any]] = []
    for repo in repos:
        repo_name = str(repo["name"])
        source_repo = root / "fixture-src" / repo_name
        mirror = root / "mirrors" / f"{repo_name}.git"
        if not (source_repo / ".git").exists():
            build_fixture_repository(source_repo, kind=str(repo.get("kind") or "payments"))
        counts = ingest_git_repository(
            session,
            organization_id=org.id,
            project_id=project.id,
            repo_name=repo_name,
            source=source_repo,
            mirror=mirror,
            data_dir=root,
            jira_prefixes=set(sources.get("jira_project_keys") or []),
            service_tier=str(repo.get("service_tier") or "standard"),
            salt=salt,
        )
        git_commits += int(counts["commits"])
        grants.extend(git_access_grants(manifest, repo_name))
    replace_access(session, source_type="git", grants=grants)
    inconsistencies = record_dependency_inconsistencies(
        session, organization_id=org.id, project_id=project.id
    )
    repo_name = str(repos[0]["name"])
    git_counts = {"commits": git_commits, "inconsistencies": inconsistencies}

    jira_payload = json.loads(_resolve(str(sources["jira_fixture"])).read_text(encoding="utf-8"))
    project_key = (sources.get("jira_project_keys") or ["ENG"])[0]
    jira_counts = ingest_jira_issues(
        session,
        organization_id=org.id,
        project_id=project.id,
        issues=list(jira_payload.get("issues") or []),
        role_grants=jira_role_grants(jira_payload, project_key),
    )
    confluence_payload = json.loads(_resolve(str(sources["confluence_fixture"])).read_text(encoding="utf-8"))
    confluence_counts = ingest_confluence_pages(
        session,
        organization_id=org.id,
        project_id=project.id,
        pages=list(confluence_payload.get("pages") or []),
        membership=dict(confluence_payload.get("membership") or {}),
    )
    links = correlate_jira(session, organization_id=org.id)
    link_repository_pages(session, org.id, repo_name)

    git_connector = _connector(
        session,
        project_id=project.id,
        name="git-payments",
        source_type="git",
        deployment="local",
        base_url=None,
        keyring_item=None,
        config={"mode": "fixture", "repository": repo_name},
    )
    jira_connector = _connector(
        session,
        project_id=project.id,
        name="jira-eng",
        source_type="jira",
        deployment=str(sources["jira"]["deployment"]),
        base_url=str(sources["jira"]["base_url"]),
        keyring_item=str(sources["jira"]["keyring_item"]),
        config={"mode": "fixture"},
    )
    confluence_connector = _connector(
        session,
        project_id=project.id,
        name="confluence-arch",
        source_type="confluence",
        deployment=str(sources["confluence"]["deployment"]),
        base_url=str(sources["confluence"]["base_url"]),
        keyring_item=str(sources["confluence"]["keyring_item"]),
        config={"mode": "fixture"},
    )
    _finish_sync(session, git_connector.id, git_counts["commits"])
    _finish_sync(session, jira_connector.id, jira_counts["issues"])
    _finish_sync(session, confluence_connector.id, confluence_counts["pages"])
    return {
        "organization_id": str(org.id),
        "project_id": str(project.id),
        "git": git_counts,
        "jira": jira_counts,
        "confluence": confluence_counts,
        "correlations": len(links),
    }


def resync_access(session: Session, sources_path: Path | None = None) -> int:
    """Re-read source access lists without copying content again."""
    sources = load_sources(sources_path)
    manifest = yaml.safe_load(_resolve(str(sources["git_access_manifest"])).read_text(encoding="utf-8"))
    jira_payload = json.loads(_resolve(str(sources["jira_fixture"])).read_text(encoding="utf-8"))
    confluence_payload = json.loads(_resolve(str(sources["confluence_fixture"])).read_text(encoding="utf-8"))
    project_key = (sources.get("jira_project_keys") or ["ENG"])[0]
    written = 0
    git_grants: list[dict[str, Any]] = []
    for repo in configured_repositories(sources):
        git_grants.extend(git_access_grants(manifest, str(repo["name"])))
    written += replace_access(session, source_type="git", grants=git_grants)
    jira_grants = jira_role_grants(jira_payload, project_key)
    for issue in jira_payload.get("issues") or []:
        fields = issue.get("fields") or {}
        groups = (fields.get("security") or {}).get("groups") or []
        project = (fields.get("project") or {}).get("key") or project_key
        for group in groups:
            jira_grants.append(
                {
                    "resource_type": "jira_issue",
                    "resource_id": issue["key"],
                    "group_name": f"jira:{project}:{group}",
                    "members": [],
                    "principal_external_id": None,
                }
            )
    written += replace_access(session, source_type="jira", grants=jira_grants)
    from engineering_pulse.connectors.confluence import grants_for_page, normalize_page

    grants = []
    membership = dict(confluence_payload.get("membership") or {})
    for raw in confluence_payload.get("pages") or []:
        page = normalize_page(raw)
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
    written += replace_access(session, source_type="confluence", grants=grants)
    return written
