"""Roles are capabilities. They do not grant visibility.

Visibility is decided only by access_entries at query time.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from engineering_pulse.models import Principal, Role, RoleAssignment

CAPABILITIES: dict[str, frozenset[str]] = {
    "administrator": frozenset({"source:manage", "sync:run", "report:generate", "data:read", "audit:read"}),
    "engineering_lead": frozenset({"report:generate", "data:read"}),
    "architect": frozenset({"report:generate", "data:read"}),
    "developer": frozenset({"report:generate", "data:read"}),
    "auditor": frozenset({"report:generate", "data:read", "audit:read"}),
}


class AuthorizationError(PermissionError):
    pass


def principal_by_external_id(session: Session, external_id: str) -> Principal | None:
    return session.scalar(select(Principal).where(Principal.external_id == external_id))


def capabilities_for(session: Session, principal_id: UUID) -> set[str]:
    rows = session.execute(
        select(Role.name)
        .join(RoleAssignment, RoleAssignment.role_id == Role.id)
        .where(RoleAssignment.principal_id == principal_id)
    ).all()
    granted: set[str] = set()
    for (name,) in rows:
        granted.update(CAPABILITIES.get(name, frozenset()))
    return granted


def require_capability(session: Session, principal: Principal, capability: str) -> None:
    if capability not in capabilities_for(session, principal.id):
        raise AuthorizationError(f"missing capability {capability}")
