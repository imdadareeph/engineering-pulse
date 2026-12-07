"""MCP adapter over local stdio.

Tools are list, read, and search only. This process does not open a network port.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import select, text

from engineering_pulse.db import session_scope
from engineering_pulse.models import EngineeringEvent, Finding, Report
from engineering_pulse.security.acl import acl_exists_sql, scope_covers
from engineering_pulse.security.authz import AuthorizationError, principal_by_external_id, require_capability
from engineering_pulse.security.keychain import configure_keyring
from engineering_pulse.security.logging import install_redacting_logs
from engineering_pulse.security.projection import (
    load_caller_scope,
    load_finding_evidence,
    project_finding_view,
    project_report_content,
)
from engineering_pulse.security.session_token import resolve_session_token
from engineering_pulse.settings import get_settings

TOOLS: list[dict[str, str]] = [
    {"name": "list_events", "description": "List engineering events visible to the caller."},
    {"name": "read_event", "description": "Read one engineering event by id."},
    {"name": "search_events", "description": "Search visible event titles and resource ids."},
    {"name": "list_findings", "description": "List findings visible to the caller."},
    {"name": "list_reports", "description": "List change radar reports the caller may see."},
    {"name": "read_report", "description": "Read one report by id when the caller's access covers its scope."},
]
TOOL_NAMES = {tool["name"] for tool in TOOLS}


def handle(message: dict[str, Any]) -> dict[str, Any]:
    method = message.get("method")
    request_id = message.get("id")
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}},
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = message.get("params") or {}
        name = str(params.get("name"))
        if name not in TOOL_NAMES:
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "tool not available"}}
        try:
            result = _call(name, params.get("arguments") or {})
        except (AuthorizationError, PermissionError, KeyError, ValueError) as exc:
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": exc.__class__.__name__}}
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"content": [{"type": "text", "text": json.dumps(result, default=str)}]},
        }
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "method not found"}}


def _call(name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    external_id = resolve_session_token(os.environ.get("PULSE_SESSION_TOKEN", ""))
    if external_id is None:
        raise PermissionError("session token required")
    with session_scope() as session:
        principal = principal_by_external_id(session, external_id)
        if principal is None:
            raise PermissionError("unknown principal")
        require_capability(session, principal, "data:read")
        scope = load_caller_scope(session, principal.id)
        visible = scope["visible"]
        if name == "list_events":
            acl = acl_exists_sql("engineering_events.acl_resource_type", "engineering_events.acl_resource_id")
            rows = session.execute(
                text(
                    f"""
                    SELECT id::text AS id, event_type, resource_id, title, event_timestamp
                    FROM engineering_events
                    WHERE {acl}
                    ORDER BY event_timestamp DESC
                    LIMIT :limit
                    """
                ),
                {"principal_id": principal.id, "limit": int(arguments.get("limit") or 50)},
            ).mappings()
            return {"events": [dict(row) for row in rows]}
        if name == "read_event":
            event = session.get(EngineeringEvent, UUID(str(arguments["id"])))
            if event is None or f"{event.acl_resource_type}:{event.acl_resource_id}" not in visible:
                return {"event": None}
            return {
                "event": {
                    "id": str(event.id),
                    "event_type": event.event_type,
                    "resource_id": event.resource_id,
                    "title": event.title,
                    "attributes": event.attributes,
                }
            }
        if name == "search_events":
            acl = acl_exists_sql("e.acl_resource_type", "e.acl_resource_id")
            rows = session.execute(
                text(
                    f"""
                    SELECT id::text AS id, event_type, resource_id, title
                    FROM engineering_events e
                    WHERE {acl}
                      AND (
                        coalesce(title, '') ILIKE :query
                        OR resource_id ILIKE :query
                      )
                    ORDER BY event_timestamp DESC
                    LIMIT 50
                    """
                ),
                {"principal_id": principal.id, "query": f"%{arguments.get('query') or ''}%"},
            ).mappings()
            return {"events": [dict(row) for row in rows]}
        if name == "list_findings":
            visible_findings = [
                finding
                for finding in session.scalars(select(Finding)).all()
                if f"{finding.acl_resource_type}:{finding.acl_resource_id}" in visible
            ]
            evidence = load_finding_evidence(session, [finding.id for finding in visible_findings])
            findings = []
            for finding in visible_findings:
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
                findings.append(
                    {
                        "id": str(finding.id),
                        "finding_type": finding.finding_type,
                        "title": view["title"],
                        "description": view["description"],
                        "metadata": view["metadata"],
                        "severity": finding.severity,
                        "evidence_class": finding.evidence_class,
                    }
                )
            return {"findings": findings}
        if name == "list_reports":
            reports = []
            for stored in session.scalars(select(Report)).all():
                if scope_covers(visible, list(stored.access_scope)):
                    reports.append({"id": str(stored.id), "report_type": stored.report_type})
            return {"reports": reports}
        loaded = session.get(Report, UUID(str(arguments["id"])))
        if loaded is None or not scope_covers(visible, list(loaded.access_scope)):
            return {"report": None}
        return {
            "report": project_report_content(
                dict(loaded.content),
                visible,
                visible_jira=scope["jira"],
                visible_pages=scope["pages"],
            )
        }


def main() -> None:
    install_redacting_logs()
    configure_keyring(get_settings().keyring_backend)
    for line in sys.stdin:
        if not line.strip():
            continue
        response = handle(json.loads(line))
        sys.stdout.write(json.dumps(response, default=str) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
