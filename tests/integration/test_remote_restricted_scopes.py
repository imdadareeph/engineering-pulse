"""Restricted scopes leave the machine as counts unless they are named."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session
from tests.integration.test_answer_key import _radar

pytest_plugins = ["tests.integration.test_m2_drift_acceptance"]

from engineering_pulse.llm.ollama import build_model  # noqa: E402

VAULT = "svc-vault"
SUMMARY = json.dumps(
    {"summary": "Several commits landed across repositories.", "highlights": [], "cited_ids": []}
)


def _vault_shas(session: Session) -> list[str]:
    rows = session.execute(
        text(
            "SELECT resource_id FROM engineering_events WHERE acl_resource_id = :vault AND event_type = 'COMMIT'"
        ),
        {"vault": VAULT},
    ).all()
    return [str(row[0]) for row in rows]


def _run(
    session: Session,
    provider: str,
    base_url: str,
    monkeypatch: pytest.MonkeyPatch,
    principal: str = "qa-security",
) -> tuple[str, list[str]]:
    bodies: list[str] = []
    scopes: list[str] = []
    if provider != "ollama":
        monkeypatch.setenv("PULSE_OPENAI_API_KEY", "sk-" + ("c" * 24))

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content.decode())
        if provider == "ollama":
            return httpx.Response(200, json={"message": {"content": SUMMARY}})
        return httpx.Response(200, json={"choices": [{"message": {"content": SUMMARY}}]})

    def audit(**kwargs: Any) -> None:
        scopes.extend(kwargs["detail"]["scopes_sent_in_full"])

    model = build_model(
        provider,
        "m",
        base_url,
        allow_remote=provider != "ollama",
        transport=httpx.MockTransport(handler),
        audit=audit,
    )
    _radar(session, principal, model)
    assert bodies, provider
    return bodies[0], scopes


def test_only_named_restricted_scopes_are_sent_in_full(m2: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    session: Session = m2["session"]
    shas = _vault_shas(session)
    assert shas
    monkeypatch.delenv("PULSE_REMOTE_RESTRICTED_DETAIL_SCOPES", raising=False)
    hidden, hidden_scopes = _run(session, "openai", "https://api.openai.com", monkeypatch)
    assert VAULT not in hidden
    assert "vault.audit.topic" not in hidden
    assert "PAGE-2" not in hidden
    for sha in shas:
        assert sha not in hidden
    assert VAULT not in hidden_scopes

    monkeypatch.setenv("PULSE_REMOTE_RESTRICTED_DETAIL_SCOPES", VAULT)
    opened, opened_scopes = _run(session, "openai", "https://api.openai.com", monkeypatch)
    assert "vault.audit.topic" in opened
    assert any(sha in opened for sha in shas)
    assert VAULT in opened_scopes
    dev_body, _dev_scopes = _run(session, "openai", "https://api.openai.com", monkeypatch, "qa-dev")
    assert VAULT not in dev_body
    assert "vault.audit.topic" not in dev_body

    local, local_scopes = _run(session, "ollama", "http://127.0.0.1:11434", monkeypatch)
    assert "vault.audit.topic" in local
    assert VAULT in local_scopes
