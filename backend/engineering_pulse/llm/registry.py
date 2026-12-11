"""Provider registry. stub and ollama stay; cloud providers need an explicit opt-in."""

from __future__ import annotations

import os
from typing import Any
from uuid import UUID

import httpx

from engineering_pulse.llm.allowlist import REMOTE_PROVIDERS, assert_host_allowed
from engineering_pulse.llm.claude_cli import ClaudeCliModel
from engineering_pulse.llm.guard import GuardedModel
from engineering_pulse.llm.ollama import OllamaModel
from engineering_pulse.llm.remote import RemoteChatModel
from engineering_pulse.llm.stub import StubModel


def model_for_provider(provider: str, settings: Any) -> str:
    """Use PULSE_LLM_MODEL. Do not pass the Ollama default name to claude."""
    name = str(settings.llm_model)
    if provider == "claude_cli" and name == "Qwen4-35B-A3B":
        specific = str(getattr(settings, "claude_model", "") or "")
        return specific
    return name


def base_url_for(provider: str, settings: Any) -> str:
    """Official https endpoint for each cloud provider. Only ollama uses the ollama URL."""
    explicit = str(settings.llm_base_url or "").strip()
    if provider == "ollama":
        return explicit or str(settings.ollama_base_url)
    if provider == "anthropic":
        return explicit or DEFAULT_ANTHROPIC
    if provider == "openai":
        return explicit or DEFAULT_OPENAI
    if provider == "gemini":
        return explicit or DEFAULT_GEMINI
    return explicit


def remote_full_scopes(settings: Any) -> list[str]:
    raw = str(getattr(settings, "remote_restricted_detail_scopes", "") or "")
    return [part.strip() for part in raw.split(",") if part.strip()]


def public_llm_status(settings: Any) -> dict[str, Any]:
    """Fields safe to show in the dashboard. Never includes keys or tokens."""
    provider = str(settings.llm_provider)
    remote = provider in REMOTE_PROVIDERS and bool(settings.allow_remote_llm)
    return {
        "llm_provider": provider,
        "llm_model": model_for_provider(provider, settings) or "unset",
        "embed_provider": str(settings.embed_provider),
        "embed_model": str(settings.embed_model),
        "remote_llm_enabled": remote,
        "remote_full_scopes": remote_full_scopes(settings) if remote else [],
    }


DEFAULT_ANTHROPIC = "https://api.anthropic.com"
DEFAULT_OPENAI = "https://api.openai.com"
DEFAULT_GEMINI = "https://generativelanguage.googleapis.com"


def build_model(
    provider: str,
    model_name: str,
    base_url: str,
    *,
    allow_remote: bool = False,
    principal_id: UUID | None = None,
    session: Any | None = None,
    audit: Any | None = None,
    claude_bin: str | None = None,
    timeout: float = 60.0,
    transport: httpx.BaseTransport | None = None,
) -> GuardedModel | StubModel:
    """Select a model. Existing callers that pass stub or ollama keep that behaviour."""
    if provider == "stub":
        return StubModel()
    remote = provider in REMOTE_PROVIDERS
    if remote and not allow_remote:
        from engineering_pulse.llm.guard import RemoteLLMDisabled

        raise RemoteLLMDisabled(
            f"{provider} is a cloud provider. Set PULSE_ALLOW_REMOTE_LLM=true to send prompts off this machine."
        )
    inner: Any
    if provider == "ollama":
        assert_host_allowed("ollama", base_url)
        inner = OllamaModel(model_name=model_name, base_url=base_url, transport=transport)
    elif provider == "claude_cli":
        binary = claude_bin or os.environ.get("PULSE_CLAUDE_BIN") or "claude"
        inner = ClaudeCliModel(model_name=model_name, binary=binary, timeout=timeout)
    elif provider == "anthropic":
        inner = RemoteChatModel(
            provider, model_name, base_url or DEFAULT_ANTHROPIC, timeout=timeout, transport=transport
        )
    elif provider == "openai":
        inner = RemoteChatModel(provider, model_name, base_url or DEFAULT_OPENAI, timeout=timeout, transport=transport)
    elif provider == "gemini":
        inner = RemoteChatModel(provider, model_name, base_url or DEFAULT_GEMINI, timeout=timeout, transport=transport)
    elif provider == "openai_compatible":
        if not base_url:
            raise ValueError("openai_compatible requires PULSE_LLM_BASE_URL")
        inner = RemoteChatModel(provider, model_name, base_url, timeout=timeout, transport=transport)
    else:
        raise ValueError(f"unsupported LLM provider {provider}")
    return GuardedModel(
        inner,
        remote=remote,
        allow_remote=allow_remote,
        principal_id=principal_id,
        session=session,
        audit=audit,
    )
