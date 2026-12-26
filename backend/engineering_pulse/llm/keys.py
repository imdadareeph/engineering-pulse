"""API keys from the environment or the OS keychain. Never from a config file."""

from __future__ import annotations

import os

from engineering_pulse.security.keychain import get_secret

_ENV_AND_ITEM = {
    "anthropic": ("PULSE_ANTHROPIC_API_KEY", "anthropic-api-key"),
    "openai": ("PULSE_OPENAI_API_KEY", "openai-api-key"),
    "gemini": ("PULSE_GEMINI_API_KEY", "gemini-api-key"),
    "openai_compatible": ("PULSE_OPENAI_COMPATIBLE_API_KEY", "openai-compatible-api-key"),
}


class MissingAPIKey(RuntimeError):
    """No key in the environment or the keychain for this provider."""


def resolve_api_key(provider: str) -> str:
    """Env is an explicit fallback. The value is not logged."""
    env_name, item = _ENV_AND_ITEM[provider]
    value = os.environ.get(env_name) or get_secret(item) or ""
    if not value:
        raise MissingAPIKey(f"missing API key for {provider}")
    return value
