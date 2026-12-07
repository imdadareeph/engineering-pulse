"""Runtime settings. Source tokens are not settings; they live in the keychain."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PULSE_",
        env_file=".env",
        extra="ignore",
    )

    database_url: str = Field(
        default="postgresql+psycopg://pulse:pulse@localhost:5432/engineering_pulse",
    )
    data_dir: Path = Field(default=REPO_ROOT / "data")
    llm_provider: str = "stub"
    llm_model: str = "Qwen4-35B-A3B"
    ollama_base_url: str = "http://127.0.0.1:11434"
    sync_interval_minutes: int = 60
    acl_resync_hours: int = 6
    api_host: str = "127.0.0.1"
    api_port: int = 8080
    enable_scheduler: bool = False
    graph_backend: str = "postgres"
    vector_backend: str = "pgvector"
    keyring_backend: str = "auto"
    embedding_dimensions: int = 384


def get_settings() -> Settings:
    settings = Settings()
    # Accept DATABASE_URL as an alias so CI service containers stay conventional.
    database_url = os.environ.get("DATABASE_URL")
    if database_url and "PULSE_DATABASE_URL" not in os.environ:
        settings = settings.model_copy(update={"database_url": database_url})
    return settings
