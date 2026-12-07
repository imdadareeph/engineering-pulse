"""Hosts each provider is allowed to call. Nothing else."""

from __future__ import annotations

from urllib.parse import urlparse

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

PROVIDER_HOSTS: dict[str, frozenset[str]] = {
    "ollama": LOCAL_HOSTS,
    "anthropic": frozenset({"api.anthropic.com"}),
    "openai": frozenset({"api.openai.com"}),
    "gemini": frozenset({"generativelanguage.googleapis.com"}),
    # OpenRouter, xAI, Groq, and local OpenAI-compatible servers (LM Studio, vLLM, llama.cpp).
    "openai_compatible": frozenset(
        {
            "openrouter.ai",
            "api.x.ai",
            "api.groq.com",
            "127.0.0.1",
            "localhost",
            "::1",
        }
    ),
}

REMOTE_PROVIDERS = frozenset({"anthropic", "openai", "gemini", "openai_compatible"})


class HostNotAllowed(RuntimeError):
    """The request URL is not on this provider's host allowlist."""


def host_of(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    return (parsed.hostname or "").lower()


def assert_host_allowed(provider: str, url: str) -> str:
    host = host_of(url)
    allowed = PROVIDER_HOSTS.get(provider)
    if allowed is None or host not in allowed:
        raise HostNotAllowed(f"{provider} refuses host {host or '(missing)'}")
    return host
