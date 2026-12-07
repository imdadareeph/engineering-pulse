"""Caller-specific projection for findings and stored reports.

Stored rows may list every repository that was compared. Every output path
(findings, Change Radar, drift, MCP, and cached reports) must show only the
repositories, versions, tickets, pages, and evidence the caller can see, and
must omit the finding when that leaves nothing to show.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from engineering_pulse.finding_types import FindingType
from engineering_pulse.ingestion.dependencies import project_inconsistency
from engineering_pulse.security.acl import acl_exists_sql, visible_resource_keys

_PAIR = re.compile(r"([A-Za-z][\w.-]*)=([0-9][\w+-]*(?:\.[\w+-]+)*)")
_REPO_LIST_KEYS = (
    "repositories",
    "upgrade_repositories",
    "present_in",
    "reference_environments",
)
_INCONSISTENT = FindingType.DEPENDENCY_VERSION_INCONSISTENT.value
_UPGRADE = FindingType.DEPENDENCY_UPGRADE_MISSED.value


def repository_names(visible: set[str]) -> set[str]:
    return {key.split(":", 1)[1] for key in visible if key.startswith("repository:")}


def load_caller_scope(session: Session, principal_id: Any) -> dict[str, Any]:
    """Visible resource keys plus the Jira and Confluence ids behind them."""
    visible = visible_resource_keys(session, principal_id)
    jira_acl = acl_exists_sql("j.acl_resource_type", "j.acl_resource_id")
    page_acl = acl_exists_sql("p.acl_resource_type", "p.acl_resource_id")
    jira = {
        str(row[0])
        for row in session.execute(
            text(f"SELECT j.issue_key FROM jira_issues j WHERE {jira_acl}"),
            {"principal_id": principal_id},
        ).all()
    }
    pages = {
        str(row[0])
        for row in session.execute(
            text(f"SELECT p.page_id FROM confluence_pages p WHERE {page_acl}"),
            {"principal_id": principal_id},
        ).all()
    }
    return {"visible": visible, "jira": jira, "pages": pages}


def load_finding_evidence(session: Session, finding_ids: list[Any]) -> dict[Any, list[dict[str, str]]]:
    """Evidence linked to findings, including ACL columns for projection."""
    if not finding_ids:
        return {}
    rows = session.execute(
        text(
            """
            SELECT fe.finding_id, e.uri, e.source_type, e.resource_id, e.revision,
                   e.acl_resource_type, e.acl_resource_id
            FROM finding_evidence fe
            JOIN evidence e ON e.id = fe.evidence_id
            WHERE fe.finding_id = ANY(:finding_ids)
            ORDER BY e.source_type, e.uri
            """
        ),
        {"finding_ids": finding_ids},
    ).mappings()
    grouped: dict[Any, list[dict[str, str]]] = {}
    for row in rows:
        grouped.setdefault(row["finding_id"], []).append(
            {
                "uri": str(row["uri"]),
                "source_type": str(row["source_type"]),
                "resource_id": str(row["resource_id"]),
                "revision": str(row["revision"] or ""),
                "acl_resource_type": str(row["acl_resource_type"] or ""),
                "acl_resource_id": str(row["acl_resource_id"] or ""),
            }
        )
    return grouped


def project_finding_view(
    finding: dict[str, Any],
    visible: set[str],
    *,
    visible_jira: set[str] | None = None,
    visible_pages: set[str] | None = None,
) -> dict[str, Any] | None:
    """Return a copy safe for this caller, or None when nothing visible remains."""
    visible_repos = repository_names(visible)
    repository = str(finding.get("repository") or finding.get("acl_resource_id") or "")
    if repository and f"repository:{repository}" not in visible:
        return None

    metadata = _as_dict(finding.get("metadata"))
    repo_names = _repo_names(metadata, str(finding.get("description") or ""), repository)
    hidden = {name for name in repo_names if name not in visible_repos}

    for key in _REPO_LIST_KEYS:
        values = metadata.get(key)
        if isinstance(values, list):
            metadata[key] = [item for item in values if str(item) not in hidden]
    if isinstance(metadata.get("repository"), str) and str(metadata["repository"]) in hidden:
        metadata.pop("repository", None)

    if isinstance(metadata.get("declarations"), str):
        metadata["declarations"] = _filter_pairs(metadata["declarations"], visible_repos)

    finding_type = str(finding.get("finding_type") or "")
    original_commits = [str(item) for item in metadata.get("commits") or []]
    evidence_in = list(finding.get("evidence") or [])
    evidence = [item for item in evidence_in if _evidence_visible(item, visible)]
    if evidence_in and not evidence:
        return None
    evidence = [_public_evidence(item) for item in evidence]

    jira_keys = _filter_jira(metadata.get("jira_keys"), visible, visible_jira)
    pages = _filter_pages(metadata.get("confluence_pages"), visible, visible_pages)
    commits = _filter_commits(metadata.get("commits"), evidence, evidence_in)
    removed_shas = [sha for sha in original_commits if sha not in set(commits)]
    if "jira_keys" in metadata:
        metadata["jira_keys"] = jira_keys
    if "confluence_pages" in metadata:
        metadata["confluence_pages"] = pages
    if "commits" in metadata:
        metadata["commits"] = commits
    if "repository_count" in metadata and isinstance(metadata.get("upgrade_repositories"), list):
        metadata["repository_count"] = len(metadata["upgrade_repositories"]) + 1

    description = str(finding.get("description") or "")
    if finding_type == _INCONSISTENT:
        rewritten = project_inconsistency(description, visible_repos)
        if rewritten is None:
            return None
        description = rewritten
        versions = [version for _repo, version in _PAIR.findall(str(metadata.get("declarations") or ""))]
        listed = metadata.get("repositories")
        if isinstance(listed, list) and len(listed) < 2:
            return None
        if metadata.get("declarations") is not None and len(set(versions)) < 2:
            return None
    elif finding_type == _UPGRADE and "upgrade_repositories" in metadata:
        upgraded = metadata.get("upgrade_repositories")
        if not isinstance(upgraded, list) or len(upgraded) < 2 or not jira_keys:
            return None
        description = _upgrade_description(metadata, repository, jira_keys, commits)
    else:
        if hidden:
            description = _strip_hidden(description, hidden)
        description = _strip_tokens(description, removed_shas)
    title = str(finding.get("title") or "")
    if hidden:
        title = _strip_hidden(title, hidden)
    title = _strip_tokens(title, removed_shas)

    correlation = {
        "jira_keys": jira_keys,
        "confluence_pages": pages,
        "commits": commits,
        "pull_requests": list(metadata.get("pull_requests") or []),
    }
    projected = dict(finding)
    projected["title"] = title
    projected["description"] = description
    projected["metadata"] = metadata
    projected["evidence"] = evidence
    projected["correlation"] = correlation
    if repository:
        projected["repository"] = repository
    return projected


def project_report_content(
    content: dict[str, Any],
    visible: set[str],
    *,
    visible_jira: set[str] | None = None,
    visible_pages: set[str] | None = None,
) -> dict[str, Any]:
    """Project every finding, evidence URI, and correlation embedded in a report."""
    projected = dict(content)
    hidden: set[str] = set()
    findings_out: list[dict[str, Any]] = []
    for raw in list(content.get("findings") or []):
        if not isinstance(raw, dict):
            continue
        hidden.update(
            _repo_names(
                _as_dict(raw.get("metadata")),
                str(raw.get("description") or ""),
                str(raw.get("repository") or ""),
            )
        )
        view = project_finding_view(raw, visible, visible_jira=visible_jira, visible_pages=visible_pages)
        if view is not None:
            findings_out.append(view)
    hidden = {name for name in hidden if name not in repository_names(visible)}
    projected["findings"] = findings_out
    if "finding_counts" in content or content.get("report_type") == "drift":
        counts: dict[str, int] = {}
        for item in findings_out:
            kind = str(item.get("finding_type") or "")
            if kind:
                counts[kind] = counts.get(kind, 0) + 1
        projected["finding_counts"] = counts
        window = content.get("window")
        label = "the window"
        if isinstance(window, dict) and window.get("label"):
            label = str(window["label"])
        projected["summary"] = _count_summary(counts, label)
    if "evidence_references" in content:
        projected["evidence_references"] = [
            uri
            for uri in content.get("evidence_references") or []
            if _uri_visible(str(uri), visible)
        ]
    if "jira_correlation" in content:
        projected["jira_correlation"] = [
            link
            for link in content.get("jira_correlation") or []
            if isinstance(link, dict) and _jira_key_visible(str(link.get("jira_key") or ""), visible, visible_jira)
        ]
    if "changes" in content:
        projected["changes"] = [
            change
            for change in content.get("changes") or []
            if not isinstance(change, dict)
            or not change.get("repository")
            or f"repository:{change.get('repository')}" in visible
        ]
    if "finding_counts" not in projected:
        summary = content.get("summary")
        if isinstance(summary, str) and hidden:
            projected["summary"] = _strip_hidden(summary, hidden)
    return projected


def _count_summary(counts: dict[str, int], label: str) -> str:
    """Drift summary built from the findings that remain after projection."""
    if not counts:
        return f"No drift findings are visible in {label}."
    parts = [f"{counts[kind]} {kind}" for kind in sorted(counts)]
    return f"Drift in {label}: " + ", ".join(parts) + "."


def _as_dict(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    return {}


def _repo_names(metadata: dict[str, Any], description: str, repository: str) -> set[str]:
    names: set[str] = set()
    if repository:
        names.add(repository)
    if isinstance(metadata.get("repository"), str):
        names.add(str(metadata["repository"]))
    for key in ("repositories", "upgrade_repositories"):
        values = metadata.get(key)
        if isinstance(values, list):
            names.update(str(item) for item in values)
    declarations = metadata.get("declarations")
    if isinstance(declarations, str):
        names.update(repo for repo, _version in _PAIR.findall(declarations))
    names.update(repo for repo, _version in _PAIR.findall(description))
    return names


def _filter_pairs(text: str, visible_repos: set[str]) -> str:
    return ", ".join(f"{repo}={version}" for repo, version in _PAIR.findall(text) if repo in visible_repos)


def _filter_jira(values: object, visible: set[str], visible_jira: set[str] | None) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(item) for item in values if _jira_key_visible(str(item), visible, visible_jira)]


def _jira_key_visible(key: str, visible: set[str], visible_jira: set[str] | None) -> bool:
    if not key:
        return False
    if visible_jira is not None:
        return key in visible_jira
    project = key.split("-", 1)[0]
    return f"jira_issue:{key}" in visible or f"jira_project:{project}" in visible


def _filter_pages(values: object, visible: set[str], visible_pages: set[str] | None) -> list[str]:
    if not isinstance(values, list):
        return []
    kept: list[str] = []
    for item in values:
        page_id = str(item)
        if visible_pages is not None:
            if page_id in visible_pages:
                kept.append(page_id)
            continue
        if f"confluence_page:{page_id}" in visible:
            kept.append(page_id)
    return kept


def _filter_commits(values: object, evidence: list[dict[str, Any]], original: list[Any]) -> list[str]:
    if not isinstance(values, list):
        return []
    if not original:
        return [str(item) for item in values]
    revisions = {str(item.get("revision") or "") for item in evidence}
    uris = " ".join(str(item.get("uri") or "") for item in evidence)
    return [str(item) for item in values if str(item) in revisions or str(item) in uris]


def _evidence_visible(item: dict[str, Any], visible: set[str]) -> bool:
    acl_type = item.get("acl_resource_type")
    acl_id = item.get("acl_resource_id")
    if acl_type and acl_id:
        return f"{acl_type}:{acl_id}" in visible
    return _uri_visible(str(item.get("uri") or ""), visible)


def _uri_visible(uri: str, visible: set[str]) -> bool:
    if uri.startswith("git://"):
        repo = uri[len("git://") :].split("/", 1)[0]
        return f"repository:{repo}" in visible
    if uri.startswith("jira://"):
        parts = uri[len("jira://") :].split("/")
        project = parts[0] if parts else ""
        key = parts[-1].split("?", 1)[0] if parts else ""
        return f"jira_issue:{key}" in visible or f"jira_project:{project}" in visible
    if uri.startswith("confluence://") and "/page/" in uri:
        page_id = uri.split("/page/", 1)[1].split("?", 1)[0]
        return f"confluence_page:{page_id}" in visible
    return True


def _public_evidence(item: dict[str, Any]) -> dict[str, str]:
    return {
        "uri": str(item.get("uri") or ""),
        "source_type": str(item.get("source_type") or ""),
        "resource_id": str(item.get("resource_id") or ""),
        "revision": str(item.get("revision") or ""),
    }


def _upgrade_description(
    metadata: dict[str, Any],
    repository: str,
    jira_keys: list[str],
    commits: list[str],
) -> str:
    """Description built only from metadata the caller is allowed to see."""
    coordinate = str(metadata.get("coordinate") or "dependency")
    version = str(metadata.get("current_version") or "")
    target = str(metadata.get("upgraded_version") or "")
    upgraded = [str(item) for item in metadata.get("upgrade_repositories") or []]
    jira_text = ", ".join(jira_keys) if jira_keys else "none"
    sha_text = ", ".join(commits) if commits else "none"
    return (
        f"{coordinate} upgrade missed by {repository}. "
        f"{repository}={version}, still on the pre-upgrade release. "
        f"Upgraded to {target} in {', '.join(upgraded)}. "
        f"Jira: {jira_text}. Commits: {sha_text}."
    )


def _strip_tokens(text: str, tokens: list[str]) -> str:
    cleaned = text
    for token in sorted({item for item in tokens if item}, key=len, reverse=True):
        cleaned = re.sub(rf"\b{re.escape(token)}\b", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+,", ",", cleaned)
    return cleaned.strip()


def _strip_hidden(text: str, hidden: set[str]) -> str:
    cleaned = text
    for name in sorted(hidden, key=len, reverse=True):
        cleaned = re.sub(rf"{re.escape(name)}=([0-9][\w.+-]*)", "", cleaned)
        cleaned = re.sub(rf"\b{re.escape(name)}\b", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+,", ",", cleaned)
    return cleaned.strip()
