"""Pure drift rules.

`DEPENDENCY_VERSION_INCONSISTENT` is computed separately from the latest
declaration of each coordinate. These rules only describe upgrades that a
repo missed, config keys absent from one profile, and value-hash differences
that no Jira key explains. They do not judge whether a Confluence page is stale.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from engineering_pulse.scoring import version_is_newer, version_key

_ENDPOINT_MARKERS = ("endpoint", "host", "url")


@dataclass(frozen=True)
class DependencyPoint:
    repository: str
    coordinate: str
    version: str
    previous_version: str | None
    revision: str
    evidence_id: str
    observed_at: datetime
    jira_keys: tuple[str, ...]
    pull_requests: tuple[str, ...]


@dataclass(frozen=True)
class MissedUpgrade:
    coordinate: str
    repository: str
    current_version: str
    upgraded_version: str
    current_evidence_id: str
    current_revision: str
    upgrade_repositories: tuple[str, ...]
    upgrade_revisions: tuple[str, ...]
    upgrade_evidence_ids: tuple[str, ...]
    jira_keys: tuple[str, ...]
    pull_requests: tuple[str, ...]
    observed_at: datetime


@dataclass(frozen=True)
class ConfigKeyState:
    repository: str
    profile: str
    key_path: str
    value_hash: str
    revision: str
    evidence_id: str
    observed_at: datetime
    jira_keys: tuple[str, ...]


@dataclass(frozen=True)
class MissingKey:
    repository: str
    profile: str
    key_path: str
    present_repository: str
    present_profile: str
    present_evidence_id: str
    present_revision: str
    anchor_evidence_id: str
    observed_at: datetime
    shared_service: bool


@dataclass(frozen=True)
class UnticketedDrift:
    repository: str
    profile: str
    key_path: str
    value_hash: str
    other_repository: str
    other_profile: str
    other_value_hash: str
    revision: str
    evidence_id: str
    other_evidence_id: str
    observed_at: datetime
    endpoint_or_host: bool


def missed_upgrades(points: list[DependencyPoint]) -> list[MissedUpgrade]:
    """Repos still older than a version some other repo upgraded to.

    A coordinate that merely disagrees, with no commit that moved an older
    version forward, is not a missed upgrade.
    """
    grouped: dict[str, list[DependencyPoint]] = {}
    for point in points:
        grouped.setdefault(point.coordinate, []).append(point)
    found: list[MissedUpgrade] = []
    for coordinate, rows in grouped.items():
        upgrades = [
            row
            for row in rows
            if row.previous_version is not None and version_is_newer(row.previous_version, row.version)
        ]
        if not upgrades:
            continue
        target_version = max(upgrades, key=lambda row: version_key(row.version)).version
        landed = [row for row in upgrades if row.version == target_version]
        latest: dict[str, DependencyPoint] = {}
        for row in rows:
            current = latest.get(row.repository)
            if current is None or (row.observed_at, row.revision) >= (current.observed_at, current.revision):
                latest[row.repository] = row
        upgrade_repos = tuple(sorted({row.repository for row in landed}))
        observed_at = max(row.observed_at for row in landed)
        for repository in sorted(latest):
            current = latest[repository]
            if not version_is_newer(current.version, target_version):
                continue
            found.append(
                MissedUpgrade(
                    coordinate=coordinate,
                    repository=repository,
                    current_version=current.version,
                    upgraded_version=target_version,
                    current_evidence_id=current.evidence_id,
                    current_revision=current.revision,
                    upgrade_repositories=upgrade_repos,
                    upgrade_revisions=tuple(sorted({row.revision for row in landed})),
                    upgrade_evidence_ids=tuple(sorted({row.evidence_id for row in landed})),
                    jira_keys=tuple(sorted({key for row in landed for key in row.jira_keys})),
                    pull_requests=tuple(sorted({pull for row in landed for pull in row.pull_requests})),
                    observed_at=observed_at,
                )
            )
    return found


def _latest_keys(states: list[ConfigKeyState]) -> dict[tuple[str, str, str], ConfigKeyState]:
    latest: dict[tuple[str, str, str], ConfigKeyState] = {}
    for state in states:
        key = (state.repository, state.profile, state.key_path)
        current = latest.get(key)
        if current is None or (state.observed_at, state.revision) >= (current.observed_at, current.revision):
            latest[key] = state
    return latest


def _profile_times(states: list[ConfigKeyState]) -> dict[tuple[str, str], datetime]:
    times: dict[tuple[str, str], datetime] = {}
    for state in states:
        key = (state.repository, state.profile)
        current = times.get(key)
        if current is None or state.observed_at > current:
            times[key] = state.observed_at
    return times


def _service_hashes(latest: dict[tuple[str, str, str], ConfigKeyState]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for (repository, profile, key_path), state in latest.items():
        if profile == "default" and key_path == "service.id":
            hashes[repository] = state.value_hash
    return hashes


def _is_endpoint(key_path: str) -> bool:
    lowered = key_path.lower()
    return any(marker in lowered for marker in _ENDPOINT_MARKERS)


def missing_keys(states: list[ConfigKeyState]) -> list[MissingKey]:
    """Keys present in one profile and absent in another.

    Profiles are `application.yml` (`default`) and `application-<name>`.
    Repositories that share the salted hash of `service.id` in the default
    profile are compared on the profiles both of them have.
    """
    latest = _latest_keys(states)
    profile_times = _profile_times(states)
    profile_evidence: dict[tuple[str, str], str] = {}
    for state in states:
        key = (state.repository, state.profile)
        current = profile_evidence.get(key)
        if current is None or state.observed_at >= profile_times[key]:
            profile_evidence[key] = state.evidence_id
    profiles: dict[str, set[str]] = {}
    keys_by_profile: dict[tuple[str, str], set[str]] = {}
    for repository, profile, key_path in latest:
        profiles.setdefault(repository, set()).add(profile)
        keys_by_profile.setdefault((repository, profile), set()).add(key_path)

    found: list[MissingKey] = []
    seen: set[tuple[str, str, str, str]] = set()

    def add(
        repository: str,
        profile: str,
        key_path: str,
        present: ConfigKeyState,
        *,
        shared_service: bool,
    ) -> None:
        identity = (repository, profile, key_path, present.repository)
        if identity in seen:
            return
        if (repository, profile, key_path) in latest:
            return
        seen.add(identity)
        profile_time = profile_times.get((repository, profile), present.observed_at)
        found.append(
            MissingKey(
                repository=repository,
                profile=profile,
                key_path=key_path,
                present_repository=present.repository,
                present_profile=present.profile,
                present_evidence_id=present.evidence_id,
                present_revision=present.revision,
                anchor_evidence_id=profile_evidence.get((repository, profile), present.evidence_id),
                observed_at=max(present.observed_at, profile_time),
                shared_service=shared_service,
            )
        )

    for repository, repo_profiles in sorted(profiles.items()):
        if len(repo_profiles) < 2:
            continue
        reference = "default" if "default" in repo_profiles else sorted(repo_profiles)[0]
        for profile in sorted(repo_profiles):
            if profile == reference:
                continue
            reference_keys = keys_by_profile.get((repository, reference), set())
            profile_keys = keys_by_profile.get((repository, profile), set())
            for key_path in sorted(reference_keys - profile_keys):
                add(
                    repository,
                    profile,
                    key_path,
                    latest[(repository, reference, key_path)],
                    shared_service=False,
                )
            for key_path in sorted(profile_keys - reference_keys):
                add(
                    repository,
                    reference,
                    key_path,
                    latest[(repository, profile, key_path)],
                    shared_service=False,
                )

    services = _service_hashes(latest)
    grouped: dict[str, list[str]] = {}
    for repository, digest in services.items():
        grouped.setdefault(digest, []).append(repository)
    for repositories in grouped.values():
        if len(repositories) < 2:
            continue
        ordered = sorted(repositories)
        shared_profiles: set[str] = set()
        for repository in ordered:
            shared_profiles.update(profiles.get(repository, set()))
        for profile in sorted(shared_profiles):
            holders = [repository for repository in ordered if profile in profiles.get(repository, set())]
            if len(holders) < 2:
                continue
            for left in holders:
                for right in holders:
                    if left == right:
                        continue
                    left_keys = keys_by_profile.get((left, profile), set())
                    right_keys = keys_by_profile.get((right, profile), set())
                    for key_path in sorted(left_keys - right_keys):
                        add(
                            right,
                            profile,
                            key_path,
                            latest[(left, profile, key_path)],
                            shared_service=True,
                        )
    return found


def unticketed_drifts(states: list[ConfigKeyState]) -> list[UnticketedDrift]:
    """Same key, different salted hashes, and the newer commit has no Jira key.

    Endpoint, host, and url keys use this same rule. A newer commit that
    already names a Jira key is explained and is not emitted.
    """
    latest = _latest_keys(states)
    services = _service_hashes(latest)
    by_key: dict[str, list[ConfigKeyState]] = {}
    for state in latest.values():
        by_key.setdefault(state.key_path, []).append(state)

    found: dict[tuple[str, str, str], UnticketedDrift] = {}
    for key_path, rows in by_key.items():
        for left in rows:
            for right in rows:
                if left.value_hash == right.value_hash:
                    continue
                same_repo = left.repository == right.repository and left.profile != right.profile
                same_service = (
                    left.profile == right.profile
                    and left.repository != right.repository
                    and services.get(left.repository) is not None
                    and services.get(left.repository) == services.get(right.repository)
                )
                if not same_repo and not same_service:
                    continue
                if (left.observed_at, left.revision) >= (right.observed_at, right.revision):
                    newer, older = left, right
                else:
                    newer, older = right, left
                if newer.jira_keys:
                    continue
                identity = (newer.repository, newer.profile, key_path)
                candidate = UnticketedDrift(
                    repository=newer.repository,
                    profile=newer.profile,
                    key_path=key_path,
                    value_hash=newer.value_hash,
                    other_repository=older.repository,
                    other_profile=older.profile,
                    other_value_hash=older.value_hash,
                    revision=newer.revision,
                    evidence_id=newer.evidence_id,
                    other_evidence_id=older.evidence_id,
                    observed_at=newer.observed_at,
                    endpoint_or_host=_is_endpoint(key_path),
                )
                current = found.get(identity)
                other_key = (older.repository, older.profile)
                current_key = None if current is None else (current.other_repository, current.other_profile)
                if current is None or (current_key is not None and other_key < current_key):
                    found[identity] = candidate
    return [found[key] for key in sorted(found)]
