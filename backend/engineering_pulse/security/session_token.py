"""Local session tokens.

The API never trusts a caller-supplied principal name. A bearer token is
created on this machine. The OS keychain keeps the raw token so it can be
shown again. ``session-tokens.json`` stores only the SHA-256 of the token and
looks the principal up by that hash.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from engineering_pulse.security.keychain import get_secret, set_secret
from engineering_pulse.settings import Settings, get_settings
from engineering_pulse.util import sha256_text

_STORE_NAME = "session-tokens.json"
_KEY_PREFIX = "session-token:"
_HASH = re.compile(r"^[0-9a-f]{64}$")


class SessionTokenError(RuntimeError):
    pass


def _store_path(settings: Settings | None = None) -> Path:
    """Resolve the token file from the process environment on every call.

    A Settings object created at import time must not freeze PULSE_DATA_DIR.
    """
    override = os.environ.get("PULSE_DATA_DIR")
    if override:
        return Path(override) / _STORE_NAME
    if settings is not None:
        return Path(settings.data_dir) / _STORE_NAME
    return Path(get_settings().data_dir) / _STORE_NAME


def _empty() -> dict[str, dict[str, str]]:
    return {"by_hash": {}, "by_principal": {}}


@contextmanager
def _exclusive(path: Path) -> Iterator[None]:
    """Hold an exclusive lock for the read-modify-write of the token file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f".{path.name}.lock")
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.chmod(lock_path, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _read_store(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return _empty()
    payload = json.loads(path.read_text(encoding="utf-8"))
    store = _empty()
    by_hash = payload.get("by_hash") or {}
    by_principal = payload.get("by_principal") or {}
    if isinstance(by_hash, dict):
        store["by_hash"] = {str(key): str(value) for key, value in by_hash.items()}
    if isinstance(by_principal, dict):
        store["by_principal"] = {str(key): str(value) for key, value in by_principal.items()}
    legacy = payload.get("by_token") or {}
    changed = False
    if isinstance(legacy, dict):
        for raw_token, principal in legacy.items():
            _remember(store, str(principal), str(raw_token))
            changed = True
    for principal, value in list(store["by_principal"].items()):
        if not _HASH.fullmatch(value):
            _remember(store, principal, value)
            changed = True
    for digest, principal in list(store["by_hash"].items()):
        if not _HASH.fullmatch(digest):
            store["by_hash"].pop(digest, None)
            _remember(store, str(principal), digest)
            changed = True
    if changed:
        _write_store(path, store)
    return {"by_hash": store["by_hash"], "by_principal": store["by_principal"]}


def _remember(store: dict[str, dict[str, str]], principal: str, raw_token: str) -> None:
    """Index a raw token by its hash and keep the raw value in the keychain."""
    digest = sha256_text(raw_token)
    previous = store["by_principal"].get(principal)
    if previous and previous != digest:
        store["by_hash"].pop(previous, None)
    store["by_hash"][digest] = principal
    store["by_principal"][principal] = digest
    set_secret(f"{_KEY_PREFIX}{principal}", raw_token)


def _write_store(path: Path, payload: dict[str, dict[str, str]]) -> None:
    """Replace the token file atomically so a reader never sees a partial write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"by_hash": payload.get("by_hash") or {}, "by_principal": payload.get("by_principal") or {}}
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(body, handle)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    if path.stat().st_mode & 0o077:
        raise SessionTokenError("session token file is readable by other users")


def issue_session_token(external_id: str, *, settings: Settings | None = None) -> str:
    """Return the token bound to this principal, creating it on first use."""
    if not external_id or "/" in external_id or "\n" in external_id:
        raise SessionTokenError("invalid principal id")
    path = _store_path(settings)
    with _exclusive(path):
        store = _read_store(path)
        existing = get_secret(f"{_KEY_PREFIX}{external_id}")
        if existing and store["by_hash"].get(sha256_text(existing)) == external_id:
            return existing
        if existing:
            _remember(store, external_id, existing)
            _write_store(path, store)
            return existing
        token = secrets.token_urlsafe(32)
        _remember(store, external_id, token)
        _write_store(path, store)
        return token


def resolve_session_token(token: str, *, settings: Settings | None = None) -> str | None:
    """Map a bearer token to a principal by the hash stored on disk."""
    if not token:
        return None
    path = _store_path(settings)
    with _exclusive(path):
        store = _read_store(path)
        return store["by_hash"].get(sha256_text(token))


def token_for_principal(external_id: str, *, settings: Settings | None = None) -> str | None:
    stored = get_secret(f"{_KEY_PREFIX}{external_id}")
    if stored:
        return stored
    return None
