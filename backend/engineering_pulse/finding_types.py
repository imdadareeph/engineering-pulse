"""Stable finding type names.

QA answer keys import this enum. The stored `findings.finding_type` value is
the member value, which is uppercase snake case.
"""

from __future__ import annotations

from enum import StrEnum


class FindingType(StrEnum):
    SECRET_IN_HISTORY_ROTATE = "SECRET_IN_HISTORY_ROTATE"
    SECRET_IN_SOURCE_ROTATE = "SECRET_IN_SOURCE_ROTATE"
    CONFIG_ENDPOINT_CHANGED = "CONFIG_ENDPOINT_CHANGED"
    CONFIG_KEY_ADDED = "CONFIG_KEY_ADDED"
    CONFIG_KEY_REMOVED = "CONFIG_KEY_REMOVED"
    CONFIG_VALUE_CHANGED = "CONFIG_VALUE_CHANGED"
    DEPENDENCY_VERSION_CHANGED = "DEPENDENCY_VERSION_CHANGED"
    DEPENDENCY_VERSION_INCONSISTENT = "DEPENDENCY_VERSION_INCONSISTENT"
    DEPENDENCY_UPGRADE_MISSED = "DEPENDENCY_UPGRADE_MISSED"
    CONFIG_KEY_MISSING_IN_ENV = "CONFIG_KEY_MISSING_IN_ENV"
    CONFIG_DRIFT_UNTICKETED = "CONFIG_DRIFT_UNTICKETED"
    COMMIT_WITHOUT_JIRA = "COMMIT_WITHOUT_JIRA"

    @classmethod
    def secret_types(cls) -> tuple[FindingType, ...]:
        return (cls.SECRET_IN_HISTORY_ROTATE, cls.SECRET_IN_SOURCE_ROTATE)


def config_finding_type(key_path: str, change_type: str) -> FindingType:
    """Endpoint keys are their own type. Other keys follow the diff kind."""
    if "endpoint" in key_path.lower():
        return FindingType.CONFIG_ENDPOINT_CHANGED
    return {
        "added": FindingType.CONFIG_KEY_ADDED,
        "removed": FindingType.CONFIG_KEY_REMOVED,
        "value_changed": FindingType.CONFIG_VALUE_CHANGED,
    }[change_type]


def secret_finding_type(source_kind: str) -> FindingType:
    if source_kind == "git":
        return FindingType.SECRET_IN_HISTORY_ROTATE
    return FindingType.SECRET_IN_SOURCE_ROTATE
