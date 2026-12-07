"""Minimal Maven dependency version diff used by Change Radar.

The full dependency-intelligence module is a later milestone. Change Radar still
needs to notice a direct version change in pom.xml.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_DEPENDENCY = re.compile(
    r"<groupId>\s*([^<]+?)\s*</groupId>\s*"
    r"<artifactId>\s*([^<]+?)\s*</artifactId>\s*"
    r"<version>\s*([^<]+?)\s*</version>",
    re.MULTILINE,
)


@dataclass(frozen=True)
class DependencyCoord:
    group_id: str
    artifact_id: str
    version: str

    @property
    def key(self) -> str:
        return f"{self.group_id}:{self.artifact_id}"


def parse_direct_dependencies(pom_xml: str) -> dict[str, DependencyCoord]:
    found: dict[str, DependencyCoord] = {}
    for group_id, artifact_id, version in _DEPENDENCY.findall(pom_xml):
        coord = DependencyCoord(group_id.strip(), artifact_id.strip(), version.strip())
        found[coord.key] = coord
    return found


def diff_dependencies(
    previous: dict[str, DependencyCoord],
    current: dict[str, DependencyCoord],
) -> list[tuple[str, str | None, str | None]]:
    changes: list[tuple[str, str | None, str | None]] = []
    for key in sorted(set(previous) | set(current)):
        old = previous.get(key)
        new = current.get(key)
        old_version = old.version if old else None
        new_version = new.version if new else None
        if old_version != new_version:
            changes.append((key, old_version, new_version))
    return changes
