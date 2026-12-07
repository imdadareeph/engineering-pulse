"""Redact and scope every prompt, and record a hash of what was sent."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from engineering_pulse.security.audit import write_audit
from engineering_pulse.security.redactor import redact_text
from engineering_pulse.util import canonical_json, sha256_text

RESTRICTED_MARKERS = ("svc-vault", "SEC-7", "ENG-7777", "EPCANARY-")


class RemoteLLMDisabled(RuntimeError):
    """A cloud provider was selected without PULSE_ALLOW_REMOTE_LLM=true."""


class ProviderPayloadError(RuntimeError):
    """The outgoing payload still contains restricted text."""


def sanitize_value(value: Any) -> Any:
    """Redact secrets and restricted markers without changing the JSON shape."""
    if isinstance(value, str):
        cleaned = redact_text(value)
        for marker in RESTRICTED_MARKERS:
            cleaned = cleaned.replace(marker, "[REDACTED:restricted]")
        return cleaned
    if isinstance(value, dict):
        return {str(key): sanitize_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    return value


def assert_payload_clean(payload_text: str) -> None:
    for marker in RESTRICTED_MARKERS:
        if marker in payload_text:
            raise ProviderPayloadError(f"refusing to send restricted marker {marker}")


def record_provider_call(
    *,
    provider: str,
    model_name: str,
    payload_text: str,
    principal_id: UUID | None,
    session: Any | None,
    audit: Callable[..., None] | None = None,
) -> str:
    """Write provider, model, time, requester and the payload hash. Not the payload."""
    digest = sha256_text(payload_text)
    detail = {
        "provider": provider,
        "model": model_name,
        "timestamp": datetime.now(UTC).isoformat(),
        "requester": str(principal_id) if principal_id is not None else None,
        "payload_sha256": digest,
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
    """Sanitize facts, refuse a closed remote provider, then audit the exact payload."""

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

    def brief(self, facts: dict[str, Any]) -> str:
        if self.remote and not self.allow_remote:
            raise RemoteLLMDisabled(
                f"{self.provider} needs PULSE_ALLOW_REMOTE_LLM=true before prompts leave this machine."
            )
        safe = sanitize_value(facts)
        if not isinstance(safe, dict):
            safe = {"facts": safe}
        result = self.inner.brief(safe)
        payload = getattr(self.inner, "last_payload", safe)
        payload_text = payload if isinstance(payload, str) else canonical_json(payload)
        assert_payload_clean(payload_text)
        self.last_payload = payload
        if self.remote or self.provider == "claude_cli":
            record_provider_call(
                provider=self.provider,
                model_name=self.model_name,
                payload_text=payload_text,
                principal_id=self.principal_id,
                session=self.session,
                audit=self.audit,
            )
        return str(result)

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
