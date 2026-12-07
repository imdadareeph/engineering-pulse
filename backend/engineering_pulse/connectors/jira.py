"""Jira Cloud and Data Center adapters.

Both deployments normalize to the same issue records. The HTTP client refuses
every write. Search is the only POST, and only on the documented read paths.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from engineering_pulse.connectors.base import AccessGrant, Health
from engineering_pulse.security.readonly import ReadOnlyHttpClient

CLOUD = "cloud"
DATACENTER = "datacenter"


@dataclass
class NormalizedIssue:
    key: str
    issue_id: str
    summary: str
    description: str
    status: str
    issue_type: str
    project_key: str
    updated_at: datetime
    security_groups: list[str] = field(default_factory=list)
    changelog: list[dict[str, Any]] = field(default_factory=list)


def deployment_prefix(deployment: str) -> str:
    if deployment == CLOUD:
        return "/rest/api/3"
    if deployment == DATACENTER:
        return "/rest/api/2"
    raise ValueError(f"unsupported jira deployment {deployment}")


def search_request(
    deployment: str,
    base_url: str,
    jql: str,
    *,
    page_token: str | None,
    start_at: int,
) -> tuple[str, str, dict[str, Any]]:
    prefix = deployment_prefix(deployment)
    root = base_url.rstrip("/")
    if deployment == CLOUD:
        body: dict[str, Any] = {
            "jql": jql,
            "maxResults": 50,
            "fields": ["summary", "description", "status", "issuetype", "project", "updated", "security"],
        }
        if page_token:
            body["nextPageToken"] = page_token
        return "POST", f"{root}{prefix}/search/jql", body
    fields = "summary,description,status,issuetype,project,updated,security"
    params = f"jql={jql}&maxResults=50&startAt={start_at}&fields={fields}"
    return "GET", f"{root}{prefix}/search?{params}", {}


def adf_to_text(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return " ".join(part for part in (adf_to_text(item) for item in node) if part)
    if isinstance(node, dict):
        parts: list[str] = []
        if node.get("type") == "text":
            parts.append(str(node.get("text") or ""))
        content = node.get("content")
        if content:
            parts.append(adf_to_text(content))
        return " ".join(part for part in parts if part)
    return ""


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
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def normalize_issue(raw: dict[str, Any]) -> NormalizedIssue:
    fields = raw.get("fields") or {}
    project = fields.get("project") or {}
    status = fields.get("status") or {}
    issue_type = fields.get("issuetype") or {}
    security = fields.get("security") or {}
    groups = [str(item) for item in security.get("groups") or []]
    description = adf_to_text(fields.get("description"))
    updated = _parse_time(fields.get("updated"), fields.get("updated_offset_days"))
    return NormalizedIssue(
        key=str(raw.get("key")),
        issue_id=str(raw.get("id") or raw.get("key")),
        summary=str(fields.get("summary") or ""),
        description=description,
        status=str(status.get("name") or ""),
        issue_type=str(issue_type.get("name") or ""),
        project_key=str(project.get("key") or raw.get("key", "").split("-")[0]),
        updated_at=updated,
        security_groups=groups,
        changelog=list((raw.get("changelog") or {}).get("histories") or []),
    )


def normalize_search_payload(payload: dict[str, Any]) -> list[NormalizedIssue]:
    return [normalize_issue(issue) for issue in payload.get("issues") or []]


def next_page(payload: dict[str, Any], deployment: str, start_at: int) -> tuple[str | None, int, bool]:
    if deployment == CLOUD:
        token = payload.get("nextPageToken")
        is_last = bool(payload.get("isLast", token is None))
        return (str(token) if token else None), start_at, is_last
    total = int(payload.get("total") or 0)
    fetched = start_at + len(payload.get("issues") or [])
    return None, fetched, fetched >= total


class JiraClient:
    """Live client. Tests pass an httpx transport and fixture mode never constructs one."""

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

    def search(self, jql: str) -> list[NormalizedIssue]:
        issues: list[NormalizedIssue] = []
        token: str | None = None
        start_at = 0
        for _ in range(50):
            method, url, body = search_request(
                self.deployment, self.base_url, jql, page_token=token, start_at=start_at
            )
            kwargs: dict[str, Any] = {"json": body} if method == "POST" else {}
            response = self._http.request(method, url, **kwargs)
            response.raise_for_status()
            payload = response.json()
            issues.extend(normalize_search_payload(payload))
            token, start_at, done = next_page(payload, self.deployment, start_at)
            if done:
                break
        return issues

    def project_roles(self, project_key: str) -> list[AccessGrant]:
        prefix = deployment_prefix(self.deployment)
        url = f"{self.base_url.rstrip('/')}{prefix}/project/{project_key}/role"
        response = self._http.request("GET", url)
        response.raise_for_status()
        grants: list[AccessGrant] = []
        for role_name, role_url in response.json().items():
            detail = self._http.request("GET", str(role_url))
            detail.raise_for_status()
            body = detail.json()
            members = [
                str(actor.get("name") or actor.get("displayName"))
                for actor in body.get("actors") or []
                if actor.get("name") or actor.get("displayName")
            ]
            grants.append(
                AccessGrant(
                    resource_type="jira_project",
                    resource_id=project_key,
                    group_name=f"jira:{project_key}:{role_name}",
                    principal_external_id=None,
                    source_type="jira",
                    members=members,
                )
            )
        return grants

    def health_check(self) -> Health:
        prefix = deployment_prefix(self.deployment)
        url = f"{self.base_url.rstrip('/')}{prefix}/myself"
        response = self._http.request("GET", url)
        if response.status_code == 200:
            return Health(True, "jira reachable")
        return Health(False, f"jira status {response.status_code}")
