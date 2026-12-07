"""Shared fixtures. The keychain is in-memory so tests never touch the OS keychain."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

os.environ.setdefault("PULSE_LLM_PROVIDER", "stub")
os.environ.setdefault("PULSE_KEYRING", "memory")
# Test database only. Compose refuses to start without PULSE_DB_PASSWORD.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://pulse:pulse@127.0.0.1:5432/engineering_pulse",
)

from engineering_pulse.db import session_scope, truncate_application_tables  # noqa: E402
from engineering_pulse.demo.run import ensure_roles  # noqa: E402
from engineering_pulse.security.keychain import (  # noqa: E402
    CONFIG_SALT_ITEM,
    configure_keyring,
    get_secret,
    set_secret,
)
from engineering_pulse.settings import REPO_ROOT, get_settings  # noqa: E402

configure_keyring("memory")
if get_secret(CONFIG_SALT_ITEM) is None:
    set_secret(CONFIG_SALT_ITEM, "0123456789abcdef0123456789abcdef")


def _database_available() -> bool:
    try:
        engine = create_engine(get_settings().database_url, pool_pre_ping=True)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Session tokens and other local files stay in the test temp directory."""
    data = tmp_path / "pulse-data"
    data.mkdir()
    monkeypatch.setenv("PULSE_DATA_DIR", str(data))
    return data


@pytest.fixture(scope="session")
def migrated() -> None:
    if not _database_available():
        if os.environ.get("REQUIRE_DB") == "1":
            pytest.fail("PostgreSQL is required but not reachable")
        pytest.skip("PostgreSQL is not available")
    subprocess.check_call([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=REPO_ROOT)


@pytest.fixture
def session(migrated: None) -> Iterator[Session]:
    with session_scope() as setup:
        truncate_application_tables(setup)
        ensure_roles(setup)
    with session_scope() as current:
        yield current
