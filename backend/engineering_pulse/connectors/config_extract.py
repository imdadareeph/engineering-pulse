"""Configuration extraction.

Value-changed detection stores a salted hash of each value and never the value.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import yaml

from engineering_pulse.util import hmac_sha256

CONFIG_FILENAMES = {
    "application.yml",
    "application.yaml",
    "application.properties",
}

_SENSITIVE = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[-_]?key|credential|private[-_]?key)"
)


@dataclass(frozen=True)
class ConfigChange:
    key_path: str
    change_type: str
    value_hash: str | None
    previous_value_hash: str | None
    sensitive: bool


def is_config_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    if name in CONFIG_FILENAMES or name.endswith(".properties"):
        return True
    return name.startswith("application-") and name.endswith((".yml", ".yaml"))


def config_profile(path: str) -> str:
    """Profile name from ``application.yml`` (default) or ``application-<profile>.yml``."""
    name = path.rsplit("/", 1)[-1].lower()
    for suffix in (".yml", ".yaml", ".properties"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    if name == "application":
        return "default"
    prefix = "application-"
    if name.startswith(prefix) and len(name) > len(prefix):
        return name[len(prefix) :]
    return "default"


def is_sensitive_key(key_path: str) -> bool:
    return _SENSITIVE.search(key_path) is not None


def parse_properties(text: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("!"):
            continue
        if "=" in stripped:
            key, value = stripped.split("=", 1)
        elif ":" in stripped:
            key, value = stripped.split(":", 1)
        else:
            continue
        parsed[key.strip()] = value.strip()
    return parsed


def flatten_yaml(node: Any, prefix: str = "") -> dict[str, str]:
    if isinstance(node, dict):
        flat: dict[str, str] = {}
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            flat.update(flatten_yaml(value, path))
        return flat
    if isinstance(node, list):
        return {prefix: json.dumps(node, sort_keys=True, default=str)}
    if node is None:
        return {prefix: ""} if prefix else {}
    return {prefix: str(node)} if prefix else {}


def parse_config(path: str, text: str) -> dict[str, str]:
    if path.endswith((".yml", ".yaml")):
        loaded = yaml.safe_load(text) if text.strip() else {}
        if loaded is None:
            return {}
        if not isinstance(loaded, dict):
            return {".": str(loaded)}
        return flatten_yaml(loaded)
    return parse_properties(text)


def diff_config_maps(
    previous: dict[str, str],
    current: dict[str, str],
    *,
    salt: str,
) -> list[ConfigChange]:
    changes: list[ConfigChange] = []
    for key in sorted(set(previous) | set(current)):
        sensitive = is_sensitive_key(key)
        if key not in previous:
            changes.append(
                ConfigChange(
                    key_path=key,
                    change_type="added",
                    value_hash=hmac_sha256(current[key], salt),
                    previous_value_hash=None,
                    sensitive=sensitive,
                )
            )
        elif key not in current:
            changes.append(
                ConfigChange(
                    key_path=key,
                    change_type="removed",
                    value_hash=None,
                    previous_value_hash=hmac_sha256(previous[key], salt),
                    sensitive=sensitive,
                )
            )
        elif previous[key] != current[key]:
            changes.append(
                ConfigChange(
                    key_path=key,
                    change_type="value_changed",
                    value_hash=hmac_sha256(current[key], salt),
                    previous_value_hash=hmac_sha256(previous[key], salt),
                    sensitive=sensitive,
                )
            )
    return changes
