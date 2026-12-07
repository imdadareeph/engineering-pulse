"""Milestone 2 acceptance tests: dependency drift, environment config drift, hashed session tokens.

The milestone 2 markers have been removed. These tests are expected to pass.
A later Delivery or Knowledge test still carries ``xfail(strict=True)`` in the
answer-key suite; those markers stay until that module exists.

Ground truth is described in
``tests/fixtures/qa_org/expected_findings_m2.json`` and the contracts are proposals
documented in ``tests/TEST_PLAN.md`` (Milestone 2 section).

Fixture facts (``tests/fixtures/qa_org/build_fixture_org.py``, fixed commit dates):

* ``com.acme:billing-client``: svc-orders 1.2.0 (pom.xml), svc-notify 1.2.0 (pom.xml),
  svc-payments 1.1.0 (build.gradle, Gradle), svc-vault 1.0.0 (pom.xml, group ``security`` only).
* svc-payments ``application-{dev,staging,prod}.yml``: prod ``payments.timeout-ms`` changed with
  no Jira key; prod ``payments.retry.max-attempts`` changed with ENG-202; prod lost
  ``payments.audit.topic``; staging alone gained ``payments.cache.ttl-seconds``.
  ``payments.gateway.endpoint`` and ``payments.gateway.client-secret`` differ per environment by design.
* svc-vault ``application-prod.yml`` lost ``vault.audit.topic`` (restricted repo).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from tests.fixtures.qa_org.build_fixture_org import read_canary
from tests.integration.test_answer_key import (
    QA_DIR,
    WINDOW_END,
    _assert_canary_absent,
    _count,
    _radar,
    _resolve,
    _stored_text,
    ingest_qa_org,
)

from engineering_pulse.demo.run import git_access_grants
from engineering_pulse.ingestion.store import replace_access
from engineering_pulse.models import EngineeringEvent, Finding
from engineering_pulse.security.acl import acl_exists_sql
from engineering_pulse.security.authz import principal_by_external_id
from engineering_pulse.security.session_token import issue_session_token, resolve_session_token
from engineering_pulse.settings import REPO_ROOT

# ---------------------------------------------------------------------------
# Finding type names live here only, so a rename is a one-line change.
# DEPENDENCY_VERSION_INCONSISTENT is the milestone 1 type (same library, different versions
# across repos right now). DEPENDENCY_UPGRADE_MISSED is new: a Jira ticket upgraded a library
# in some repos and one linked repo was left behind.
# ---------------------------------------------------------------------------
TYPES = {
    "dependency_drift": "DEPENDENCY_VERSION_INCONSISTENT",
    "upgrade_missed": "DEPENDENCY_UPGRADE_MISSED",
    "config_key_missing": "CONFIG_KEY_MISSING_IN_ENV",
    "config_drift_unticketed": "CONFIG_DRIFT_UNTICKETED",
}
CONFIG_TYPES = {TYPES["config_key_missing"], TYPES["config_drift_unticketed"]}

COORD = "com.acme:billing-client"
M2_SOURCES = QA_DIR / "sources_m2.yaml"
VAULT = "svc-vault"
HEX64 = re.compile(r"^[0-9a-f]{64}$")


# --------------------------------------------------------------------------- helpers
def ingest_m2(session: Session, data_dir: Path) -> dict[str, Any]:
    """Ingest the QA org plus svc-vault, then narrow svc-vault to group ``security``."""
    ingested = ingest_qa_org(session, data_dir, sources_path=M2_SOURCES)
    sources = yaml.safe_load(M2_SOURCES.read_text(encoding="utf-8"))
    manifest = yaml.safe_load(_resolve(str(sources["git_access_manifest"])).read_text(encoding="utf-8"))
    grants: list[dict[str, Any]] = []
    for repo in sources["repositories"]:
        name = str(repo["name"])
        if name == VAULT:
            grants.append(
                {
                    "resource_type": "repository",
                    "resource_id": VAULT,
                    "group_name": f"git:{VAULT}:security",
                    "members": ["qa-security"],
                    "principal_external_id": None,
                }
            )
        else:
            grants.extend(git_access_grants(manifest, name))
    replace_access(session, source_type="git", grants=grants)
    return ingested


@pytest.fixture
def m2(session: Session, tmp_path: Path) -> dict[str, Any]:
    ingested = ingest_m2(session, tmp_path)
    session.commit()
    ingested["session"] = session
    ingested["dev_report"] = _radar(session, "qa-dev")
    ingested["security_report"] = _radar(session, "qa-security")
    session.commit()
    return ingested


def _visible_findings(session: Session, external_id: str) -> list[dict[str, Any]]:
    """Findings the principal may read, with their linked evidence, via the shared ACL clause."""
    principal = principal_by_external_id(session, external_id)
    assert principal is not None
    clause = acl_exists_sql("f.acl_resource_type", "f.acl_resource_id")
    rows = session.execute(text(f"SELECT f.id FROM findings f WHERE {clause}"), {"principal_id": principal.id}).all()
    return _finding_dicts(session, [row[0] for row in rows])


def _all_findings(session: Session) -> list[dict[str, Any]]:
    return _finding_dicts(session, [row[0] for row in session.execute(text("SELECT id FROM findings")).all()])


def _finding_dicts(session: Session, ids: list[Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for finding in session.scalars(select(Finding).where(Finding.id.in_(ids))).all():
        evidence = session.execute(
            text(
                "SELECT ev.uri, ev.revision, ev.resource_id, ev.acl_resource_id, "
                "coalesce(ev.title,''), coalesce(ev.redacted_excerpt,''), ev.metadata::text "
                "FROM finding_evidence fe JOIN evidence ev ON ev.id = fe.evidence_id WHERE fe.finding_id = :fid"
            ),
            {"fid": finding.id},
        ).all()
        meta = dict(finding.metadata_json or {})
        found.append(
            {
                "type": finding.finding_type,
                "repo": finding.acl_resource_id,
                "title": finding.title,
                "description": finding.description,
                "meta": meta,
                "evidence": [tuple(str(part) for part in row) for row in evidence],
                "blob": "\n".join(
                    (
                        finding.title,
                        finding.description,
                        json.dumps(meta, sort_keys=True, default=str),
                        *("\n".join(str(part) for part in row) for row in evidence),
                    )
                ),
            }
        )
    return found


def _of_type(findings: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    return [item for item in findings if item["type"] == TYPES[key]]


def _for_library(findings: list[dict[str, Any]], key: str, coordinate: str = COORD) -> list[dict[str, Any]]:
    """Findings of ``key`` for one library. Do not search evidence text: a shared-lib
    pom diff also mentions billing-client, which would mix the two."""
    matched = []
    for item in _of_type(findings, key):
        listed = str(item["meta"].get("coordinate") or "")
        if listed == coordinate or (not listed and coordinate in item["title"]):
            matched.append(item)
    return matched


_KNOWN_REPOS = ("svc-orders", "svc-payments", "svc-notify", "svc-legacy", VAULT)


def _repos_named(item: dict[str, Any]) -> set[str]:
    """Repos named in the finding's identity fields and evidence."""
    parts = [
        item["repo"],
        item["title"],
        item["description"],
        json.dumps(item["meta"], default=str),
        *(" ".join(row) for row in item["evidence"]),
    ]
    text = "\n".join(parts)
    return {name for name in _KNOWN_REPOS if name in text}


def _billing_client_version_in(text: str, version: str) -> bool:
    """True when ``text`` presents billing-client at ``version`` (Maven or Gradle form)."""
    pattern = rf"billing-client(?:\s*</artifactId>\s*<version\s*>|:|=)\s*{re.escape(version)}"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _declares(blob: str, repo: str, version: str) -> bool:
    """True for ``svc-x=1.2.0``, ``"svc-x": "1.2.0"`` and ``svc-x: 1.2.0`` shaped text."""
    return re.search(rf"{re.escape(repo)}\W{{1,6}}{re.escape(version)}(?![\w.])", blob) is not None


def _env_of(item: dict[str, Any]) -> str | None:
    value = item["meta"].get("environment")
    return str(value) if value is not None else None


def _drift_rows(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in findings if item["type"] in set(TYPES.values())]


def _config_rows(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in findings if item["type"] in CONFIG_TYPES]


# --------------------------------------------------------------------------- dependency drift
def test_version_inconsistent_across_maven_and_gradle_repos(m2: dict[str, Any]) -> None:
    """billing-client: orders and notify (Maven) on 1.2.0, payments (Gradle) on 1.1.0, vault on 1.0.0.

    Milestone 1 already reports the Maven-only part. This fails until Gradle files are parsed
    and ``svc-payments=1.1.0`` appears in the finding.
    """
    session: Session = m2["session"]
    visible = _visible_findings(session, "qa-security")
    rows = _for_library(visible, "dependency_drift")
    assert rows, f"no {TYPES['dependency_drift']} finding for {COORD}"
    blob = "\n".join(item["blob"] for item in rows)
    assert _declares(blob, "svc-orders", "1.2.0")
    assert _declares(blob, "svc-notify", "1.2.0")
    assert _declares(blob, "svc-payments", "1.1.0")
    assert _declares(blob, VAULT, "1.0.0")  # qa-security may see the restricted repo
    lagging = [item for item in rows if item["repo"] == "svc-payments"]
    assert lagging, "a finding must be attached to svc-payments, the Gradle repository"
    assert lagging[0]["evidence"], "finding must cite evidence"
    assert all(ev[3] in {"svc-payments", "svc-orders", "svc-notify", VAULT} for ev in lagging[0]["evidence"])
    # svc-legacy declares no billing-client and must not be dragged in.
    assert "svc-legacy" not in blob


def test_gradle_dependency_is_parsed_with_evidence(m2: dict[str, Any]) -> None:
    """Gradle ``implementation 'g:a:v'`` is read, and Maven bumps keep their before/after versions."""
    session: Session = m2["session"]
    gradle = session.scalars(
        select(EngineeringEvent).where(
            EngineeringEvent.event_type == "DEPENDENCY_CHANGED",
            EngineeringEvent.acl_resource_id == "svc-payments",
            EngineeringEvent.resource_id == f"svc-payments:{COORD}",
        )
    ).all()
    assert any(
        (event.attributes or {}).get("new_version") == "1.1.0"
        and str((event.attributes or {}).get("path", "")).endswith("build.gradle")
        for event in gradle
    ), "svc-payments build.gradle billing-client 1.1.0 was not extracted"
    bumps = session.scalars(
        select(EngineeringEvent).where(
            EngineeringEvent.event_type == "DEPENDENCY_CHANGED",
            EngineeringEvent.acl_resource_id.in_(("svc-orders", "svc-notify")),
            EngineeringEvent.resource_id.like(f"%:{COORD}"),
        )
    ).all()
    seen = {
        (e.acl_resource_id, (e.attributes or {}).get("previous_version"), (e.attributes or {}).get("new_version"))
        for e in bumps
    }
    assert ("svc-orders", "1.1.0", "1.2.0") in seen
    assert ("svc-notify", "1.1.0", "1.2.0") in seen
    # The drift finding must be backed by evidence from the Gradle declaration.
    rows = _for_library(_visible_findings(session, "qa-security"), "dependency_drift")
    assert rows and any("build.gradle" in item["blob"] for item in rows)


def test_upgrade_missed_for_repo_left_behind_by_ticket(m2: dict[str, Any]) -> None:
    """ENG-201 upgraded billing-client to 1.2.0 in svc-orders and svc-notify; svc-payments was not."""
    session: Session = m2["session"]
    visible = _visible_findings(session, "qa-dev")
    rows = _for_library(visible, "upgrade_missed")
    assert rows, f"no {TYPES['upgrade_missed']} finding for {COORD}"
    behind = [item for item in rows if item["repo"] == "svc-payments"]
    assert behind, "the finding must be attached to the repository left behind (svc-payments)"
    item = behind[0]
    assert "ENG-201" in item["blob"], "finding must name the ticket that applied the upgrade"
    assert _declares(item["blob"], "svc-payments", "1.1.0")
    assert "1.2.0" in item["blob"]
    assert "svc-orders" in item["blob"] and "svc-notify" in item["blob"]
    assert item["evidence"], "finding must cite evidence"
    # Evidence is the ENG-201 commits in svc-orders and svc-notify.
    shas = set(
        session.scalars(
            select(EngineeringEvent.resource_id).where(
                EngineeringEvent.event_type == "COMMIT",
                EngineeringEvent.acl_resource_id.in_(("svc-orders", "svc-notify")),
                EngineeringEvent.title == "ENG-201 bump billing-client to 1.2.0",
            )
        ).all()
    )
    assert len(shas) == 2
    cited = " ".join(" ".join(ev) for ev in item["evidence"]) + item["blob"]
    assert all(sha in cited for sha in shas)
    # Repos that were upgraded, and the restricted repo that ENG-201 never touched, are not "missed".
    assert not [other for other in rows if other["repo"] in {"svc-orders", "svc-notify", VAULT}]
    # Library without a linking ticket is not reported as a missed upgrade.
    assert not [other for other in _for_library(visible, "upgrade_missed", "com.acme:shared-lib")]


def test_restricted_repo_name_not_leaked_into_dependency_findings(m2: dict[str, Any]) -> None:
    """svc-vault (group security only) declares billing-client 1.0.0. qa-dev must not learn of it
    through another repo's finding text, in any finding type."""
    session: Session = m2["session"]
    dev = _visible_findings(session, "qa-dev")
    security = _visible_findings(session, "qa-security")
    dev_rows = _for_library(dev, "dependency_drift")
    assert dev_rows, "precondition: qa-dev sees the billing-client version finding"
    # Any finding qa-dev can read, of any type, must not name the restricted repo.
    dev_blob = "\n".join(item["blob"] for item in dev)
    assert VAULT not in dev_blob
    assert not [item for item in dev if item["repo"] == VAULT]
    assert VAULT not in json.dumps(m2["dev_report"], default=str)

    expected_repos = {"svc-orders", "svc-payments", "svc-notify"}
    named = set().union(*(_repos_named(item) for item in dev_rows))
    assert (
        named == expected_repos
    ), f"qa-dev billing-client repos should be {sorted(expected_repos)}, got {sorted(named)}"
    assert len(named) == 3

    # Title, description and metadata only carry library versions, so 1.0.0 must not
    # appear there at all. Evidence of the allowed poms also contains the service
    # artifact <version>1.0.0</version>; that is not a leak. Evidence must still not
    # name svc-vault or a billing-client 1.0.0 declaration.
    for item in dev_rows:
        narrative = "\n".join((item["title"], item["description"], json.dumps(item["meta"], default=str)))
        assert "1.0.0" not in narrative, f"hidden version 1.0.0 leaked into title/description/metadata: {narrative}"
        evidence_text = "\n".join(" ".join(row) for row in item["evidence"])
        assert VAULT not in evidence_text
        assert not _billing_client_version_in(evidence_text, "1.0.0"), "evidence cites billing-client 1.0.0"

    security_rows = _for_library(security, "dependency_drift")
    assert _declares("\n".join(i["blob"] for i in security_rows), VAULT, "1.0.0")


def test_api_qa_dev_responses_omit_restricted_repo_and_hidden_version(m2: dict[str, Any], token_dir: Path) -> None:
    """qa-dev's bearer token must not reveal svc-vault or billing-client 1.0.0 via the API.

    Hits GET /api/v1/findings, POST /api/v1/reports/generate (Change Radar), GET /api/v1/reports,
    and GET /api/v1/reports/{id} (the narrative). Imports stay inside the test so collection
    cannot crash if FastAPI is missing.
    """
    try:
        from fastapi.testclient import TestClient

        from engineering_pulse.api.app import app
        from engineering_pulse.security.session_token import issue_session_token
    except Exception as exc:  # pragma: no cover - collection must still succeed
        pytest.fail(f"API test helpers failed to import: {exc}")

    token = issue_session_token("qa-dev")
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}
    start = "2026-11-01T00:00:00+00:00"
    end = WINDOW_END.isoformat()

    findings = client.get("/api/v1/findings", headers=headers)
    generated = client.post(
        "/api/v1/reports/generate",
        headers=headers,
        json={"report_type": "change_radar", "start": start, "end": end},
    )
    listing = client.get("/api/v1/reports", headers=headers, params={"report_type": "change_radar"})
    responses = [findings, generated, listing]
    report_ids: list[str] = []
    if m2["dev_report"].get("report_id"):
        report_ids.append(str(m2["dev_report"]["report_id"]))
    if generated.status_code == 200:
        generated_id = (generated.json() or {}).get("report_id")
        if generated_id:
            report_ids.append(str(generated_id))
    if listing.status_code == 200:
        for item in (listing.json() or {}).get("reports") or []:
            if item.get("id"):
                report_ids.append(str(item["id"]))
    report_reads: list[Any] = []
    for report_id in dict.fromkeys(report_ids):
        fetched = client.get(f"/api/v1/reports/{report_id}", headers=headers)
        report_reads.append(fetched)
        responses.append(fetched)

    bodies: list[str] = []
    for response in responses:
        assert (
            response.status_code == 200
        ), f"{response.request.url.path} returned {response.status_code}: {response.text}"
        bodies.append(response.text)
        assert VAULT not in response.text, f"{response.request.url.path} leaked {VAULT}"
        assert not _billing_client_version_in(
            response.text, "1.0.0"
        ), f"{response.request.url.path} leaked billing-client 1.0.0"

    assert (findings.json() or {}).get("findings"), "GET /api/v1/findings returned no findings for qa-dev"
    assert (listing.json() or {}).get("reports"), "GET /api/v1/reports returned no reports for qa-dev"
    assert "svc-orders" in generated.text, "generated Change Radar report does not mention svc-orders"
    assert report_reads, "GET /api/v1/reports/{id} was not called"
    for response in report_reads:
        assert "svc-orders" in response.text, f"{response.request.url.path} does not mention svc-orders"


def test_api_drift_report_hides_vault_metadata_from_dev_and_shows_it_to_security(
    m2: dict[str, Any], token_dir: Path
) -> None:
    """A drift report's metadata, correlation, and evidence must not leak svc-vault to qa-dev."""
    del token_dir
    from fastapi.testclient import TestClient

    from engineering_pulse.api.app import app
    from engineering_pulse.security.session_token import issue_session_token

    client = TestClient(app)
    window = {"report_type": "drift", "start": "2026-11-01T00:00:00+00:00", "end": WINDOW_END.isoformat()}
    dev = client.post(
        "/api/v1/reports/generate",
        headers={"Authorization": f"Bearer {issue_session_token('qa-dev')}"},
        json=window,
    )
    security = client.post(
        "/api/v1/reports/generate",
        headers={"Authorization": f"Bearer {issue_session_token('qa-security')}"},
        json=window,
    )
    assert dev.status_code == 200, dev.text
    assert security.status_code == 200, security.text
    assert (dev.json() or {}).get("findings"), "drift report returned no findings for qa-dev"
    assert VAULT not in dev.text
    assert not _billing_client_version_in(dev.text, "1.0.0")
    assert _declares(security.text, VAULT, "1.0.0")


# --------------------------------------------------------------------------- environment config drift
def test_missing_key_per_environment(m2: dict[str, Any]) -> None:
    """A key present in a sibling environment but absent from one is reported per environment."""
    session: Session = m2["session"]
    visible = _visible_findings(session, "qa-security")
    rows = _of_type(visible, "config_key_missing")
    found = {(item["repo"], str(item["meta"].get("key_path")), _env_of(item)) for item in rows}
    assert ("svc-payments", "payments.audit.topic", "prod") in found
    assert ("svc-payments", "payments.cache.ttl-seconds", "dev") in found
    assert ("svc-payments", "payments.cache.ttl-seconds", "prod") in found
    assert (VAULT, "vault.audit.topic", "prod") in found
    # Environments that do have the key are not reported as missing it.
    assert ("svc-payments", "payments.audit.topic", "dev") not in found
    assert ("svc-payments", "payments.audit.topic", "staging") not in found
    assert ("svc-payments", "payments.cache.ttl-seconds", "staging") not in found
    for item in rows:
        if item["repo"] == "svc-payments" and item["meta"].get("key_path") == "payments.audit.topic":
            assert set(item["meta"].get("present_in") or []) == {"dev", "staging"}
            assert item["evidence"], "missing-key finding must cite evidence"


def test_unticketed_config_drift_between_environments(m2: dict[str, Any]) -> None:
    """prod payments.timeout-ms differs from dev/staging with no Jira key on the change."""
    session: Session = m2["session"]
    visible = _visible_findings(session, "qa-dev")
    rows = _of_type(visible, "config_drift_unticketed")
    timeout = [
        item
        for item in rows
        if item["repo"] == "svc-payments"
        and item["meta"].get("key_path") == "payments.timeout-ms"
        and _env_of(item) == "prod"
    ]
    assert timeout, f"no {TYPES['config_drift_unticketed']} for payments.timeout-ms in prod"
    item = timeout[0]
    assert {"dev", "staging"} <= set(item["meta"].get("reference_environments") or [])
    commit = session.scalar(
        select(EngineeringEvent).where(
            EngineeringEvent.event_type == "COMMIT",
            EngineeringEvent.acl_resource_id == "svc-payments",
            EngineeringEvent.title == "tune prod timeout",
        )
    )
    assert commit is not None
    sha = commit.resource_id
    assert sha in item["blob"] or any(
        sha in " ".join(ev) for ev in item["evidence"]
    ), "finding must cite the commit that introduced the drift"
    assert item["evidence"]
    # Control: the retry change carries ENG-202, so it is not "unticketed".
    assert not [
        other
        for other in rows
        if other["repo"] == "svc-payments" and other["meta"].get("key_path") == "payments.retry.max-attempts"
    ]


def test_environment_specific_values_are_not_drift_and_never_exposed(m2: dict[str, Any]) -> None:
    """Endpoints and secret references differ per environment by design; no values are reported."""
    session: Session = m2["session"]
    findings = _all_findings(session)
    drift = _config_rows(findings)
    assert [i for i in drift if i["meta"].get("key_path") == "payments.timeout-ms"], "precondition: drift is detected"
    for item in drift:
        assert item["meta"].get("key_path") not in {"payments.gateway.endpoint", "payments.gateway.client-secret"}
    blob = "\n".join(item["blob"] for item in drift)
    for needle in (
        "PAYMENTS_CLIENT_SECRET",
        "gateway.fixture.invalid",
        "https://prod.",
        "5000",  # raw changed value; findings carry key paths and hashes, never values
    ):
        assert needle not in blob, f"raw configuration value leaked into a drift finding: {needle}"


# --------------------------------------------------------------------------- access control
def test_dev_cannot_see_config_drift_from_restricted_repo(m2: dict[str, Any]) -> None:
    """svc-vault is readable by group security only. qa-dev findings and report never name it."""
    session: Session = m2["session"]
    dev = _visible_findings(session, "qa-dev")
    security = _visible_findings(session, "qa-security")
    # Preconditions: drift exists for both principals, and security does see the restricted repo.
    assert [i for i in _of_type(dev, "config_key_missing") if i["repo"] == "svc-payments"]
    assert [i for i in _of_type(security, "config_key_missing") if i["repo"] == VAULT]
    dev_blob = "\n".join(item["blob"] for item in dev)
    assert VAULT not in dev_blob
    assert "vault.audit.topic" not in dev_blob
    assert not [item for item in dev if item["repo"] == VAULT]
    report_blob = json.dumps(m2["dev_report"], default=str)
    assert VAULT not in report_blob
    assert "vault.audit.topic" not in report_blob
    security_blob = "\n".join(item["blob"] for item in security)
    assert VAULT in security_blob
    assert "vault.audit.topic" in security_blob


# --------------------------------------------------------------------------- idempotence and canary
def test_reingest_creates_no_duplicate_drift_findings(m2: dict[str, Any]) -> None:
    session: Session = m2["session"]

    def snapshot() -> list[tuple[str, ...]]:
        rows = _drift_rows(_all_findings(session))
        return sorted(
            (
                item["type"],
                item["repo"],
                str(item["meta"].get("coordinate") or ""),
                str(item["meta"].get("key_path") or ""),
                _env_of(item) or "",
            )
            for item in rows
        )

    first = snapshot()
    assert {row[0] for row in first} >= set(TYPES.values()), "precondition: all four drift types are produced"
    findings_before = _count(session, Finding)
    ingest_m2(session, m2["data_dir"])
    session.commit()
    _radar(session, "qa-dev")
    _radar(session, "qa-security")
    session.commit()
    second = snapshot()
    assert second == first
    assert _count(session, Finding) == findings_before
    duplicates = len(second) - len(set(second))
    assert (0 if not second else duplicates / len(second)) == 0


def test_canary_never_appears_in_drift_outputs(m2: dict[str, Any]) -> None:
    session: Session = m2["session"]
    drift = _drift_rows(_all_findings(session))
    assert {item["type"] for item in drift} >= CONFIG_TYPES, "precondition: config drift findings exist"
    secret = read_canary()
    blob = "\n".join(
        (
            "\n".join(item["blob"] for item in drift),
            json.dumps(m2["dev_report"], default=str),
            json.dumps(m2["security_report"], default=str),
            _stored_text(session, m2["data_dir"]),
        )
    )
    assert secret not in blob
    _assert_canary_absent(blob)


# --------------------------------------------------------------------------- hashed session tokens
def _json_strings(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [str(key) for key in node] + [s for value in node.values() for s in _json_strings(value)]
    if isinstance(node, list):
        return [s for value in node for s in _json_strings(value)]
    return [node] if isinstance(node, str) else []


def _assert_hash_only_store(path: Path, token: str) -> None:
    """The file may hold SHA-256 hex of the token, never the token."""
    raw = path.read_text(encoding="utf-8")
    assert token not in raw, "session-tokens.json contains the raw token"
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert digest in raw, "session-tokens.json does not contain SHA-256(token)"
    long_strings = [s for s in _json_strings(json.loads(raw)) if len(s) >= 40]
    assert long_strings
    assert all(HEX64.match(s) for s in long_strings), "token-length strings must be 64-char lowercase hex"
    assert path.stat().st_mode & 0o077 == 0, "token file must stay 0600"


@pytest.fixture
def token_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the token store at tmp_path so tests never write the repo's data/ folder."""
    target = tmp_path / "pulse-data"
    monkeypatch.setenv("PULSE_DATA_DIR", str(target))
    return target


def test_session_token_file_stores_only_sha256(token_dir: Path) -> None:
    repo_store = REPO_ROOT / "data" / "session-tokens.json"
    before = repo_store.stat().st_mtime_ns if repo_store.exists() else None
    token = issue_session_token("qa-dev")
    after = repo_store.stat().st_mtime_ns if repo_store.exists() else None
    assert before == after, "tests must not write data/session-tokens.json"
    store = token_dir / "session-tokens.json"
    assert store.is_file()
    _assert_hash_only_store(store, token)


def test_hashed_store_still_authenticates_and_rejects_hash_and_forgeries(token_dir: Path) -> None:
    token = issue_session_token("qa-dev")
    other = issue_session_token("qa-security")
    assert token != other
    store = token_dir / "session-tokens.json"
    _assert_hash_only_store(store, token)
    _assert_hash_only_store(store, other)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert resolve_session_token(token) == "qa-dev"
    assert resolve_session_token(other) == "qa-security"
    # Possessing the stored hash (a leaked file) must not authenticate.
    assert resolve_session_token(digest) is None
    assert resolve_session_token(digest.upper()) is None
    assert resolve_session_token("not-a-session") is None
    assert resolve_session_token(token + "x") is None
    assert resolve_session_token("") is None


def test_api_with_hashed_tokens(m2: dict[str, Any], token_dir: Path) -> None:
    """Valid bearer works, a forged header or a leaked hash does not."""
    from fastapi.testclient import TestClient

    from engineering_pulse.api.app import app

    token = issue_session_token("qa-dev")
    _assert_hash_only_store(token_dir / "session-tokens.json", token)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    client = TestClient(app)
    params = {"days": 30}
    ok = client.get("/api/v1/events", headers={"Authorization": f"Bearer {token}"}, params=params)
    assert ok.status_code == 200
    forged = client.get("/api/v1/events", headers={"X-Pulse-Principal": "qa-security"}, params=params)
    assert forged.status_code == 401
    upgrade = client.get(
        "/api/v1/events",
        headers={"Authorization": f"Bearer {token}", "X-Pulse-Principal": "qa-security"},
        params=params,
    )
    assert upgrade.status_code in {401, 403}
    leaked = client.get("/api/v1/events", headers={"Authorization": f"Bearer {digest}"}, params=params)
    assert leaked.status_code == 401
    for response in (forged, upgrade, leaked):
        assert VAULT not in response.text
        assert "SEC-7" not in response.text


def test_tests_write_tokens_under_tmp_path_not_data_dir() -> None:
    """Any test module that issues session tokens must redirect PULSE_DATA_DIR (or conftest must)."""
    conftest = (REPO_ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    if "PULSE_DATA_DIR" in conftest:
        return
    offenders = []
    for path in sorted((REPO_ROOT / "tests").rglob("test_*.py")):
        source = path.read_text(encoding="utf-8")
        if re.search(r"issue_session_token\(", source) and "PULSE_DATA_DIR" not in source:
            offenders.append(path.relative_to(REPO_ROOT).as_posix())
    assert not offenders, f"these tests write data/session-tokens.json: {offenders}"
