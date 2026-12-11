"""Hosts each provider is allowed to call. Nothing else."""

from __future__ import annotations

from urllib.parse import urlparse

import httpx

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Host to the only ports that host may be called on.
# None means any port, and is only used for loopback.
PROVIDER_PORTS: dict[str, dict[str, frozenset[int] | None]] = {
    "ollama": {
        "127.0.0.1": frozenset({11434}),
        "localhost": frozenset({11434}),
        "::1": frozenset({11434}),
    },
    "anthropic": {"api.anthropic.com": frozenset({443})},
    "openai": {"api.openai.com": frozenset({443})},
    "gemini": {"generativelanguage.googleapis.com": frozenset({443})},
    "openai_compatible": {
        "openrouter.ai": frozenset({443}),
        "api.x.ai": frozenset({443}),
        "api.groq.com": frozenset({443}),
        "127.0.0.1": None,
        "localhost": None,
        "::1": None,
    },
}

# claude_cli runs locally, but the binary sends the prompt to Anthropic.
REMOTE_PROVIDERS = frozenset({"anthropic", "openai", "gemini", "openai_compatible", "claude_cli"})


class HostNotAllowed(RuntimeError):
    """The request URL is not on this provider's host allowlist."""


def host_of(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    return (parsed.hostname or "").lower()


def _effective_port(url: str) -> int | None:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if parsed.port is not None:
        return int(parsed.port)
    if parsed.scheme == "https":
        return 443
    if parsed.scheme == "http":
        return 80
    return None


def assert_host_allowed(provider: str, url: str) -> str:
    """Refuse a non-allowlisted host, cleartext to a remote host, or a port other than the pinned one."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.hostname or "").lower()
    scheme = (parsed.scheme or "").lower()
    ports = PROVIDER_PORTS.get(provider)
    if ports is None or host not in ports:
        raise HostNotAllowed(f"{provider} refuses host {host or '(missing)'}")
    allowed = ports[host]
    if scheme not in {"http", "https"}:
        raise HostNotAllowed(f"{provider} refuses scheme {scheme or '(missing)'} for {host}")
    if scheme != "https" and host not in LOCAL_HOSTS:
        raise HostNotAllowed(f"{provider} refuses non-https host {host}")
    port = _effective_port(url)
    if allowed is not None and port not in allowed:
        raise HostNotAllowed(f"{provider} refuses port {port} for {host}")
    return host


def refuse_redirect(provider: str, response: httpx.Response) -> None:
    """A 3xx is not followed."""
    if response.is_redirect:
        raise HostNotAllowed(f"{provider} refuses to follow a redirect")
