"""pgvector store. Searches filter on the evidence access list."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from engineering_pulse.security.acl import acl_exists_sql
from engineering_pulse.util import new_id


def _literal(embedding: list[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in embedding) + "]"


class PgVectorStore:
    def upsert(
        self,
        session: Session,
        *,
        evidence_id: UUID,
        collection: str,
        embedding: list[float],
        content_hash: str,
        acl_resource_type: str,
        acl_resource_id: str,
    ) -> None:
        session.execute(
            text(
                """
                INSERT INTO embeddings (
                    id, evidence_id, collection, embedding, content_hash,
                    acl_resource_type, acl_resource_id
                )
                VALUES (
                    :id, :evidence_id, :collection, CAST(:embedding AS vector), :content_hash,
                    :acl_resource_type, :acl_resource_id
                )
                ON CONFLICT (evidence_id, collection) DO NOTHING
                """
            ),
            {
                "id": new_id(),
                "evidence_id": evidence_id,
                "collection": collection,
                "embedding": _literal(embedding),
                "content_hash": content_hash,
                "acl_resource_type": acl_resource_type,
                "acl_resource_id": acl_resource_id,
            },
        )

    def search(
        self,
        session: Session,
        principal_id: UUID,
        collection: str,
        embedding: list[float],
        limit: int = 5,
    ) -> list[dict[str, object]]:
        acl = acl_exists_sql("e.acl_resource_type", "e.acl_resource_id")
        rows = session.execute(
            text(
                f"""
                SELECT e.evidence_id, e.content_hash,
                       (e.embedding <=> CAST(:embedding AS vector)) AS distance
                FROM embeddings e
                WHERE e.collection = :collection
                  AND {acl}
                ORDER BY e.embedding <=> CAST(:embedding AS vector)
                LIMIT :limit
                """
            ),
            {
                "principal_id": principal_id,
                "collection": collection,
                "embedding": _literal(embedding),
                "limit": limit,
            },
        ).mappings()
        return [dict(row) for row in rows]
