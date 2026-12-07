"""OS keychain access. Tokens and the config-hash salt never go in config files."""

from __future__ import annotations

import secrets

import keyring
from keyring.backend import KeyringBackend

SERVICE = "engineering-pulse"
CONFIG_SALT_ITEM = "config-value-salt"


class MemoryKeyring(KeyringBackend):
    """Process-local keychain for tests and hosts without a keyring daemon."""

    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self._store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self._store.pop((service, username), None)


_memory: MemoryKeyring | None = None


def configure_keyring(backend: str = "auto") -> None:
    global _memory
    if backend != "memory":
        return
    if _memory is None:
        _memory = MemoryKeyring()
    keyring.set_keyring(_memory)


def get_secret(item: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, item)
    except Exception as exc:  # keyring backends fail in different ways
        raise RuntimeError(
            f"Could not read '{item}' from the OS keychain (service {SERVICE})."
        ) from exc


def set_secret(item: str, secret: str) -> None:
    keyring.set_password(SERVICE, item, secret)


def require_secret(item: str) -> str:
    secret = get_secret(item)
    if not secret:
        raise RuntimeError(
            f"Missing keychain item '{item}' in service '{SERVICE}'. "
            "Store the read-only source token with the OS keychain; do not put it in a config file."
        )
    return secret


DB_PASSWORD_ITEM = "db-password"


def get_or_create_db_password() -> str:
    """Database password from the keychain. Created once. Never a hardcoded default."""
    existing = get_secret(DB_PASSWORD_ITEM)
    if existing:
        return existing
    generated = secrets.token_urlsafe(24)
    set_secret(DB_PASSWORD_ITEM, generated)
    return generated


def get_config_salt() -> str:
    """Salt for config value hashes. Created once and stored in the keychain."""
    existing = get_secret(CONFIG_SALT_ITEM)
    if existing:
        return existing
    generated = secrets.token_hex(32)
    set_secret(CONFIG_SALT_ITEM, generated)
    return generated
