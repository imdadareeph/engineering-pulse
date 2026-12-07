"""Mirror a git repository with git fetch and normalize commits into events.

Raw blobs stay in the mirror. Every diff or config snapshot written outside the
mirror is redacted first. Symlink targets are never opened.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from engineering_pulse.connectors.config_extract import (
    config_profile,
    diff_config_maps,
    is_config_path,
    parse_config,
)
from engineering_pulse.connectors.manifests import (
    is_dependency_manifest,
    manifest_ecosystem,
    parse_manifest,
)
from engineering_pulse.connectors.maven import diff_dependencies
from engineering_pulse.finding_types import (
    FindingType,
    config_finding_type,
    secret_finding_type,
)
from engineering_pulse.graph.postgres import PostgresGraphStore
from engineering_pulse.ingestion.store import (
    upsert_configuration,
    upsert_event,
    upsert_evidence,
    upsert_finding,
)
from engineering_pulse.models import Repository
from engineering_pulse.scoring import CONFIDENCE_DIRECT, score_change, version_change_class
from engineering_pulse.security.git_safe import GitSafetyError, run_git
from engineering_pulse.security.redactor import SecretHit, prepare_untrusted, safe_label, secret_hits
from engineering_pulse.util import finding_fingerprint, new_id, sha256_text

_JIRA_KEY = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
_PR = re.compile(r"\bPR-(\d+)\b", re.IGNORECASE)
_RECORD = "\x1e"
_FIELD = "\x1f"


@dataclass
class GitCommit:
    sha: str
    parents: list[str]
    author: str
    authored_at: datetime
    subject: str
    body: str
    branches: list[str]


def ensure_mirror(source: Path, mirror: Path) -> None:
    if (mirror / "HEAD").exists():
        run_git(["-C", str(mirror), "fetch", "--prune", str(source), "+refs/heads/*:refs/heads/*"])
        return
    mirror.parent.mkdir(parents=True, exist_ok=True)
    run_git(["clone", "--mirror", str(source), str(mirror)])


def list_commits(mirror: Path) -> list[GitCommit]:
    branches = _branches(mirror)
    formatted = run_git(
        [
            "-C",
            str(mirror),
            "log",
            "--all",
            "--date-order",
            f"--format=%H{_FIELD}%P{_FIELD}%an{_FIELD}%at{_FIELD}%s{_FIELD}%b{_RECORD}",
        ]
    )
    commits: list[GitCommit] = []
    for record in formatted.split(_RECORD):
        if not record.strip():
            continue
        sha, parents, author, authored, subject, body = (record.split(_FIELD) + [""] * 6)[:6]
        if not sha:
            continue
        moment = datetime.fromtimestamp(int(authored), UTC)
        commits.append(
            GitCommit(
                sha=sha.strip(),
                parents=[item for item in parents.split() if item],
                author=author.strip(),
                authored_at=moment,
                subject=subject.strip(),
                body=body.strip(),
                branches=branches.get(sha.strip(), []),
            )
        )
    return commits


def _branches(mirror: Path) -> dict[str, list[str]]:
    output = run_git(
        ["-C", str(mirror), "for-each-ref", "--format=%(objectname)%00%(refname:short)", "refs/heads"]
    )
    found: dict[str, list[str]] = {}
    for line in output.splitlines():
        if "\0" not in line:
            continue
        sha, name = line.split("\0", 1)
        found.setdefault(sha, []).append(name)
    return found


def _name_status(mirror: Path, sha: str, parent: str | None) -> list[tuple[str, str]]:
    if parent:
        output = run_git(
            ["-C", str(mirror), "diff", "--name-status", "--no-ext-diff", "--no-textconv", parent, sha]
        )
    else:
        output = run_git(
            [
                "-C",
                str(mirror),
                "diff-tree",
                "--root",
                "-r",
                "--name-status",
                "--no-commit-id",
                "--no-ext-diff",
                "--no-textconv",
                sha,
            ]
        )
    rows: list[tuple[str, str]] = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0]:
            rows.append((parts[0][:1], parts[-1]))
    return rows


def _diff_text(mirror: Path, sha: str, parent: str | None) -> str:
    if parent:
        return run_git(
            ["-C", str(mirror), "diff", "--no-ext-diff", "--no-textconv", "-U3", parent, sha]
        )
    return run_git(
        [
            "-C",
            str(mirror),
            "diff-tree",
            "--root",
            "-r",
            "-p",
            "--no-commit-id",
            "--no-ext-diff",
            "--no-textconv",
            sha,
        ]
    )


def _symlink_paths(mirror: Path, sha: str) -> set[str]:
    output = run_git(["-C", str(mirror), "ls-tree", "-r", sha])
    links: set[str] = set()
    for line in output.splitlines():
        # 120000 blob <sha>\tpath
        if line.startswith("120000 "):
            _meta, _sep, path = line.partition("\t")
            if path:
                links.add(path)
    return links


def _show_file(mirror: Path, sha: str, path: str, symlinks: set[str]) -> str | None:
    if path in symlinks:
        return None
    try:
        text = run_git(["-C", str(mirror), "show", "--no-textconv", f"{sha}:{path}"])
    except GitSafetyError:
        return None
    if "\0" in text:
        return None
    return text


def _jira_keys(text: str, prefixes: set[str]) -> list[str]:
    keys: list[str] = []
    for match in _JIRA_KEY.finditer(text):
        key = match.group(1)
        if key.split("-", 1)[0] in prefixes and key not in keys:
            keys.append(key)
    return keys


def _pull_requests(text: str) -> list[str]:
    return [f"PR-{match.group(1)}" for match in _PR.finditer(text)]


def classify_commit(subject: str, paths: list[str]) -> str:
    lowered = [path.lower() for path in paths]
    config_paths = [path for path in lowered if path.endswith((".yml", ".yaml", ".properties"))]
    if lowered and len(config_paths) == len(lowered):
        return "configuration"
    subject_l = subject.lower()
    if subject_l.startswith("fix") or re.search(r"\bbug\b", subject_l):
        return "bugfix"
    if "refactor" in subject_l:
        return "refactoring"
    if any(
        path.startswith(("deploy/", "infra/", ".github/")) or "terraform" in path or path.endswith("dockerfile")
        for path in lowered
    ):
        return "infrastructure"
    if any("application." in path for path in config_paths):
        return "configuration"
    if subject_l.startswith("feat") or "feature" in subject_l or "upgrade" in subject_l:
        return "feature"
    return "other"


def _write_diff(data_dir: Path, clean_diff: str) -> str:
    digest = sha256_text(clean_diff)
    target = data_dir / "redacted-diffs" / f"{digest}.diff"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(clean_diff, encoding="utf-8")
    return digest


def _secret_finding(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    hit: SecretHit,
    repo_name: str,
    sha: str,
    location: str,
    evidence_id: UUID,
    acl_resource_type: str,
    acl_resource_id: str,
    source_kind: str,
) -> None:
    finding_type = secret_finding_type(source_kind)
    policy = (
        "secret_in_history_requires_rotation"
        if finding_type is FindingType.SECRET_IN_HISTORY_ROTATE
        else "secret_in_source_requires_rotation"
    )
    scored = score_change(
        repositories=1,
        services=1,
        dependency_change=None,
        service_tier="standard",
        kinds={"config_runtime"},
        teams=1,
        confidence=CONFIDENCE_DIRECT,
        policy_override=policy,
    )
    where = "git history" if source_kind == "git" else source_kind
    description = (
        f"A secret matching rule {hit.rule_id} was found in {where} of {repo_name} "
        f"at {location} ({sha[:12]}). Rotate the credential. The value was redacted and is not stored."
    )
    upsert_finding(
        session,
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=finding_fingerprint(finding_type.value, f"{repo_name}|{hit.rule_id}|{hit.fingerprint}"),
        finding_type=finding_type.value,
        title=f"Rotate credential exposed in {repo_name}",
        description=description,
        severity=scored.severity,
        confidence=scored.confidence,
        impact_score=scored.impact,
        risk_score=scored.risk,
        evidence_class="verified",
        policy_rationale=policy,
        acl_resource_type=acl_resource_type,
        acl_resource_id=acl_resource_id,
        metadata={
            "rule_id": hit.rule_id,
            "value_fingerprint": hit.fingerprint,
            "location": location,
            "revision": sha,
            "recommendation": "Rotate the credential. It must be treated as compromised.",
        },
        evidence_id=evidence_id,
    )


def ingest_git_repository(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    repo_name: str,
    source: Path,
    mirror: Path,
    data_dir: Path,
    jira_prefixes: set[str],
    service_tier: str,
    salt: str,
) -> dict[str, int]:
    ensure_mirror(source, mirror)
    repository = session.scalar(
        select(Repository).where(Repository.project_id == project_id, Repository.name == repo_name)
    )
    if repository is None:
        repository = Repository(
            id=new_id(),
            project_id=project_id,
            name=repo_name,
            mirror_path=str(mirror),
            default_branch="main",
        )
        session.add(repository)
        session.flush()

    graph = PostgresGraphStore()
    repo_node = graph.upsert_node(
        session,
        organization_id=organization_id,
        kind="repository",
        natural_key=f"repository:{repo_name}",
        label=repo_name,
        acl_resource_type="repository",
        acl_resource_id=repo_name,
    )
    counts = {"commits": 0, "events": 0, "secrets": 0}
    for commit in list_commits(mirror):
        parent = commit.parents[0] if commit.parents else None
        status = _name_status(mirror, commit.sha, parent)
        paths = [path for _status, path in status]
        symlinks = _symlink_paths(mirror, commit.sha)
        raw_diff = _diff_text(mirror, commit.sha, parent)
        message = f"{commit.subject}\n{commit.body}"
        hits = secret_hits(raw_diff) + secret_hits(message)
        clean_diff, _prepared = prepare_untrusted(raw_diff, context=f"git-diff:{commit.sha}")
        diff_hash = _write_diff(data_dir, clean_diff)
        keys = _jira_keys(f"{message}\n{' '.join(commit.branches)}", jira_prefixes)
        pull_requests = _pull_requests(message)
        change_class = classify_commit(commit.subject, paths)
        evidence_id, _evidence_hits = upsert_evidence(
            session,
            organization_id=organization_id,
            source_type="git",
            uri=f"git://{repo_name}/commit/{commit.sha}",
            revision=commit.sha,
            resource_type="commit",
            resource_id=commit.sha,
            acl_resource_type="repository",
            acl_resource_id=repo_name,
            title=safe_label(commit.subject) or "(subject withheld)",
            excerpt=clean_diff[:8000],
            metadata={"diff_file": f"{diff_hash}.diff", "branches": commit.branches},
            captured_at=commit.authored_at,
        )
        attributes: dict[str, Any] = {
            "change_class": change_class,
            "paths": paths,
            "jira_keys": keys,
            "pull_requests": pull_requests,
            "branches": commit.branches,
            "symlinks": sorted(path for path in paths if path in symlinks),
        }
        upsert_event(
            session,
            organization_id=organization_id,
            project_id=project_id,
            source_type="git",
            event_type="COMMIT",
            resource_type="commit",
            resource_id=commit.sha,
            event_timestamp=commit.authored_at,
            actor=commit.author,
            title=safe_label(commit.subject) or "(subject withheld)",
            attributes=attributes,
            source_revision=commit.sha,
            evidence_id=evidence_id,
            acl_resource_type="repository",
            acl_resource_id=repo_name,
        )
        counts["commits"] += 1
        counts["events"] += 1
        commit_node = graph.upsert_node(
            session,
            organization_id=organization_id,
            kind="commit",
            natural_key=f"commit:{commit.sha}",
            label=commit.sha[:12],
            acl_resource_type="repository",
            acl_resource_id=repo_name,
            attributes={"change_class": change_class},
        )
        graph.add_edge(
            session,
            src_id=repo_node,
            dst_id=commit_node,
            kind="CONTAINS",
            provenance="observed",
            confidence=100,
            source_revision=commit.sha,
            evidence_id=evidence_id,
        )
        for pull_request in pull_requests:
            pr_evidence, _pr_hits = upsert_evidence(
                session,
                organization_id=organization_id,
                source_type="git",
                uri=f"git://{repo_name}/pull/{pull_request}",
                revision=commit.sha,
                resource_type="pull_request",
                resource_id=pull_request,
                acl_resource_type="repository",
                acl_resource_id=repo_name,
                title=pull_request,
                excerpt=f"Referenced by commit {commit.sha[:12]}",
                metadata={},
            )
            pr_node = graph.upsert_node(
                session,
                organization_id=organization_id,
                kind="pull_request",
                natural_key=f"pull_request:{repo_name}:{pull_request}",
                label=pull_request,
                acl_resource_type="repository",
                acl_resource_id=repo_name,
            )
            graph.add_edge(
                session,
                src_id=pr_node,
                dst_id=commit_node,
                kind="MERGED_AS",
                provenance="observed",
                confidence=100,
                source_revision=commit.sha,
                evidence_id=pr_evidence,
            )
        for status_code, path in status:
            event_type = {"A": "FILE_ADDED", "M": "FILE_MODIFIED", "D": "FILE_DELETED"}.get(
                status_code, "FILE_MODIFIED"
            )
            file_attributes: dict[str, Any] = {
                "path": path,
                "status": status_code,
                "symlink": path in symlinks,
            }
            upsert_event(
                session,
                organization_id=organization_id,
                project_id=project_id,
                source_type="git",
                event_type=event_type,
                resource_type="file",
                resource_id=f"{repo_name}:{path}",
                event_timestamp=commit.authored_at,
                actor=commit.author,
                title=path,
                attributes=file_attributes,
                source_revision=commit.sha,
                evidence_id=evidence_id,
                acl_resource_type="repository",
                acl_resource_id=repo_name,
            )
            counts["events"] += 1
            if path in symlinks or not (is_config_path(path) or is_dependency_manifest(path)):
                continue
            current_text = _show_file(mirror, commit.sha, path, symlinks)
            previous_text = _show_file(mirror, parent, path, symlinks) if parent else None
            ecosystem = manifest_ecosystem(path)
            if ecosystem is not None:
                _ingest_pom(
                    session,
                    organization_id=organization_id,
                    project_id=project_id,
                    repo_name=repo_name,
                    path=path,
                    previous_text=previous_text or "",
                    current_text=current_text or "",
                    commit=commit,
                    evidence_id=evidence_id,
                    service_tier=service_tier,
                    graph=graph,
                    repo_node=repo_node,
                    ecosystem=ecosystem,
                )
            if is_config_path(path) and current_text is not None or (is_config_path(path) and previous_text):
                _ingest_config(
                    session,
                    repository_id=repository.id,
                    organization_id=organization_id,
                    project_id=project_id,
                    path=path,
                    previous_text=previous_text or "",
                    current_text=current_text or "",
                    commit=commit,
                    evidence_id=evidence_id,
                    salt=salt,
                    service_tier=service_tier,
                    repo_name=repo_name,
                )
        seen: set[str] = set()
        for hit in hits:
            if hit.fingerprint in seen:
                continue
            seen.add(hit.fingerprint)
            _secret_finding(
                session,
                organization_id=organization_id,
                project_id=project_id,
                hit=hit,
                repo_name=repo_name,
                sha=commit.sha,
                location="diff",
                evidence_id=evidence_id,
                acl_resource_type="repository",
                acl_resource_id=repo_name,
                source_kind="git",
            )
            counts["secrets"] += 1
    return counts


def _ingest_config(
    session: Session,
    *,
    repository_id: UUID,
    organization_id: UUID,
    project_id: UUID,
    path: str,
    previous_text: str,
    current_text: str,
    commit: GitCommit,
    evidence_id: UUID,
    salt: str,
    service_tier: str,
    repo_name: str,
) -> None:
    try:
        previous = parse_config(path, previous_text) if previous_text else {}
        current = parse_config(path, current_text) if current_text else {}
    except Exception:
        return
    for change in diff_config_maps(previous, current, salt=salt):
        upsert_configuration(
            session,
            repository_id=repository_id,
            file_path=path,
            key_path=change.key_path,
            value_hash=change.value_hash,
            previous_value_hash=change.previous_value_hash,
            change_type=change.change_type,
            sensitive=change.sensitive,
            source_revision=commit.sha,
            observed_at=commit.authored_at,
        )
        event_type = {
            "added": "CONFIG_KEY_ADDED",
            "removed": "CONFIG_KEY_REMOVED",
            "value_changed": "CONFIG_VALUE_CHANGED",
        }[change.change_type]
        upsert_event(
            session,
            organization_id=organization_id,
            project_id=project_id,
            source_type="git",
            event_type=event_type,
            resource_type="configuration",
            resource_id=f"{repo_name}:{path}:{change.key_path}",
            event_timestamp=commit.authored_at,
            actor=commit.author,
            title=f"{path} {change.key_path} {change.change_type}",
            attributes={
                "path": path,
                "key_path": change.key_path,
                "change_type": change.change_type,
                "sensitive": change.sensitive,
                "value_stored": "salted_hash_only",
                "profile": config_profile(path),
            },
            source_revision=commit.sha,
            evidence_id=evidence_id,
            acl_resource_type="repository",
            acl_resource_id=repo_name,
        )
        scored = score_change(
            repositories=1,
            services=1,
            dependency_change=None,
            service_tier=service_tier,
            kinds={"config_runtime"},
            teams=1,
            confidence=CONFIDENCE_DIRECT,
        )
        kind = config_finding_type(change.key_path, change.change_type)
        upsert_finding(
            session,
            organization_id=organization_id,
            project_id=project_id,
            fingerprint=finding_fingerprint(
                kind.value, f"{repo_name}|{path}|{change.key_path}|{change.change_type}|{commit.sha}"
            ),
            finding_type=kind.value,
            title=f"{path} {change.key_path} {change.change_type}",
            description=(
                f"Configuration key {change.key_path} in {path} was {change.change_type}. "
                "The value is stored only as a salted hash."
            ),
            severity=scored.severity,
            confidence=scored.confidence,
            impact_score=scored.impact,
            risk_score=scored.risk,
            evidence_class="verified",
            policy_rationale=None,
            acl_resource_type="repository",
            acl_resource_id=repo_name,
            metadata={"path": path, "key_path": change.key_path, "change_type": change.change_type},
            evidence_id=evidence_id,
        )


def _ingest_pom(
    session: Session,
    *,
    organization_id: UUID,
    project_id: UUID,
    repo_name: str,
    path: str,
    previous_text: str,
    current_text: str,
    commit: GitCommit,
    evidence_id: UUID,
    service_tier: str,
    graph: PostgresGraphStore,
    repo_node: UUID,
    ecosystem: str,
) -> None:
    changes = diff_dependencies(
        parse_manifest(path, previous_text),
        parse_manifest(path, current_text),
    )
    for coord, old_version, new_version in changes:
        if old_version and new_version:
            semver = version_change_class(old_version, new_version)
        elif new_version is None:
            semver = "removed"
        else:
            semver = "added"
        upsert_event(
            session,
            organization_id=organization_id,
            project_id=project_id,
            source_type="git",
            event_type="DEPENDENCY_CHANGED",
            resource_type="dependency",
            resource_id=f"{repo_name}:{coord}",
            event_timestamp=commit.authored_at,
            actor=commit.author,
            title=f"{coord} {old_version or 'none'} -> {new_version or 'none'}",
            attributes={
                "coordinate": coord,
                "previous_version": old_version,
                "new_version": new_version,
                "change_class": semver,
                "path": path,
                "ecosystem": ecosystem,
            },
            source_revision=commit.sha,
            evidence_id=evidence_id,
            acl_resource_type="repository",
            acl_resource_id=repo_name,
        )
        scored = score_change(
            repositories=1,
            services=1,
            dependency_change=semver,
            service_tier=service_tier,
            kinds={"code"},
            teams=1,
            confidence=CONFIDENCE_DIRECT,
        )
        upsert_finding(
            session,
            organization_id=organization_id,
            project_id=project_id,
            fingerprint=finding_fingerprint(
                FindingType.DEPENDENCY_VERSION_CHANGED.value,
                f"{repo_name}|{coord}|{old_version}|{new_version}",
            ),
            finding_type=FindingType.DEPENDENCY_VERSION_CHANGED.value,
            title=f"{coord} changed from {old_version or 'none'} to {new_version or 'none'}",
            description=(
                f"Direct {ecosystem} dependency {coord} in {path} changed "
                f"from {old_version or 'absent'} to {new_version or 'absent'} ({semver})."
            ),
            severity=scored.severity,
            confidence=scored.confidence,
            impact_score=scored.impact,
            risk_score=scored.risk,
            evidence_class="verified",
            policy_rationale=None,
            acl_resource_type="repository",
            acl_resource_id=repo_name,
            metadata={"coordinate": coord, "previous_version": old_version, "new_version": new_version},
            evidence_id=evidence_id,
        )
        library = graph.upsert_node(
            session,
            organization_id=organization_id,
            kind="library",
            natural_key=f"library:{coord}",
            label=coord,
            acl_resource_type="repository",
            acl_resource_id=repo_name,
            attributes={"version": new_version or old_version},
        )
        graph.add_edge(
            session,
            src_id=repo_node,
            dst_id=library,
            kind="USES",
            provenance="observed",
            confidence=100,
            source_revision=commit.sha,
            evidence_id=evidence_id,
        )
