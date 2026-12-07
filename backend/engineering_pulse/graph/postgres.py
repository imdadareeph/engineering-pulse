"""PostgreSQL graph: temporal edges and ACL-filtered recursive walks."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from engineering_pulse.models import GraphEdge, GraphNode
from engineering_pulse.security.acl import acl_exists_sql
from engineering_pulse.util import new_id, utcnow


class PostgresGraphStore:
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
    ) -> UUID:
        existing = session.scalar(select(GraphNode).where(GraphNode.natural_key == natural_key))
        if existing is not None:
            return existing.id
        node = GraphNode(
            id=new_id(),
            organization_id=organization_id,
            kind=kind,
            natural_key=natural_key,
            label=label,
            acl_resource_type=acl_resource_type,
            acl_resource_id=acl_resource_id,
            attributes=attributes or {},
        )
        session.add(node)
        session.flush()
        return node.id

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
    ) -> UUID:
        existing = session.scalar(
            select(GraphEdge).where(
                GraphEdge.src_id == src_id,
                GraphEdge.dst_id == dst_id,
                GraphEdge.kind == kind,
                GraphEdge.valid_to.is_(None),
            )
        )
        if existing is not None:
            return existing.id
        edge = GraphEdge(
            id=new_id(),
            src_id=src_id,
            dst_id=dst_id,
            kind=kind,
            provenance=provenance,
            confidence=confidence,
            source_revision=source_revision,
            valid_from=utcnow(),
            valid_to=None,
            evidence_id=evidence_id,
        )
        session.add(edge)
        session.flush()
        return edge.id

    def list_edges(self, session: Session, principal_id: UUID) -> list[dict[str, Any]]:
        src_acl = acl_exists_sql("s.acl_resource_type", "s.acl_resource_id")
        dst_acl = acl_exists_sql("d.acl_resource_type", "d.acl_resource_id")
        rows = session.execute(
            text(
                f"""
                SELECT e.kind, e.provenance, e.confidence::float,
                       s.natural_key AS src_key, s.label AS src_label,
                       d.natural_key AS dst_key, d.label AS dst_label
                FROM graph_edges e
                JOIN graph_nodes s ON s.id = e.src_id
                JOIN graph_nodes d ON d.id = e.dst_id
                WHERE e.valid_to IS NULL
                  AND {src_acl}
                  AND {dst_acl}
                ORDER BY s.natural_key, d.natural_key, e.kind
                """
            ),
            {"principal_id": principal_id},
        ).mappings()
        return [dict(row) for row in rows]

    def traverse(
        self,
        session: Session,
        principal_id: UUID,
        start_key: str,
        *,
        max_depth: int = 4,
    ) -> list[dict[str, Any]]:
        node_acl = acl_exists_sql("n.acl_resource_type", "n.acl_resource_id")
        next_acl = acl_exists_sql("n2.acl_resource_type", "n2.acl_resource_id")
        rows = session.execute(
            text(
                f"""
                WITH RECURSIVE walk AS (
                    SELECT n.id, n.natural_key, n.label, n.kind, 0 AS depth
                    FROM graph_nodes n
                    WHERE n.natural_key = :start_key
                      AND {node_acl}
                    UNION ALL
                    SELECT n2.id, n2.natural_key, n2.label, n2.kind, w.depth + 1
                    FROM walk w
                    JOIN graph_edges e
                      ON e.valid_to IS NULL
                     AND (e.src_id = w.id OR e.dst_id = w.id)
                    JOIN graph_nodes n2
                      ON n2.id = CASE WHEN e.src_id = w.id THEN e.dst_id ELSE e.src_id END
                    WHERE w.depth < :max_depth
                      AND {next_acl}
                )
                SELECT DISTINCT natural_key, label, kind, depth
                FROM walk
                ORDER BY depth, natural_key
                """
            ),
            {"principal_id": principal_id, "start_key": start_key, "max_depth": max_depth},
        ).mappings()
        return [dict(row) for row in rows]
