"""Append-only audit log of queries and reports.

Writes use their own transaction so a later rollback cannot drop the record.
Detail payloads are redacted and must not carry source excerpts.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from engineering_pulse.db import session_scope
from engineering_pulse.models import AuditLog
from engineering_pulse.security.redactor import redact_text
from engineering_pulse.settings import Settings, get_settings
from engineering_pulse.util import canonical_json


def write_audit(
    *,
    principal_id: UUID | None,
    action: str,
    resource_type: str | None = None,
    resource_id: str | None = None,
    detail: dict[str, Any] | None = None,
    settings: Settings | None = None,
    session: Session | None = None,
) -> None:
    safe_detail = _redact_detail(detail or {})
    if session is not None:
        _insert(session, principal_id, action, resource_type, resource_id, safe_detail)
        session.flush()
        return
    with session_scope(settings or get_settings()) as owned:
        _insert(owned, principal_id, action, resource_type, resource_id, safe_detail)


def _insert(
    session: Session,
    principal_id: UUID | None,
    action: str,
    resource_type: str | None,
    resource_id: str | None,
    detail: dict[str, Any],
) -> None:
    session.add(
        AuditLog(
            principal_id=principal_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=detail,
        )
    )


def _redact_detail(detail: dict[str, Any]) -> dict[str, Any]:
    rendered = redact_text(canonical_json(detail))
    # Keep the structure when redaction did not need to change it.
    if rendered == canonical_json(detail):
        return detail
    return {"redacted": True}
