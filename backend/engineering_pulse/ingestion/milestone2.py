"""Milestone 2 findings written during ingest.

Upgrade-missed findings require the same Jira key on an upgrade in at least
two repositories. A repo is left behind only when it still declares that
upgrade's previous version. Config findings compare application profiles in
one repository. They store key paths and commit ids, never raw values.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from engineering_pulse.connectors.config_extract import config_profile
from engineering_pulse.finding_types import FindingType
from engineering_pulse.ingestion.dependencies import _replace_evidence, resource_readers
from engineering_pulse.ingestion.store import upsert_evidence, upsert_finding
from engineering_pulse.models import Finding, FindingEvidence, FindingObservation, ReportFinding
from engineering_pulse.scoring import (
    CONFIDENCE_DIRECT,
    CONFIDENCE_PARSED_DEPENDENCY,
    score_change,
    version_is_newer,
    version_key,
)
from engineering_pulse.util import finding_fingerprint


def record_milestone2_findings(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
) -> None:
    _record_upgrade_missed(session, organization_id=organization_id, project_id=project_id)
    _record_config_drift(session, organization_id=organization_id, project_id=project_id)


def _rows(session: Session, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(sql), params).mappings()]


def _jira_keys(attributes: object) -> tuple[str, ...]:
    if not isinstance(attributes, dict):
        return ()
    raw = attributes.get("jira_keys") or []
    if not isinstance(raw, list):
        return ()
    return tuple(sorted({str(item) for item in raw if item}))


def _record_upgrade_missed(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
) -> None:
    commits = {
        str(row["resource_id"]): row
        for row in _rows(
            session,
            """
            SELECT resource_id, acl_resource_id AS repository, attributes, event_timestamp
            FROM engineering_events
            WHERE project_id = :project_id AND event_type = 'COMMIT'
            """,
            {"project_id": project_id},
        )
    }
    events = _rows(
        session,
        """
        SELECT acl_resource_id AS repository, attributes, source_revision, event_timestamp
        FROM engineering_events
        WHERE project_id = :project_id
          AND event_type = 'DEPENDENCY_CHANGED'
          AND attributes->>'coordinate' IS NOT NULL
          AND attributes->>'new_version' IS NOT NULL
        """,
        {"project_id": project_id},
    )
    latest: dict[tuple[str, str], tuple[datetime, str]] = {}
    upgrades: list[dict[str, str]] = []
    for event in events:
        attributes = event["attributes"] or {}
        repository = str(event["repository"])
        coordinate = str(attributes["coordinate"])
        version = str(attributes["new_version"])
        observed = event["event_timestamp"]
        key = (repository, coordinate)
        current = latest.get(key)
        if current is None or observed >= current[0]:
            latest[key] = (observed, version)
        previous = attributes.get("previous_version")
        if not previous or not version_is_newer(str(previous), version):
            continue
        revision = str(event["source_revision"] or "")
        commit = commits.get(revision) or {}
        for jira in _jira_keys(commit.get("attributes")):
            upgrades.append(
                {
                    "repository": repository,
                    "coordinate": coordinate,
                    "version": version,
                    "previous": str(previous),
                    "revision": revision,
                    "jira": jira,
                }
            )
    grouped: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for item in upgrades:
        grouped[(item["coordinate"], item["jira"])].append(item)
    for (coordinate, jira), items in grouped.items():
        repos = {item["repository"] for item in items}
        if len(repos) < 2:
            continue
        target = max(items, key=lambda item: version_key(item["version"]))["version"]
        landed = [item for item in items if item["version"] == target]
        previous_keys = {version_key(item["previous"]) for item in landed}
        upgraded = sorted({item["repository"] for item in landed})
        shas = sorted({item["revision"] for item in landed if item["revision"]})
        cited = []
        seen_shas: set[str] = set()
        for item in landed:
            if not item["revision"] or item["revision"] in seen_shas:
                continue
            seen_shas.add(item["revision"])
            cited.append((item["repository"], item["revision"]))
        for (repository, coord), (_, version) in latest.items():
            if coord != coordinate or repository in set(upgraded):
                continue
            if version_key(version) not in previous_keys:
                continue
            if not version_is_newer(version, target):
                continue
            _write_upgrade(
                session,
                organization_id=organization_id,
                project_id=project_id,
                coordinate=coordinate,
                repository=repository,
                version=version,
                target=target,
                upgraded=upgraded,
                jira=jira,
                shas=shas,
                cited=cited,
                commits=commits,
            )


def _write_upgrade(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    coordinate: str,
    repository: str,
    version: str,
    target: str,
    upgraded: list[str],
    jira: str,
    shas: list[str],
    cited: list[tuple[str, str]],
    commits: dict[str, dict[str, Any]],
) -> None:
    fingerprint = finding_fingerprint(
        FindingType.DEPENDENCY_UPGRADE_MISSED.value,
        f"{coordinate}|{repository}|{jira}",
    )
    upgraded, shas, cited, jira_keys = _upgrade_visible_to_readers(
        session,
        repository=repository,
        upgraded=upgraded,
        shas=shas,
        cited=cited,
        jira=jira,
    )
    if len(upgraded) < 2 or not jira_keys:
        _drop_fingerprint(session, fingerprint)
        return
    upgraded_text = ", ".join(upgraded)
    sha_text = ", ".join(shas)
    jira_text = ", ".join(jira_keys)
    description = (
        f"{coordinate} upgrade missed by {repository}. "
        f"{repository}={version}, still on the pre-upgrade release. "
        f"Upgraded to {target} in {upgraded_text}. "
        f"Jira: {jira_text}. Commits: {sha_text}."
    )
    scored = score_change(
        repositories=len(upgraded) + 1,
        services=1,
        dependency_change="minor",
        service_tier="standard",
        kinds={"code"},
        teams=1,
        confidence=CONFIDENCE_PARSED_DEPENDENCY,
    )
    evidence_ids = [
        _clean_evidence(
            session,
            organization_id=organization_id,
            repository=item_repo,
            revision=sha,
            uri=f"git://{item_repo}/commit/{sha}#upgrade-missed",
            title=f"{jira} upgraded {coordinate}",
            excerpt=f"{jira} upgraded {coordinate} to {target}",
            captured_at=_commit_time(commits, sha),
        )
        for item_repo, sha in cited
    ]
    finding_id = upsert_finding(
        session,
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=fingerprint,
        finding_type=FindingType.DEPENDENCY_UPGRADE_MISSED.value,
        title=f"{coordinate} upgrade to {target} missed by {repository}",
        description=description,
        severity=scored.severity,
        confidence=scored.confidence,
        impact_score=scored.impact,
        risk_score=scored.risk,
        evidence_class="verified",
        policy_rationale=None,
        acl_resource_type="repository",
        acl_resource_id=repository,
        metadata={
            "coordinate": coordinate,
            "repository": repository,
            "current_version": version,
            "upgraded_version": target,
            "upgrade_repositories": upgraded,
            "repository_count": len(upgraded) + 1,
            "jira_keys": jira_keys,
            "commits": shas,
            "pull_requests": [],
            "confluence_pages": [],
        },
        evidence_id=None,
    )
    _replace_evidence(session, finding_id, evidence_ids)


def _upgrade_visible_to_readers(
    session: Session,
    *,
    repository: str,
    upgraded: list[str],
    shas: list[str],
    cited: list[tuple[str, str]],
    jira: str,
) -> tuple[list[str], list[str], list[tuple[str, str]], list[str]]:
    """Keep upgrade repos, commits, and tickets every reader of ``repository`` can see.

    Same rule as dependency inconsistency: another repository is listed only when
    its readers are a superset of this finding's readers. A restricted ticket is
    omitted the same way.
    """
    readers = resource_readers(session, "repository")
    audience = readers.get(repository, frozenset())
    visible_upgraded = [name for name in upgraded if audience <= readers.get(name, frozenset())]
    visible_cited = [(name, sha) for name, sha in cited if audience <= readers.get(name, frozenset())]
    visible_sha_set = {sha for _name, sha in visible_cited}
    visible_shas = [sha for sha in shas if sha in visible_sha_set]
    jira_keys = [jira] if jira and _audience_can_read_issue(session, audience, jira) else []
    return visible_upgraded, visible_shas, visible_cited, jira_keys


def _audience_can_read_issue(session: Session, audience: frozenset[str], issue_key: str) -> bool:
    row = session.execute(
        text("SELECT acl_resource_type, acl_resource_id FROM jira_issues WHERE issue_key = :key"),
        {"key": issue_key},
    ).first()
    if row is None:
        resource_type = "jira_project"
        resource_id = issue_key.split("-", 1)[0]
    else:
        resource_type = str(row[0])
        resource_id = str(row[1])
    readers = resource_readers(session, resource_type).get(resource_id, frozenset())
    return bool(readers) and audience <= readers


def _drop_fingerprint(session: Session, fingerprint: str) -> None:
    existing = session.scalar(select(Finding).where(Finding.fingerprint == fingerprint))
    if existing is None:
        return
    session.execute(delete(ReportFinding).where(ReportFinding.finding_id == existing.id))
    session.execute(delete(FindingObservation).where(FindingObservation.finding_id == existing.id))
    session.execute(delete(FindingEvidence).where(FindingEvidence.finding_id == existing.id))
    session.delete(existing)
    session.flush()


def _commit_time(commits: dict[str, dict[str, Any]], sha: str) -> datetime | None:
    row = commits.get(sha) or {}
    observed = row.get("event_timestamp")
    if isinstance(observed, datetime):
        return observed
    return None


def _record_config_drift(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
) -> None:
    commits = {
        str(row["resource_id"]): row
        for row in _rows(
            session,
            """
            SELECT resource_id, acl_resource_id AS repository, attributes, event_timestamp
            FROM engineering_events
            WHERE project_id = :project_id AND event_type = 'COMMIT'
            """,
            {"project_id": project_id},
        )
    }
    configs = _rows(
        session,
        """
        SELECT r.name AS repository, c.file_path, c.key_path, c.value_hash, c.change_type,
               c.source_revision, c.observed_at
        FROM configurations c
        JOIN repositories r ON r.id = c.repository_id
        WHERE r.project_id = :project_id
        """,
        {"project_id": project_id},
    )
    latest: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in configs:
        environment = config_profile(str(row["file_path"]))
        if environment == "default" and "application-" not in str(row["file_path"]).rsplit("/", 1)[-1]:
            # Plain application.yml is not an environment profile for this comparison.
            if not str(row["file_path"]).rsplit("/", 1)[-1].lower().startswith("application."):
                continue
        key = (str(row["repository"]), environment, str(row["key_path"]))
        current = latest.get(key)
        marker = (row["observed_at"], str(row["source_revision"]))
        if current is None or marker >= current["marker"]:
            latest[key] = {**row, "environment": environment, "marker": marker}
    by_repo_env: dict[tuple[str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    for (repository, environment, key_path), row in latest.items():
        by_repo_env[(repository, environment)][key_path] = row
    environments: dict[str, set[str]] = defaultdict(set)
    for repository, environment in by_repo_env:
        environments[repository].add(environment)
    for repository, envs in environments.items():
        if len(envs) < 2:
            continue
        present = {
            environment: {
                key_path
                for key_path, row in by_repo_env[(repository, environment)].items()
                if row["change_type"] != "removed" and row["value_hash"]
            }
            for environment in envs
        }
        keys = set().union(*present.values()) if present else set()
        for key_path in sorted(keys):
            holders = sorted(environment for environment in envs if key_path in present[environment])
            missing = sorted(environment for environment in envs if key_path not in present[environment])
            if not holders or not missing:
                continue
            for environment in missing:
                _write_missing(
                    session,
                    organization_id=organization_id,
                    project_id=project_id,
                    repository=repository,
                    environment=environment,
                    key_path=key_path,
                    present_in=holders,
                    commits=commits,
                    sample=by_repo_env[(repository, holders[0])][key_path],
                )
        for environment in sorted(envs):
            for key_path, row in by_repo_env[(repository, environment)].items():
                if row["change_type"] != "value_changed" or not row["value_hash"]:
                    continue
                revision = str(row["source_revision"])
                jira = _jira_keys((commits.get(revision) or {}).get("attributes"))
                if jira:
                    continue
                others = sorted(
                    other
                    for other in envs
                    if other != environment
                    and key_path in present[other]
                    and by_repo_env[(repository, other)][key_path]["value_hash"] != row["value_hash"]
                )
                if not others:
                    continue
                _write_unticketed(
                    session,
                    organization_id=organization_id,
                    project_id=project_id,
                    repository=repository,
                    environment=environment,
                    key_path=key_path,
                    reference_environments=others,
                    revision=revision,
                    commits=commits,
                )


def _write_missing(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    repository: str,
    environment: str,
    key_path: str,
    present_in: list[str],
    commits: dict[str, dict[str, Any]],
    sample: dict[str, Any],
) -> None:
    revision = str(sample["source_revision"])
    description = (
        f"{key_path} is missing in {repository} {environment}. "
        f"Present in {', '.join(present_in)}. The value is not stored."
    )
    _write_config_finding(
        session,
        organization_id=organization_id,
        project_id=project_id,
        repository=repository,
        finding_type=FindingType.CONFIG_KEY_MISSING_IN_ENV.value,
        natural=f"{repository}|{environment}|{key_path}",
        title=f"{key_path} missing in {repository} {environment}",
        description=description,
        metadata={
            "key_path": key_path,
            "environment": environment,
            "present_in": present_in,
            "repository": repository,
            "jira_keys": [],
            "commits": [revision] if revision else [],
            "pull_requests": [],
            "confluence_pages": [],
        },
        revision=revision,
        commits=commits,
        excerpt=f"{key_path} is absent from {environment}",
    )


def _write_unticketed(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    repository: str,
    environment: str,
    key_path: str,
    reference_environments: list[str],
    revision: str,
    commits: dict[str, dict[str, Any]],
) -> None:
    description = (
        f"{key_path} drifted in {repository} {environment} without a ticket. "
        f"Reference environments: {', '.join(reference_environments)}. "
        f"Commit {revision}. The value is not stored."
    )
    _write_config_finding(
        session,
        organization_id=organization_id,
        project_id=project_id,
        repository=repository,
        finding_type=FindingType.CONFIG_DRIFT_UNTICKETED.value,
        natural=f"{repository}|{environment}|{key_path}",
        title=f"{key_path} drifted in {repository} {environment} without a ticket",
        description=description,
        metadata={
            "key_path": key_path,
            "environment": environment,
            "reference_environments": reference_environments,
            "repository": repository,
            "jira_keys": [],
            "commits": [revision] if revision else [],
            "pull_requests": [],
            "confluence_pages": [],
        },
        revision=revision,
        commits=commits,
        excerpt=f"{key_path} differs in {environment}",
    )


def _write_config_finding(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    repository: str,
    finding_type: str,
    natural: str,
    title: str,
    description: str,
    metadata: dict[str, Any],
    revision: str,
    commits: dict[str, dict[str, Any]],
    excerpt: str,
) -> None:
    scored = score_change(
        repositories=1,
        services=1,
        dependency_change=None,
        service_tier="standard",
        kinds={"config_runtime"},
        teams=1,
        confidence=CONFIDENCE_DIRECT,
    )
    evidence_id = _clean_evidence(
        session,
        organization_id=organization_id,
        repository=repository,
        revision=revision or natural,
        uri=f"git://{repository}/config/{natural}",
        title=title,
        excerpt=excerpt,
        captured_at=_commit_time(commits, revision),
    )
    finding_id = upsert_finding(
        session,
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=finding_fingerprint(finding_type, natural),
        finding_type=finding_type,
        title=title,
        description=description,
        severity=scored.severity,
        confidence=scored.confidence,
        impact_score=scored.impact,
        risk_score=scored.risk,
        evidence_class="verified",
        policy_rationale=None,
        acl_resource_type="repository",
        acl_resource_id=repository,
        metadata=metadata,
        evidence_id=None,
    )
    _replace_evidence(session, finding_id, [evidence_id])


def _clean_evidence(
    session: Session,
    *,
    organization_id: UUID,
    repository: str,
    revision: str,
    uri: str,
    title: str,
    excerpt: str,
    captured_at: datetime | None,
) -> UUID:
    evidence_id, _hits = upsert_evidence(
        session,
        organization_id=organization_id,
        source_type="git",
        uri=uri,
        revision=revision,
        resource_type="drift",
        resource_id=revision,
        acl_resource_type="repository",
        acl_resource_id=repository,
        title=title,
        excerpt=excerpt,
        metadata={"commit": revision},
        captured_at=captured_at,
    )
    return evidence_id
