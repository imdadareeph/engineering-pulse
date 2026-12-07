"""Vector store interface. Qdrant stays behind this interface for a possible v2."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from sqlalchemy.orm import Session


class VectorStore(Protocol):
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
    ) -> None: ...

    def search(
        self,
        session: Session,
        principal_id: UUID,
        collection: str,
        embedding: list[float],
        limit: int = 5,
    ) -> list[dict[str, object]]: ...


class QdrantVectorStore:
    def __init__(self) -> None:
        raise NotImplementedError(
            "Qdrant is reserved for a possible v2. Milestone 1 uses PgVectorStore."
        )
