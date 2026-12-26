"""Redact secrets, refuse the canary, and record a hash before every send."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from engineering_pulse.security.audit import write_audit
from engineering_pulse.security.redactor import redact_text
from engineering_pulse.util import sha256_text

# Built-in tripwire. Fixture names are test config via PULSE_RESTRICTED_MARKERS.
BUILTIN_MARKERS = ("EPCANARY-",)


class RemoteLLMDisabled(RuntimeError):
    """A cloud provider was selected without PULSE_ALLOW_REMOTE_LLM=true."""


class ProviderPayloadError(RuntimeError):
    """The outgoing payload still contains a tripwire marker."""


def configured_markers() -> tuple[str, ...]:
    extra = os.environ.get("PULSE_RESTRICTED_MARKERS", "")
    found: list[str] = list(BUILTIN_MARKERS)
    seen = {item.lower() for item in found}
    for part in extra.split(","):
        marker = part.strip()
        if marker and marker.lower() not in seen:
            found.append(marker)
            seen.add(marker.lower())
    return tuple(found)


def _walk_text(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        parts: list[str] = []
        for key, item in value.items():
            parts.append(str(key))
            parts.extend(_walk_text(item))
        return parts
    if isinstance(value, list | tuple):
        collected: list[str] = []
        for item in value:
            collected.extend(_walk_text(item))
        return collected
    return []


def marker_hit(value: Any, markers: tuple[str, ...] | None = None) -> str | None:
    needles = tuple(marker.lower() for marker in (markers or configured_markers()))
    for text in _walk_text(value):
        folded = text.lower()
        for marker in needles:
            if marker in folded:
                return marker
    return None


def assert_payload_clean(value: Any, markers: tuple[str, ...] | None = None) -> None:
    hit = marker_hit(value, markers)
    if hit is not None:
        raise ProviderPayloadError(f"refusing to send restricted marker {hit}")


def sanitize_value(value: Any) -> Any:
    """Redact secrets. Marker hits are refused later, not rewritten."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(key): sanitize_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    return value


def record_provider_call(
    *,
    provider: str,
    model_name: str,
    payload_text: str,
    principal_id: UUID | None,
    session: Any | None,
    scopes_sent_in_full: list[str] | None = None,
    audit: Callable[..., None] | None = None,
) -> str:
    """Write provider, model, time, requester, payload hash, and full scopes. Not the payload."""
    digest = sha256_text(payload_text)
    detail = {
        "provider": provider,
        "model": model_name,
        "timestamp": datetime.now(UTC).isoformat(),
        "requester": str(principal_id) if principal_id is not None else None,
        "payload_sha256": digest,
        "scopes_sent_in_full": list(scopes_sent_in_full or []),
    }
    writer = audit or write_audit
    writer(
        principal_id=principal_id,
        action="llm_call",
        resource_type="llm",
        resource_id=provider,
        detail=detail,
        session=session,
    )
    return digest


class GuardedModel:
    """Check the exact payload, audit it, then send those same bytes."""

    def __init__(
        self,
        inner: Any,
        *,
        remote: bool,
        allow_remote: bool,
        principal_id: UUID | None = None,
        session: Any | None = None,
        audit: Callable[..., None] | None = None,
    ) -> None:
        self.inner = inner
        self.provider = str(inner.provider)
        self.model_name = str(inner.model_name)
        self.remote = remote
        self.allow_remote = allow_remote
        self.principal_id = principal_id
        self.session = session
        self.audit = audit
        self.last_payload: Any = None
        self.scopes_sent_in_full: list[str] = []

    def brief(self, facts: dict[str, Any]) -> str:
        if self.remote and not self.allow_remote:
            raise RemoteLLMDisabled(
                f"{self.provider} needs PULSE_ALLOW_REMOTE_LLM=true before prompts leave this machine."
            )
        safe = sanitize_value(facts)
        if not isinstance(safe, dict):
            safe = {"facts": safe}
        assert_payload_clean(safe)
        payload = self.inner.build_payload(safe)
        payload_text = payload.decode("utf-8") if isinstance(payload, bytes) else str(payload)
        assert_payload_clean(payload_text)
        self.last_payload = payload
        record_provider_call(
            provider=self.provider,
            model_name=self.model_name,
            payload_text=payload_text,
            principal_id=self.principal_id,
            session=self.session,
            scopes_sent_in_full=list(self.scopes_sent_in_full),
            audit=self.audit,
        )
        return str(self.inner.send(payload))

    def embed(self, text: str) -> list[float]:
        if self.remote and not self.allow_remote:
            raise RemoteLLMDisabled(
                f"{self.provider} embeddings are remote. Keep PULSE_EMBED_PROVIDER=ollama or set the opt-in flag."
            )
        embed = getattr(self.inner, "embed", None)
        if embed is None:
            raise RemoteLLMDisabled(f"{self.provider} does not provide embeddings")
        cleaned = str(sanitize_value(text))
        assert_payload_clean(cleaned)
        return list(embed(cleaned))
