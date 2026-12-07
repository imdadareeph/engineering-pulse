"""Shared connector interface. Milestone 1 implements git, jira, confluence, and config."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class Health:
    ok: bool
    detail: str


@dataclass
class AccessGrant:
    resource_type: str
    resource_id: str
    group_name: str | None
    principal_external_id: str | None
    source_type: str
    members: list[str] = field(default_factory=list)


class SourceConnector(Protocol):
    name: str
    source_type: str

    def connect(self) -> None:
        """Validate connectivity. Must not mutate the source."""

    def discover(self) -> list[dict[str, Any]]:
        """List repositories, projects, or spaces visible to the token."""

    def fetch_changes(self, cursor: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Return changed records and the next cursor."""

    def get_revision(self, resource_id: str, revision_id: str) -> dict[str, Any]:
        """Return one historical revision."""

    def fetch_access(self) -> list[AccessGrant]:
        """Return the source access list to sync locally."""

    def health_check(self) -> Health:
        """Report connectivity without writing."""
