"""Drop or flag LLM citations that are not in the evidence table."""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from engineering_pulse.models import ConfluencePage, Evidence, JiraIssue
from engineering_pulse.security.acl import visible_resource_keys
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


def _visible(session: Session, principal_id: UUID, resource_type: str, resource_id: str) -> bool:
    return f"{resource_type}:{resource_id}" in visible_resource_keys(session, principal_id)


def known_citation(session: Session, token: str, principal_id: UUID) -> bool:
    """Exact id match against evidence this caller is allowed to see.

    Substring matches are rejected so a public id cannot reveal a longer
    restricted id, and a restricted id never counts as a citation.
    """
    issue = session.scalar(select(JiraIssue).where(JiraIssue.issue_key == token.upper()))
    if issue is not None and _visible(session, principal_id, issue.acl_resource_type, issue.acl_resource_id):
        return token.upper() == issue.issue_key
    page = session.scalar(select(ConfluencePage).where(ConfluencePage.page_id == token))
    if page is not None and _visible(session, principal_id, page.acl_resource_type, page.acl_resource_id):
        return True
    rows = session.scalars(
        select(Evidence).where(
            or_(
                Evidence.resource_id == token,
                Evidence.revision == token,
                Evidence.uri == token,
            )
        )
    ).all()
    return any(_visible(session, principal_id, row.acl_resource_type, row.acl_resource_id) for row in rows)


def citation_is_hidden(session: Session, token: str, principal_id: UUID) -> bool:
    """True when the id exists and this caller is not allowed to see it."""
    issue = session.scalar(select(JiraIssue).where(JiraIssue.issue_key == token.upper()))
    if issue is not None and not _visible(session, principal_id, issue.acl_resource_type, issue.acl_resource_id):
        return True
    page = session.scalar(select(ConfluencePage).where(ConfluencePage.page_id == token))
    if page is not None and not _visible(session, principal_id, page.acl_resource_type, page.acl_resource_id):
        return True
    rows = session.scalars(
        select(Evidence).where(
            or_(
                Evidence.resource_id == token,
                Evidence.revision == token,
                Evidence.uri == token,
            )
        )
    ).all()
    if rows and not any(_visible(session, principal_id, row.acl_resource_type, row.acl_resource_id) for row in rows):
        return True
    return False


def validate_citations(session: Session, tokens: list[str], principal_id: UUID) -> CitationCheck:
    kept: list[str] = []
    dropped: list[str] = []
    for token in tokens:
        if known_citation(session, token, principal_id):
            kept.append(token)
        else:
            dropped.append(token)
    return CitationCheck(kept=kept, dropped=dropped)


def narrative_contains_hidden_id(session: Session, principal_id: UUID, narrative: str) -> bool:
    return any(citation_is_hidden(session, token, principal_id) for token in extract_citation_ids(narrative))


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
