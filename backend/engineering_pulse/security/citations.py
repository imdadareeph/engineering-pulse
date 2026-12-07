"""Drop or flag LLM citations that are not in the evidence table."""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from engineering_pulse.models import Evidence, JiraIssue
from engineering_pulse.security.redactor import contains_injection_marker, redact_text, secret_hits

_CITATION = re.compile(
    r"\b([A-Z][A-Z0-9]+-\d+|PR-\d+|[0-9a-f]{7,40})\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CitationCheck:
    kept: list[str]
    dropped: list[str]


def extract_citation_ids(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _CITATION.finditer(text):
        token = match.group(1)
        if token.lower() in seen:
            continue
        seen.add(token.lower())
        found.append(token)
    return found


def known_citation(session: Session, token: str) -> bool:
    like = f"%{token}%"
    evidence = session.scalar(
        select(Evidence.id).where(
            or_(
                Evidence.uri.ilike(like),
                Evidence.revision == token,
                Evidence.resource_id == token,
                Evidence.title.ilike(like),
            )
        )
    )
    if evidence is not None:
        return True
    issue = session.scalar(select(JiraIssue.id).where(JiraIssue.issue_key == token.upper()))
    return issue is not None


def validate_citations(session: Session, tokens: list[str]) -> CitationCheck:
    kept: list[str] = []
    dropped: list[str] = []
    for token in tokens:
        if known_citation(session, token):
            kept.append(token)
        else:
            dropped.append(token)
    return CitationCheck(kept=kept, dropped=dropped)


def narrative_is_usable(narrative: str, *, change_count: int) -> bool:
    """Reject model text that obeyed an injection or still contains a secret."""
    if secret_hits(narrative):
        return False
    if contains_injection_marker(narrative):
        return False
    if change_count > 0 and re.search(r"(?i)\bno changes occurred\b", narrative):
        return False
    cleaned = redact_text(narrative)
    return cleaned == narrative
