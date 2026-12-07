"""Small pure helpers shared by ingestion, scoring, and the API."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

WINDOW_DAYS = {
    "24h": 1,
    "7d": 7,
    "15d": 15,
    "30d": 30,
    "90d": 90,
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> UUID:
    return uuid4()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hmac_sha256(value: str, salt: str) -> str:
    return hmac.new(salt.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def event_fingerprint(
    source_type: str,
    resource_id: str,
    source_revision: str | None,
    event_type: str,
    content_hash: str,
) -> str:
    """Stable identity that still distinguishes events when source_revision is NULL.

    A bare UNIQUE (..., source_revision, ...) collapses every NULL revision into one
    row on databases that treat NULLs as distinct, and on Postgres 15+ NULLS NOT
    DISTINCT it would collapse them the other way. Folding content_hash into the
    NULL revision slot keeps both behaviors correct. The column is also protected
    by UNIQUE NULLS NOT DISTINCT including content_hash.
    """
    revision = source_revision if source_revision else f"\0null:{content_hash}"
    raw = "\n".join([source_type, resource_id, event_type, revision, content_hash])
    return sha256_text(raw)


def finding_fingerprint(finding_type: str, natural_key: str) -> str:
    return sha256_text(f"{finding_type}\n{natural_key}")


def resolve_window(
    *,
    now: datetime | None = None,
    days: int | None = None,
    window: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> tuple[datetime, datetime, str]:
    current = now or utcnow()
    if start is not None or end is not None:
        if start is None or end is None:
            raise ValueError("custom windows need both start and end")
        if start >= end:
            raise ValueError("window start must be before end")
        return start, end, "custom"
    if window is not None:
        if window not in WINDOW_DAYS:
            raise ValueError(f"unsupported window {window}")
        chosen = WINDOW_DAYS[window]
        label = window
    else:
        chosen = 30 if days is None else days
        if chosen <= 0:
            raise ValueError("days must be positive")
        label = f"{chosen}d" if chosen != 1 else "24h"
    return current - timedelta(days=chosen), current, label


def previous_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    length = end - start
    return start - length, start
