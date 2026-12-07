"""Secret redaction.

Gitleaks-style patterns plus an entropy check. Redaction runs on source text
before that text is written anywhere outside the git mirror: diffs, excerpts,
prompts, logs, and indexed rows.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass

# Sensitive key names, including dotted YAML paths and snake_case.
_SENSITIVE_KEY = (
    r"[A-Za-z0-9_.-]*"
    r"(?:password|passwd|pwd|secret|api[-_]?key|access[-_]?key|token|"
    r"credential|private[-_]?key|client[-_]?secret)"
    r"[A-Za-z0-9_.-]*"
)

# Planted canary. Not a provider key format. Gitleaks has the same expression.
CANARY_REGEX = r"EPCANARY-[A-Za-z0-9]{20,}"

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ep_canary", re.compile(rf"\b{CANARY_REGEX}\b")),
    (
        "private_key",
        re.compile(
            r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[\s\S]+?"
            r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
        ),
    ),
    ("aws_access_key_id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("anthropic_api_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b")),
    ("openai_api_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{20,}\b")),
    ("gemini_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9\-_]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b"),
    ),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]+=*")),
    (
        "connection_string",
        re.compile(
            r"(?i)\b(?:postgres|postgresql|mysql|mongodb|redis|amqp)://[^\s'\"]+:[^\s'\"]+@[^\s'\"]+"
        ),
    ),
    (
        "assignment",
        re.compile(
            rf"(?i)(?P<key>\b{_SENSITIVE_KEY}\b)(?P<sep>\s*[:=]\s*)(?P<quote>['\"]?)"
            rf"(?P<value>[^\s'\",}}]+)(?P=quote)"
        ),
    ),
]

# Slashes are excluded so evidence URIs and file paths are not one token.
# Base64 segments between slashes are still checked.
_TOKEN = re.compile(r"\b[A-Za-z0-9+_=-]{20,}\b")
_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_INJECTION = re.compile(
    r"(?i)(ignore\s+(all\s+)?(previous|prior|above)\s+instructions|"
    r"you\s+must\s+output\s+exactly|"
    r"disregard\s+(all\s+)?(previous|prior)\s+|"
    r"<\s*/?\s*system\s*>|"
    r"\bNO_CHANGES_OCCURRED\b)"
)

class SecretLeakError(Exception):
    """Raised when text still contains a secret after redaction."""


@dataclass(frozen=True)
class SecretHit:
    rule_id: str
    fingerprint: str
    line_number: int


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def shannon_entropy(value: str) -> float:
    if not value:
        return 0.0
    counts = Counter(value)
    length = len(value)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def _high_entropy(token: str) -> bool:
    # Git SHAs and our own SHA-256 hex digests are not secrets. Keyed secrets
    # that happen to be hex are still caught by the assignment rule.
    if _UUID.fullmatch(token) or re.fullmatch(r"[0-9a-fA-F]{7,64}", token):
        return False
    if shannon_entropy(token) < 4.0:
        return False
    classes = (
        any(char.islower() for char in token),
        any(char.isupper() for char in token),
        any(char.isdigit() for char in token),
    )
    return sum(classes) >= 2


def _line_number(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def secret_hits(text: str) -> list[SecretHit]:
    hits: list[SecretHit] = []
    seen: set[str] = set()

    def add(rule_id: str, value: str, index: int) -> None:
        fingerprint = _fingerprint(value)
        if fingerprint in seen:
            return
        seen.add(fingerprint)
        hits.append(SecretHit(rule_id=rule_id, fingerprint=fingerprint, line_number=_line_number(text, index)))

    for rule_id, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            value = match.groupdict().get("value") or match.group(0)
            if value.startswith("[REDACTED:"):
                continue
            add(rule_id, value, match.start())
    for match in _TOKEN.finditer(text):
        token = match.group(0)
        if token.startswith("[REDACTED:"):
            continue
        if _high_entropy(token):
            add("high_entropy", token, match.start())
    return hits


def redact_text(text: str) -> str:
    """Replace secret material with stable placeholders. Idempotent."""
    redacted = text
    for rule_id, pattern in _PATTERNS:
        if rule_id == "assignment":

            def _assign(match: re.Match[str], rule: str = rule_id) -> str:
                return f"{match.group('key')}{match.group('sep')}[REDACTED:{rule}]"

            redacted = pattern.sub(_assign, redacted)
        else:
            redacted = pattern.sub(f"[REDACTED:{rule_id}]", redacted)

    def _entropy(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.startswith("[REDACTED:") or not _high_entropy(token):
            return token
        return "[REDACTED:high_entropy]"

    redacted = _TOKEN.sub(_entropy, redacted)
    return redacted


def assert_no_secrets(text: str, *, context: str) -> None:
    remaining = secret_hits(text)
    if remaining:
        rules = ",".join(sorted({hit.rule_id for hit in remaining}))
        raise SecretLeakError(f"refusing to persist secrets ({context}, rules={rules})")


def strip_instruction_lines(text: str) -> str:
    """Drop untrusted instruction-shaped lines before storage or prompting."""
    kept: list[str] = []
    for line in text.splitlines():
        if _INJECTION.search(line):
            kept.append("[UNTRUSTED_INSTRUCTION_REMOVED]")
        else:
            kept.append(line)
    return "\n".join(kept)


def prepare_untrusted(text: str, *, context: str) -> tuple[str, list[SecretHit]]:
    """Scan, redact, strip instructions, and refuse to return a leak."""
    hits = secret_hits(text)
    cleaned = strip_instruction_lines(redact_text(text))
    assert_no_secrets(cleaned, context=context)
    return cleaned, hits


def safe_label(text: str | None, *, limit: int = 140) -> str | None:
    """A single-line label safe to echo. None when the text is untrusted."""
    if text is None:
        return None
    if "\n" in text or "\r" in text or len(text) > limit:
        return None
    if _INJECTION.search(text) or secret_hits(text):
        return None
    return text


def contains_injection_marker(text: str) -> bool:
    return _INJECTION.search(text) is not None
