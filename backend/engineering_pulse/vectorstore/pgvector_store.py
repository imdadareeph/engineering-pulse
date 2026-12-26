"""pgvector store. Searches filter on the evidence access list."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from engineering_pulse.security.acl import acl_exists_sql
from engineering_pulse.util import new_id


def _literal(embedding: list[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in embedding) + "]"


class EmbeddingModelMismatch(RuntimeError):
    """A collection already stores vectors from a different model or dimension."""


def identities_conflict(
    existing: list[tuple[str | None, int | None]],
    model: str,
    dimensions: int,
) -> bool:
    for name, dims in existing:
        if name != model or dims != dimensions:
            return True
    return False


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
        embed_model: str = "nomic-embed-text",
        embed_dimensions: int | None = None,
    ) -> None:
        dimensions = embed_dimensions if embed_dimensions is not None else len(embedding)
        rows = session.execute(
            text(
                """
                SELECT DISTINCT embed_model, embed_dimensions
                FROM embeddings
                WHERE collection = :collection
                """
            ),
            {"collection": collection},
        ).all()
        existing = [(None if row[0] is None else str(row[0]), None if row[1] is None else int(row[1])) for row in rows]
        if identities_conflict(existing, embed_model, dimensions):
            raise EmbeddingModelMismatch(
                f"collection {collection} already uses another embedding model or dimension"
            )
        session.execute(
            text(
                """
                INSERT INTO embeddings (
                    id, evidence_id, collection, embedding, content_hash,
                    embed_model, embed_dimensions, acl_resource_type, acl_resource_id
                )
                VALUES (
                    :id, :evidence_id, :collection, CAST(:embedding AS vector), :content_hash,
                    :embed_model, :embed_dimensions, :acl_resource_type, :acl_resource_id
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
                "embed_model": embed_model,
                "embed_dimensions": dimensions,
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
