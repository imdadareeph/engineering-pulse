"""Query-time access checks.

An edge is visible only when both endpoints are visible, so a link cannot
reveal that a restricted item exists. A report is visible only when the
caller's current grants cover every resource in the report's stored scope.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

_VISIBLE = """
SELECT DISTINCT a.resource_type || ':' || a.resource_id AS resource_key
FROM access_entries a
LEFT JOIN principal_groups g
  ON g.group_name = a.group_name
 AND g.principal_id = :principal_id
WHERE a.permission = 'read'
  AND (a.principal_id = :principal_id OR g.principal_id IS NOT NULL)
"""


def visible_resource_keys(session: Session, principal_id: UUID) -> set[str]:
    rows = session.execute(text(_VISIBLE), {"principal_id": principal_id}).all()
    return {row[0] for row in rows}


def can_see(visible: set[str], resource_type: str, resource_id: str) -> bool:
    return f"{resource_type}:{resource_id}" in visible


def scope_covers(viewer: set[str], report_scope: list[str]) -> bool:
    """True when the viewer can see every resource the report was built from."""
    return set(report_scope).issubset(viewer)


def acl_exists_sql(type_column: str, id_column: str) -> str:
    return f"""
    EXISTS (
        SELECT 1
        FROM access_entries a
        LEFT JOIN principal_groups g
          ON g.group_name = a.group_name
         AND g.principal_id = :principal_id
        WHERE a.permission = 'read'
          AND a.resource_type = {type_column}
          AND a.resource_id = {id_column}
          AND (a.principal_id = :principal_id OR g.principal_id IS NOT NULL)
    )
    """
