"""Remote providers receive restricted scopes as counts and severities only.

A scope is restricted when its readers are a proper subset of some other
scope's readers. Ollama and stub keep every identifier.
PULSE_REMOTE_RESTRICTED_DETAIL_SCOPES names restricted scopes that may still
go out in full, and only to callers the ACL already allowed.
"""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def opted_in_scopes() -> set[str]:
    raw = os.environ.get("PULSE_REMOTE_RESTRICTED_DETAIL_SCOPES", "")
    return {part.strip() for part in raw.split(",") if part.strip()}


def restricted_scope_ids(session: Session) -> set[str]:
    rows = session.execute(
        text(
            """
            SELECT a.resource_id AS scope_id,
                   COALESCE(a.principal_id::text, g.principal_id::text) AS reader
            FROM access_entries a
            LEFT JOIN principal_groups g
              ON a.principal_id IS NULL
             AND g.group_name = a.group_name
            WHERE a.permission = 'read'
            """
        )
    ).all()
    readers: dict[str, set[str]] = {}
    for scope_id, reader in rows:
        if scope_id and reader:
            readers.setdefault(str(scope_id), set()).add(str(reader))
    restricted: set[str] = set()
    items = list(readers.items())
    for scope_id, people in items:
        for _other, others in items:
            if people < others:
                restricted.add(scope_id)
                break
    return restricted


def scope_sent_in_full(scope_id: str, restricted: set[str], opted_in: set[str]) -> bool:
    if scope_id not in restricted:
        return True
    return scope_id in opted_in


def summarize_remote_facts(
    *,
    facts: dict[str, Any],
    commits: list[dict[str, Any]],
    events: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    restricted: set[str],
    opted_in: set[str],
) -> tuple[dict[str, Any], list[str]]:
    """Drop identifiers for restricted scopes that are not explicitly opted in."""

    def full(scope_id: str) -> bool:
        return scope_sent_in_full(scope_id, restricted, opted_in)

    hidden_shas = {
        str(commit["resource_id"])
        for commit in commits
        if not full(str(commit["acl_resource_id"]))
    }
    hidden_page_ids = {
        str(event["resource_id"])
        for event in events
        if str(event["event_type"]).startswith("CONFLUENCE_") and not full(str(event["acl_resource_id"]))
    }
    hidden_names = {str(commit["acl_resource_id"]) for commit in commits if not full(str(commit["acl_resource_id"]))}
    hidden_names.update(str(event["acl_resource_id"]) for event in events if not full(str(event["acl_resource_id"])))

    def keep_id(value: str) -> bool:
        return value not in hidden_shas and value not in hidden_page_ids and value not in hidden_names

    links = [link for link in facts.get("jira_links") or [] if str(link.get("revision") or "") not in hidden_shas]
    configs = []
    hidden_config_count = 0
    hidden_page_count = 0
    hidden_commits = sum(1 for commit in commits if not full(str(commit["acl_resource_id"])))
    for event in events:
        scope = str(event["acl_resource_id"])
        kind = str(event["event_type"])
        if full(scope):
            if kind.startswith("CONFIG_"):
                attrs = event["attributes"] or {}
                path, key_path, change_type = attrs.get("path"), attrs.get("key_path"), attrs.get("change_type")
                if isinstance(path, str) and isinstance(key_path, str) and isinstance(change_type, str):
                    configs.append({"key_path": key_path, "change_type": change_type, "path": path})
            continue
        if kind.startswith("CONFIG_"):
            hidden_config_count += 1
        if kind.startswith("CONFLUENCE_"):
            hidden_page_count += 1
    severities: dict[str, int] = {}
    for finding in findings:
        scope = str(finding.get("repository") or "")
        if scope and not full(scope):
            severity = str(finding.get("severity") or "unknown")
            severities[severity] = severities.get(severity, 0) + 1
    summarized = dict(facts)
    summarized["jira_links"] = links
    summarized["jira_link_count"] = len(links)
    summarized["config_changes"] = configs
    summarized["allowed_ids"] = [item for item in facts.get("allowed_ids") or [] if keep_id(str(item))]
    summarized["restricted_scopes"] = {
        "scope_count": len({name for name in hidden_names if name}),
        "commit_count": hidden_commits,
        "config_change_count": hidden_config_count,
        "page_count": hidden_page_count,
        "severities": severities,
    }
    present = {str(commit["acl_resource_id"]) for commit in commits}
    present.update(str(event["acl_resource_id"]) for event in events)
    full_scopes = sorted(scope for scope in present if scope and full(scope))
    return summarized, full_scopes
