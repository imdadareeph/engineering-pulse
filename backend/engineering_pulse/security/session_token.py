"""Local session tokens.

The API never trusts a caller-supplied principal name. A bearer token is
created on this machine, stored in the OS keychain and in a 0600 file, and
resolved to a principal only on the server.
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from engineering_pulse.security.keychain import get_secret, set_secret
from engineering_pulse.settings import Settings, get_settings

_STORE_NAME = "session-tokens.json"
_KEY_PREFIX = "session-token:"


class SessionTokenError(RuntimeError):
    pass


def _store_path(settings: Settings | None = None) -> Path:
    current = settings or get_settings()
    return current.data_dir / _STORE_NAME


def _read_store(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {"by_token": {}, "by_principal": {}}
    payload = json.loads(path.read_text(encoding="utf-8"))
    by_token = {str(key): str(value) for key, value in (payload.get("by_token") or {}).items()}
    by_principal = {str(key): str(value) for key, value in (payload.get("by_principal") or {}).items()}
    return {"by_token": by_token, "by_principal": by_principal}


def _write_store(path: Path, payload: dict[str, dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    descriptor = os.open(path, flags, 0o600)
    os.chmod(path, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
        handle.write("\n")
    if path.stat().st_mode & 0o077:
        raise SessionTokenError("session token file is readable by other users")


def issue_session_token(external_id: str, *, settings: Settings | None = None) -> str:
    """Return the token bound to this principal, creating it on first use."""
    if not external_id or "/" in external_id or "\n" in external_id:
        raise SessionTokenError("invalid principal id")
    path = _store_path(settings)
    store = _read_store(path)
    existing = store["by_principal"].get(external_id)
    if existing:
        set_secret(f"{_KEY_PREFIX}{external_id}", existing)
        return existing
    token = secrets.token_urlsafe(32)
    store["by_principal"][external_id] = token
    store["by_token"][token] = external_id
    _write_store(path, store)
    set_secret(f"{_KEY_PREFIX}{external_id}", token)
    return token


def resolve_session_token(token: str, *, settings: Settings | None = None) -> str | None:
    """Map a bearer token to a principal. Unknown tokens map to nothing."""
    if not token:
        return None
    store = _read_store(_store_path(settings))
    return store["by_token"].get(token)


def token_for_principal(external_id: str, *, settings: Settings | None = None) -> str | None:
    stored = get_secret(f"{_KEY_PREFIX}{external_id}")
    if stored:
        return stored
    store = _read_store(_store_path(settings))
    return store["by_principal"].get(external_id)
