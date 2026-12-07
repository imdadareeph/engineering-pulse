"""Build the only payload a model is allowed to see.

Facts contain counts, classifications, and ids that already exist in evidence.
They do not contain raw commit bodies, ticket descriptions, or config values.
"""

from __future__ import annotations

from typing import Any

from engineering_pulse.security.redactor import safe_label


def deterministic_summary(facts: dict[str, Any]) -> str:
    return (
        f"Change Radar for {facts['window_label']}: "
        f"{facts['commit_count']} commits across {facts['repository_count']} repositories, "
        f"{facts['jira_link_count']} explicit Jira links, "
        f"{facts['config_change_count']} configuration changes, "
        f"{facts['secret_finding_count']} secret exposure findings requiring rotation. "
        f"Activity delta versus the previous window: {facts['event_delta']} commit events."
    )


def build_facts(
    *,
    window_label: str,
    commit_count: int,
    repository_count: int,
    jira_links: list[dict[str, str]],
    config_changes: list[dict[str, str]],
    secret_finding_count: int,
    current_commits: int,
    previous_commits: int,
    classifications: dict[str, int],
    allowed_ids: list[str],
) -> dict[str, Any]:
    safe_links = []
    for link in jira_links:
        jira_key = safe_label(link.get("jira_key"))
        revision = safe_label(link.get("revision"))
        if jira_key and revision:
            safe_links.append({"jira_key": jira_key, "revision": revision})
    safe_config = []
    for change in config_changes:
        key_path = safe_label(change.get("key_path"))
        change_type = safe_label(change.get("change_type"))
        path = safe_label(change.get("path"))
        if key_path and change_type and path:
            safe_config.append({"key_path": key_path, "change_type": change_type, "path": path})
    safe_ids = [item for item in (safe_label(value) for value in allowed_ids) if item]
    return {
        "window_label": window_label,
        "commit_count": commit_count,
        "repository_count": repository_count,
        "jira_link_count": len(safe_links),
        "jira_links": safe_links,
        "config_change_count": len(safe_config),
        "config_changes": safe_config,
        "secret_finding_count": secret_finding_count,
        "event_delta": current_commits - previous_commits,
        "current_commits": current_commits,
        "previous_commits": previous_commits,
        "classifications": classifications,
        "allowed_ids": safe_ids,
    }
