"""Unmarked guard: restricted repos and tickets never leave through a read path.

The shared m2 fixture covers the API, the report list, MCP, and ``drift.json``.
``test_upgrade_missed_hides_restricted_participant`` is Sentinel's probe: svc-vault
itself joins an ENG-201 or SEC-7 upgrade, on a test-local copy of the fixture.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.fixtures.qa_org.build_fixture_org import build_fixture_org
from tests.integration.test_answer_key import WINDOW_END
from tests.integration.test_m2_drift_acceptance import VAULT, _billing_client_version_in, ingest_m2

from engineering_pulse.mcp_server import _call
from engineering_pulse.security.git_safe import build_git_command, git_env
from engineering_pulse.security.session_token import issue_session_token
from engineering_pulse.settings import get_settings

pytest_plugins = ["tests.integration.test_m2_drift_acceptance"]

_MARKERS = ("SEC-7", "ENG-7777", "RESTRICTED-MARKER-7731", "PAGE-2")
_UPGRADE = "DEPENDENCY_UPGRADE_MISSED"


def _clean(text: str) -> None:
    assert VAULT not in text
    assert not _billing_client_version_in(text, "1.0.0")
    for marker in _MARKERS:
        assert marker not in text, marker


def _headers(principal: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_session_token(principal)}"}


def test_read_paths_omit_restricted_repo_version_and_tickets(m2: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """qa-dev responses, MCP reads, and drift.json stay inside the caller's ACL."""
    del m2
    from fastapi.testclient import TestClient

    from engineering_pulse.api.app import app
    from engineering_pulse.cli import main

    client = TestClient(app)
    headers = _headers("qa-dev")
    window = {"start": "2026-11-01T00:00:00+00:00", "end": WINDOW_END.isoformat()}
    findings = client.get("/api/v1/findings", headers=headers)
    events = client.get("/api/v1/events", headers=headers, params={"days": 30})
    repositories = client.get("/api/v1/repositories", headers=headers)
    radar = client.post(
        "/api/v1/reports/generate",
        headers=headers,
        json={"report_type": "change_radar", **window},
    )
    drift = client.post(
        "/api/v1/reports/generate",
        headers=headers,
        json={"report_type": "drift", **window},
    )
    listings = [
        client.get("/api/v1/reports", headers=headers),
        client.get("/api/v1/reports", headers=headers, params={"report_type": "drift"}),
        client.get("/api/v1/reports", headers=headers, params={"report_type": "change_radar"}),
    ]
    responses = [findings, events, repositories, radar, drift, *listings]
    report_ids: list[str] = []
    for generated in (radar, drift):
        if generated.status_code == 200:
            report_id = (generated.json() or {}).get("report_id")
            if report_id:
                report_ids.append(str(report_id))
    reads = []
    for report_id in report_ids:
        fetched = client.get(f"/api/v1/reports/{report_id}", headers=headers)
        reads.append(fetched)
        responses.append(fetched)
    for response in responses:
        assert response.status_code == 200, f"{response.request.url} -> {response.status_code}: {response.text[:400]}"
        _clean(response.text)
    assert (findings.json() or {}).get("findings"), "GET /api/v1/findings returned no findings"
    drift_body = drift.json() or {}
    assert drift_body.get("findings"), "drift report returned no findings"
    radar_body = radar.json() or {}
    assert radar_body.get("findings") or radar_body.get("summary"), "change radar has neither findings nor a summary"
    assert reads, "GET /api/v1/reports/{id} was not called"
    assert len(reads) == 2

    monkeypatch.setenv("PULSE_SESSION_TOKEN", issue_session_token("qa-dev"))
    listed = _call("list_findings", {})
    _clean(json.dumps(listed))
    assert listed.get("findings")
    for tool, arguments in (
        ("list_events", {}),
        ("search_events", {"query": "vault"}),
        ("list_reports", {}),
    ):
        payload = _call(tool, arguments)
        _clean(json.dumps(payload, default=str))
    for report_id in report_ids:
        loaded = _call("read_report", {"id": report_id})
        _clean(json.dumps(loaded, default=str))
        assert loaded.get("report"), report_id

    audit = client.get("/api/v1/audit", headers=headers)
    assert audit.status_code in {200, 403}
    _clean(audit.text)

    main(["drift", "--principal", "qa-dev", "--days", "30"])
    written = Path(get_settings().data_dir) / "reports" / "drift.json"
    assert written.is_file()
    assert str(written.resolve()).startswith(str(tmp_path.resolve()))
    _clean(written.read_text(encoding="utf-8"))


def _commit_vault(repo: Path, message: str) -> str:
    env = git_env()
    env["GIT_AUTHOR_NAME"] = "x"
    env["GIT_AUTHOR_EMAIL"] = "x@fixture.invalid"
    env["GIT_COMMITTER_NAME"] = "x"
    env["GIT_COMMITTER_EMAIL"] = "x@fixture.invalid"
    env["GIT_AUTHOR_DATE"] = "2026-11-23T10:00:00Z"
    env["GIT_COMMITTER_DATE"] = "2026-11-23T10:00:00Z"

    def run(args: list[str]) -> str:
        completed = subprocess.run(
            build_git_command(["-C", str(repo), *args]),
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()
            raise RuntimeError(detail or "git failed")
        return completed.stdout.strip()

    run(["add", "pom.xml"])
    run(["commit", "-qm", message])
    return run(["rev-parse", "HEAD"])


@pytest.mark.parametrize(
    "message",
    ["ENG-201 bump billing-client to 1.2.0", "SEC-7 bump billing-client to 1.2.0"],
)
def test_upgrade_missed_hides_restricted_participant(
    session: Any, tmp_path: Path, message: str
) -> None:
    """A restricted repo that joins the upgrade must not appear for qa-dev."""
    checkout = build_fixture_org(tmp_path / "fixture-src")
    pom = checkout / "svc-vault" / "pom.xml"
    original = pom.read_text(encoding="utf-8")
    needle = "<version>1.0.0</version></dependency>"
    assert needle in original
    pom.write_text(original.replace(needle, "<version>1.2.0</version></dependency>", 1), encoding="utf-8")
    vault_sha = _commit_vault(checkout / "svc-vault", message)
    ingest_m2(session, tmp_path)
    session.commit()

    from fastapi.testclient import TestClient

    from engineering_pulse.api.app import app

    client = TestClient(app)
    headers = _headers("qa-dev")
    window = {"start": "2026-01-01T00:00:00+00:00", "end": WINDOW_END.isoformat()}
    findings = client.get("/api/v1/findings", headers=headers)
    radar = client.post(
        "/api/v1/reports/generate",
        headers=headers,
        json={"report_type": "change_radar", **window},
    )
    drift = client.post(
        "/api/v1/reports/generate",
        headers=headers,
        json={"report_type": "drift", **window},
    )
    for response in (findings, radar, drift):
        assert response.status_code == 200, response.text
        assert VAULT not in response.text
        assert vault_sha not in response.text
        assert "SEC-7" not in response.text
    for payload in (findings.json() or {}, drift.json() or {}):
        descriptions = [
            str(item.get("description") or "")
            for item in payload.get("findings") or []
            if item.get("finding_type") == _UPGRADE
        ]
        assert descriptions, "DEPENDENCY_UPGRADE_MISSED did not survive for the visible repos"
        assert all(VAULT not in item for item in descriptions)

    security_headers = _headers("qa-security")
    security_findings = client.get("/api/v1/findings", headers=security_headers)
    security_drift = client.post(
        "/api/v1/reports/generate",
        headers=security_headers,
        json={"report_type": "drift", **window},
    )
    assert security_findings.status_code == 200
    assert security_drift.status_code == 200
    visible_to_security = security_findings.text + security_drift.text
    assert VAULT in visible_to_security
    assert vault_sha in visible_to_security
