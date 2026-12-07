"""Dependency manifests beyond the Maven parser.

Gradle and package.json use the same coordinate shape as Maven so the event
model stays one `DEPENDENCY_CHANGED` stream. npm ranges keep the first
numeric version (`^1.2.3` becomes `1.2.3`).
"""

from __future__ import annotations

import json
import re

from engineering_pulse.connectors.maven import DependencyCoord, parse_direct_dependencies

_GRADLE = re.compile(
    r"""(?ix)
    \b(?:implementation|api|compileonly|runtimeonly|compile)
    \s*
    \(?
    \s*
    ['\"]
    ([A-Za-z0-9_.-]+)
    :
    ([A-Za-z0-9_.-]+)
    :
    ([A-Za-z0-9_.+\-]+)
    ['\"]
    """
)
_NPM_VERSION = re.compile(r"(\d+(?:\.\d+)*)")
_MANIFESTS = {
    "pom.xml": "maven",
    "build.gradle": "gradle",
    "build.gradle.kts": "gradle",
    "package.json": "npm",
}


def manifest_ecosystem(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1].lower()
    return _MANIFESTS.get(name)


def is_dependency_manifest(path: str) -> bool:
    return manifest_ecosystem(path) is not None


def parse_gradle_dependencies(text: str) -> dict[str, DependencyCoord]:
    found: dict[str, DependencyCoord] = {}
    for group_id, artifact_id, version in _GRADLE.findall(text):
        coord = DependencyCoord(group_id.strip(), artifact_id.strip(), version.strip())
        found[coord.key] = coord
    return found


def parse_package_json(text: str) -> dict[str, DependencyCoord]:
    if not text.strip():
        return {}
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError:
        return {}
    if not isinstance(loaded, dict):
        return {}
    found: dict[str, DependencyCoord] = {}
    for section in ("dependencies", "devDependencies"):
        block = loaded.get(section) or {}
        if not isinstance(block, dict):
            continue
        for name, raw_version in block.items():
            if not isinstance(name, str) or not isinstance(raw_version, str):
                continue
            match = _NPM_VERSION.search(raw_version)
            if match is None:
                continue
            coord = DependencyCoord("npm", name.strip(), match.group(1))
            found[coord.key] = coord
    return found


def parse_manifest(path: str, text: str) -> dict[str, DependencyCoord]:
    ecosystem = manifest_ecosystem(path)
    if ecosystem == "maven":
        return parse_direct_dependencies(text)
    if ecosystem == "gradle":
        return parse_gradle_dependencies(text)
    if ecosystem == "npm":
        return parse_package_json(text)
    return {}
