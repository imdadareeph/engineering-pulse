"""FastAPI application. Every data read is filtered by the caller's access list."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from engineering_pulse.analyzers.change_radar import generate_change_radar
from engineering_pulse.analyzers.drift import generate_drift
from engineering_pulse.db import session_scope
from engineering_pulse.demo.run import ingest_demo
from engineering_pulse.llm.ollama import build_model
from engineering_pulse.llm.registry import base_url_for, model_for_provider
from engineering_pulse.models import Connector, Finding, Report, Repository, SyncRun
from engineering_pulse.security.acl import acl_exists_sql, scope_covers, visible_resource_keys
from engineering_pulse.security.audit import write_audit
from engineering_pulse.security.authz import (
    AuthorizationError,
    principal_by_external_id,
    require_capability,
)
from engineering_pulse.security.keychain import configure_keyring
from engineering_pulse.security.logging import install_redacting_logs
from engineering_pulse.security.projection import (
    load_caller_scope,
    load_finding_evidence,
    project_finding_view,
    project_report_content,
)
from engineering_pulse.security.redactor import secret_hits
from engineering_pulse.security.session_token import resolve_session_token
from engineering_pulse.settings import get_settings
from engineering_pulse.util import resolve_window

install_redacting_logs()
configure_keyring(get_settings().keyring_backend)

app = FastAPI(title="Engineering Pulse", version="0.1.0")
_bearer = HTTPBearer(auto_error=False)


def get_session() -> Iterator[Session]:
    with session_scope() as session:
        yield session


def get_principal(
    session: Session = Depends(get_session),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    x_pulse_principal: str | None = Header(default=None),
) -> Any:
    """The bearer token selects the principal. A header cannot change that."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(status_code=401, detail="bearer token required")
    external_id = resolve_session_token(credentials.credentials)
    if external_id is None:
        raise HTTPException(status_code=401, detail="invalid session token")
    if x_pulse_principal and x_pulse_principal != external_id:
        raise HTTPException(status_code=403, detail="principal header does not match the session")
    principal = principal_by_external_id(session, external_id)
    if principal is None:
        raise HTTPException(status_code=401, detail="unknown principal")
    return principal


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    source_type: str
    deployment: str | None = None
    base_url: str | None = None
    keyring_item: str | None = None

    def reject_embedded_secrets(self) -> None:
        for value in (self.base_url, self.keyring_item, self.name):
            if value and secret_hits(value):
                raise ValueError("source registration must not contain secret material")


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_type: str = "change_radar"
    days: int | None = None
    window: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    repository: str | None = None
    finding_type: str | None = None
    modules: list[str] = Field(default_factory=list)


@app.get("/health")
@app.get("/api/v1/health")
def health(session: Session = Depends(get_session)) -> dict[str, Any]:
    session.execute(text("SELECT 1"))
    settings = get_settings()
    return {
        "status": "ok",
        "database": "ok",
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model,
    }


@app.get("/api/v1/about")
def about(session: Session = Depends(get_session), principal: Any = Depends(get_principal)) -> dict[str, Any]:
    """Read-only model settings. No API keys and no session token."""
    require_any(session, principal, "data:read")
    from engineering_pulse.llm.registry import public_llm_status

    status = public_llm_status(get_settings())
    write_audit(
        principal_id=principal.id,
        action="query",
        resource_type="about",
        detail={"provider": status["llm_provider"]},
    )
    return status


@app.get("/api/v1/sources")
def list_sources(
    session: Session = Depends(get_session),
    principal: Any = Depends(get_principal),
) -> dict[str, Any]:
    require_any(session, principal, "data:read")
    rows = session.scalars(select(Connector)).all()
    write_audit(principal_id=principal.id, action="query", resource_type="sources", detail={"count": len(rows)})
    return {
        "sources": [
            {
                "id": str(row.id),
                "name": row.name,
                "source_type": row.source_type,
                "deployment": row.deployment,
                "base_url": row.base_url,
                "keyring_item": row.keyring_item,
            }
            for row in rows
        ]
    }


@app.post("/api/v1/sources", status_code=201)
def create_source(
    body: SourceIn,
    session: Session = Depends(get_session),
    principal: Any = Depends(get_principal),
) -> dict[str, str]:
    try:
        body.reject_embedded_secrets()
        require_capability(session, principal, "source:manage")
    except (AuthorizationError, ValueError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    from engineering_pulse.models import Project
    from engineering_pulse.util import new_id

    project = session.scalar(select(Project).limit(1))
    if project is None:
        raise HTTPException(status_code=409, detail="ingest a project before registering sources")
    row = Connector(
        id=new_id(),
        project_id=project.id,
        name=body.name,
        source_type=body.source_type,
        deployment=body.deployment,
        base_url=body.base_url,
        keyring_item=body.keyring_item,
        config={"mode": "registered"},
    )
    session.add(row)
    session.flush()
    write_audit(principal_id=principal.id, action="source_register", resource_type="connector", resource_id=str(row.id))
    return {"id": str(row.id)}


@app.post("/api/v1/sync")
def sync_now(session: Session = Depends(get_session), principal: Any = Depends(get_principal)) -> dict[str, Any]:
    try:
        require_capability(session, principal, "sync:run")
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    result = ingest_demo(session)
    write_audit(
        principal_id=principal.id,
        action="sync",
        resource_type="sync",
        detail={"correlations": result["correlations"]},
    )
    return result


@app.get("/api/v1/sync/runs")
def sync_runs(session: Session = Depends(get_session), principal: Any = Depends(get_principal)) -> dict[str, Any]:
    require_any(session, principal, "data:read")
    rows = session.scalars(select(SyncRun).order_by(SyncRun.started_at.desc())).all()
    write_audit(principal_id=principal.id, action="query", resource_type="sync_runs", detail={"count": len(rows)})
    return {
        "runs": [
            {
                "id": str(row.id),
                "connector_id": str(row.connector_id),
                "status": row.status,
                "records_seen": row.records_seen,
                "error": row.error,
            }
            for row in rows
        ]
    }


@app.get("/api/v1/repositories")
def repositories(session: Session = Depends(get_session), principal: Any = Depends(get_principal)) -> dict[str, Any]:
    require_any(session, principal, "data:read")
    visible = visible_resource_keys(session, principal.id)
    rows = [
        {"name": row.name, "default_branch": row.default_branch}
        for row in session.scalars(select(Repository)).all()
        if f"repository:{row.name}" in visible
    ]
    write_audit(principal_id=principal.id, action="query", resource_type="repositories", detail={"count": len(rows)})
    return {"repositories": rows}


@app.get("/api/v1/events")
def events(
    session: Session = Depends(get_session),
    principal: Any = Depends(get_principal),
    window: str | None = None,
    days: int | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    require_any(session, principal, "data:read")
    start, end, label = resolve_window(days=days, window=window)
    acl = acl_exists_sql("e.acl_resource_type", "e.acl_resource_id")
    query = f"%{q}%" if q else "%"
    rows = session.execute(
        text(
            f"""
            SELECT id::text AS id, event_type, resource_id, title, event_timestamp, attributes
            FROM engineering_events e
            WHERE e.event_timestamp >= :start AND e.event_timestamp < :end
              AND {acl}
              AND (CAST(:q AS text) = '%' OR coalesce(title, '') ILIKE :q OR resource_id ILIKE :q)
            ORDER BY event_timestamp DESC
            LIMIT 200
            """
        ),
        {"principal_id": principal.id, "start": start, "end": end, "q": query},
    ).mappings()
    payload = [dict(row) for row in rows]
    write_audit(
        principal_id=principal.id,
        action="query",
        resource_type="events",
        detail={"count": len(payload), "window": label},
    )
    return {"window": label, "events": payload}


@app.get("/api/v1/findings")
def findings(session: Session = Depends(get_session), principal: Any = Depends(get_principal)) -> dict[str, Any]:
    require_any(session, principal, "data:read")
    scope = load_caller_scope(session, principal.id)
    visible = scope["visible"]
    stored = [
        finding
        for finding in session.scalars(select(Finding).where(Finding.status == "open")).all()
        if f"{finding.acl_resource_type}:{finding.acl_resource_id}" in visible
    ]
    evidence = load_finding_evidence(session, [finding.id for finding in stored])
    rows = []
    for finding in stored:
        view = project_finding_view(
            {
                "finding_type": finding.finding_type,
                "title": finding.title,
                "description": finding.description,
                "repository": finding.acl_resource_id,
                "metadata": finding.metadata_json,
                "evidence": evidence.get(finding.id, []),
            },
            visible,
            visible_jira=scope["jira"],
            visible_pages=scope["pages"],
        )
        if view is None:
            continue
        rows.append(
            {
                "id": str(finding.id),
                "finding_type": finding.finding_type,
                "title": view["title"],
                "description": view["description"],
                "metadata": view["metadata"],
                "repository": finding.acl_resource_id,
                "severity": finding.severity,
                "confidence": float(finding.confidence),
                "evidence_class": finding.evidence_class,
                "policy_rationale": finding.policy_rationale,
            }
        )
    write_audit(principal_id=principal.id, action="query", resource_type="findings", detail={"count": len(rows)})
    return {"findings": rows}


@app.get("/api/v1/reports")
def reports(
    session: Session = Depends(get_session),
    principal: Any = Depends(get_principal),
    report_type: str | None = None,
) -> dict[str, Any]:
    require_any(session, principal, "data:read")
    scope = load_caller_scope(session, principal.id)
    visible = scope["visible"]
    visible_reports = []
    for report in session.scalars(select(Report).order_by(Report.created_at.desc())).all():
        if report_type and report.report_type != report_type:
            continue
        if not scope_covers(visible, list(report.access_scope)):
            continue
        projected = project_report_content(
            dict(report.content or {}),
            visible,
            visible_jira=scope["jira"],
            visible_pages=scope["pages"],
        )
        visible_reports.append(
            {
                "id": str(report.id),
                "report_type": report.report_type,
                "created_at": report.created_at.isoformat(),
                "summary": projected.get("summary"),
                "findings": projected.get("findings") or [],
            }
        )
    write_audit(
        principal_id=principal.id,
        action="query",
        resource_type="reports",
        detail={"count": len(visible_reports)},
    )
    return {"reports": visible_reports}


@app.get("/api/v1/reports/{report_id}")
def read_report(
    report_id: UUID,
    session: Session = Depends(get_session),
    principal: Any = Depends(get_principal),
) -> dict[str, Any]:
    require_any(session, principal, "data:read")
    report = session.get(Report, report_id)
    visible = visible_resource_keys(session, principal.id)
    if report is None or not scope_covers(visible, list(report.access_scope)):
        write_audit(
            principal_id=principal.id,
            action="report_read_denied",
            resource_type="report",
            resource_id=str(report_id),
            detail={},
        )
        raise HTTPException(status_code=404, detail="report not found")
    write_audit(principal_id=principal.id, action="report_read", resource_type="report", resource_id=str(report.id))
    scope = load_caller_scope(session, principal.id)
    return project_report_content(
        dict(report.content),
        scope["visible"],
        visible_jira=scope["jira"],
        visible_pages=scope["pages"],
    )


@app.post("/api/v1/reports/generate")
def generate_report(
    body: ReportRequest,
    session: Session = Depends(get_session),
    principal: Any = Depends(get_principal),
) -> dict[str, Any]:
    try:
        require_capability(session, principal, "report:generate")
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if body.report_type not in {"change_radar", "drift"}:
        raise HTTPException(status_code=400, detail="report_type must be change_radar or drift")
    unsupported = [module for module in body.modules if module not in {"changes", "change_radar", "drift"}]
    try:
        start, end, label = resolve_window(days=body.days, window=body.window, start=body.start, end=body.end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from engineering_pulse.models import Project

    project = session.scalar(select(Project).limit(1))
    if project is None:
        raise HTTPException(status_code=409, detail="no project ingested")
    repository = body.repository or None
    finding_type = body.finding_type or None
    if body.report_type == "drift":
        report = generate_drift(
            session,
            principal_id=principal.id,
            principal_external_id=principal.external_id,
            organization_id=project.organization_id,
            project_id=project.id,
            start=start,
            end=end,
            label=label,
            repository=repository,
            finding_type=finding_type,
        )
    else:
        settings = get_settings()
        base_url = base_url_for(settings.llm_provider, settings)
        model = build_model(
            settings.llm_provider,
            model_for_provider(settings.llm_provider, settings),
            base_url,
            allow_remote=settings.allow_remote_llm,
            principal_id=principal.id,
            session=session,
        )
        report = generate_change_radar(
            session,
            principal_id=principal.id,
            principal_external_id=principal.external_id,
            organization_id=project.organization_id,
            project_id=project.id,
            start=start,
            end=end,
            label=label,
            model=model,
            repository=repository,
            finding_type=finding_type,
        )
    scope = load_caller_scope(session, principal.id)
    report = project_report_content(
        dict(report),
        scope["visible"],
        visible_jira=scope["jira"],
        visible_pages=scope["pages"],
    )
    if unsupported:
        report = dict(report)
        report["modules_not_available"] = unsupported
    return report


@app.get("/api/v1/audit")
def audit(session: Session = Depends(get_session), principal: Any = Depends(get_principal)) -> dict[str, Any]:
    try:
        require_capability(session, principal, "audit:read")
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    from engineering_pulse.models import AuditLog

    rows = session.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(100)).all()
    return {
        "audit": [
            {
                "id": row.id,
                "action": row.action,
                "resource_type": row.resource_type,
                "resource_id": row.resource_id,
                "occurred_at": row.occurred_at.isoformat() if row.occurred_at else None,
            }
            for row in rows
        ]
    }


def require_any(session: Session, principal: Any, capability: str) -> None:
    try:
        require_capability(session, principal, capability)
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
