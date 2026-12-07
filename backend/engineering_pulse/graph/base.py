"""Graph store interface. Neo4j stays behind this interface for a possible v2."""

from __future__ import annotations

from typing import Any, Protocol
from uuid import UUID

from sqlalchemy.orm import Session


class GraphStore(Protocol):
    def upsert_node(
        self,
        session: Session,
        *,
        organization_id: UUID,
        kind: str,
        natural_key: str,
        label: str,
        acl_resource_type: str,
        acl_resource_id: str,
        attributes: dict[str, Any] | None = None,
    ) -> UUID: ...

    def add_edge(
        self,
        session: Session,
        *,
        src_id: UUID,
        dst_id: UUID,
        kind: str,
        provenance: str,
        confidence: float,
        source_revision: str | None = None,
        evidence_id: UUID | None = None,
    ) -> UUID: ...

    def list_edges(self, session: Session, principal_id: UUID) -> list[dict[str, Any]]: ...

    def traverse(
        self,
        session: Session,
        principal_id: UUID,
        start_key: str,
        *,
        max_depth: int = 4,
    ) -> list[dict[str, Any]]: ...


class Neo4jGraphStore:
    """Reserved for v2. Not constructed by the default runtime."""

    def __init__(self) -> None:
        raise NotImplementedError(
            "Neo4j is reserved for a possible v2. Milestone 1 uses PostgresGraphStore."
        )
