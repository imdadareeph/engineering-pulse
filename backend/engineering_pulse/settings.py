"""Runtime settings. Source tokens are not settings; they live in the keychain."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PULSE_",
        env_file=".env",
        extra="ignore",
    )

    database_url: str = Field(default="")
    data_dir: Path = Field(default=REPO_ROOT / "data")
    llm_provider: str = "stub"
    llm_model: str = "Qwen4-35B-A3B"
    llm_base_url: str = ""
    ollama_base_url: str = "http://127.0.0.1:11434"
    allow_remote_llm: bool = False
    claude_model: str = ""
    # Comma-separated scope ids that may leave in full when a remote provider is on.
    remote_restricted_detail_scopes: str = ""
    # Extra tripwire markers. EPCANARY- is always included.
    restricted_markers: str = ""
    embed_provider: str = "ollama"
    embed_model: str = "nomic-embed-text"
    sync_interval_minutes: int = 60
    acl_resync_hours: int = 6
    api_host: str = "127.0.0.1"
    api_port: int = 8080
    enable_scheduler: bool = False
    graph_backend: str = "postgres"
    vector_backend: str = "pgvector"
    keyring_backend: str = "auto"
    embedding_dimensions: int = 384


def _database_url_from_secret() -> str:
    password = os.environ.get("PULSE_DB_PASSWORD")
    if not password:
        from engineering_pulse.security.keychain import get_secret

        password = get_secret("db-password")
    if not password:
        raise RuntimeError(
            "Database password is missing. Set PULSE_DB_PASSWORD or store keychain item db-password. "
            "Refusing to fall back to a hardcoded password."
        )
    user = os.environ.get("PULSE_DB_USER", "pulse")
    host = os.environ.get("PULSE_DB_HOST", "127.0.0.1")
    port = os.environ.get("PULSE_DB_PORT", "5432")
    name = os.environ.get("PULSE_DB_NAME", "engineering_pulse")
    return f"postgresql+psycopg://{quote(user)}:{quote(password)}@{host}:{port}/{name}"


def get_settings() -> Settings:
    from engineering_pulse.security.keychain import configure_keyring

    configure_keyring(os.environ.get("PULSE_KEYRING", "auto"))
    settings = Settings()
    # DATABASE_URL wins so CI can point at the service container without a keychain password.
    database_url = os.environ.get("DATABASE_URL") or settings.database_url
    if not database_url:
        database_url = _database_url_from_secret()
    if database_url != settings.database_url:
        settings = settings.model_copy(update={"database_url": database_url})
    return settings
