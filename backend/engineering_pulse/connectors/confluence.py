"""Confluence Cloud and Data Center adapters.

Cloud mounts the REST API under /wiki. Data Center mounts it at the site root.
Page restrictions are part of the access list, separate from space-level roles.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from engineering_pulse.connectors.base import AccessGrant, Health
from engineering_pulse.security.readonly import ReadOnlyHttpClient

CLOUD = "cloud"
DATACENTER = "datacenter"
_TAG = re.compile(r"<[^>]+>")


@dataclass
class NormalizedRevision:
    version: int
    revised_at: datetime
    body: str


@dataclass
class NormalizedPage:
    page_id: str
    space_key: str
    title: str
    version: int
    updated_at: datetime
    body: str
    read_groups: list[str] = field(default_factory=list)
    revisions: list[NormalizedRevision] = field(default_factory=list)


def api_root(base_url: str, deployment: str) -> str:
    root = base_url.rstrip("/")
    if deployment == CLOUD:
        if root.endswith("/wiki"):
            return f"{root}/rest/api"
        return f"{root}/wiki/rest/api"
    if deployment == DATACENTER:
        return f"{root}/rest/api"
    raise ValueError(f"unsupported confluence deployment {deployment}")


def html_to_text(value: str) -> str:
    return _TAG.sub(" ", value or "")


def _parse_time(value: str | None, offset_days: float | None) -> datetime:
    if offset_days is not None:
        return datetime.now(UTC) + timedelta(days=float(offset_days))
    if not value:
        return datetime.now(UTC)
    cleaned = value.replace("Z", "+00:00")
    if len(cleaned) >= 5 and cleaned[-5] in "+-" and cleaned[-3] != ":":
        cleaned = f"{cleaned[:-2]}:{cleaned[-2:]}"
    parsed = datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def normalize_page(raw: dict[str, Any]) -> NormalizedPage:
    space = raw.get("space") or {}
    version = raw.get("version") or {}
    body = ((raw.get("body") or {}).get("storage") or {}).get("value") or raw.get("body_text") or ""
    restrictions = raw.get("restrictions") or {}
    read = restrictions.get("read") or {}
    groups = [str(item) for item in read.get("groups") or []]
    updated = _parse_time(version.get("when") or raw.get("updated"), raw.get("updated_offset_days"))
    revisions = [
        NormalizedRevision(
            version=int(item.get("number") or item.get("version") or 0),
            revised_at=_parse_time(item.get("when"), item.get("offset_days")),
            body=html_to_text(str(item.get("body") or "")),
        )
        for item in raw.get("history_versions") or []
    ]
    current_version = int(version.get("number") or raw.get("version_number") or 1)
    current = NormalizedPage(
        page_id=str(raw.get("id")),
        space_key=str(space.get("key") or raw.get("space_key") or ""),
        title=str(raw.get("title") or ""),
        version=current_version,
        updated_at=updated,
        body=html_to_text(str(body)),
        read_groups=groups,
        revisions=revisions,
    )
    if not any(item.version == current_version for item in current.revisions):
        current.revisions.append(
            NormalizedRevision(version=current_version, revised_at=updated, body=current.body)
        )
    return current


class ConfluenceClient:
    def __init__(
        self,
        *,
        base_url: str,
        deployment: str,
        token_provider: Any,
        transport: Any = None,
    ) -> None:
        self.base_url = base_url
        self.deployment = deployment
        self._http = ReadOnlyHttpClient(token_provider=token_provider, transport=transport)

    def close(self) -> None:
        self._http.close()

    def _root(self) -> str:
        return api_root(self.base_url, self.deployment)

    def list_pages(self, space_key: str) -> list[NormalizedPage]:
        pages: list[NormalizedPage] = []
        start = 0
        for _ in range(50):
            url = (
                f"{self._root()}/content?spaceKey={space_key}"
                f"&expand=body.storage,version,space,restrictions.read.restrictions.group"
                f"&limit=25&start={start}"
            )
            response = self._http.request("GET", url)
            response.raise_for_status()
            payload = response.json()
            results = payload.get("results") or []
            for raw in results:
                page = normalize_page(raw)
                page.revisions.extend(self._history(page.page_id))
                page.read_groups = page.read_groups or self._read_groups(page.page_id)
                pages.append(page)
            size = int((payload.get("size") if payload.get("size") is not None else len(results)) or 0)
            start += size
            if start >= int(payload.get("total") or start) or size == 0:
                break
        return pages

    def _history(self, page_id: str) -> list[NormalizedRevision]:
        url = f"{self._root()}/content/{page_id}/version?limit=50"
        response = self._http.request("GET", url)
        if response.status_code == 404:
            return []
        response.raise_for_status()
        revisions: list[NormalizedRevision] = []
        for item in response.json().get("results") or []:
            revisions.append(
                NormalizedRevision(
                    version=int(item.get("number") or 0),
                    revised_at=_parse_time(item.get("when"), None),
                    body="",
                )
            )
        return revisions

    def _read_groups(self, page_id: str) -> list[str]:
        url = f"{self._root()}/content/{page_id}/restriction/byOperation/read"
        response = self._http.request("GET", url)
        if response.status_code == 404:
            return []
        response.raise_for_status()
        groups = []
        for restriction in response.json().get("restrictions", {}).get("group", {}).get("results", []):
            name = restriction.get("name")
            if name:
                groups.append(str(name))
        return groups

    def health_check(self) -> Health:
        response = self._http.request("GET", f"{self._root()}/space?limit=1")
        if response.status_code == 200:
            return Health(True, "confluence reachable")
        return Health(False, f"confluence status {response.status_code}")


def grants_for_page(page: NormalizedPage) -> list[AccessGrant]:
    grants: list[AccessGrant] = []
    for group in page.read_groups:
        grants.append(
            AccessGrant(
                resource_type="confluence_page",
                resource_id=page.page_id,
                group_name=f"confluence:{page.space_key}:{group}",
                principal_external_id=None,
                source_type="confluence",
                members=[],
            )
        )
    return grants
