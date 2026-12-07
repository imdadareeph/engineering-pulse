"""Caller-visible dependency findings omit repositories that caller cannot see."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.test_answer_key import ingest_qa_org

from engineering_pulse.api.app import app
from engineering_pulse.finding_types import FindingType
from engineering_pulse.ingestion.dependencies import record_dependency_inconsistencies
from engineering_pulse.ingestion.store import replace_access, upsert_event, upsert_evidence
from engineering_pulse.models import AccessEntry, Finding, Principal, PrincipalGroup
from engineering_pulse.security.session_token import issue_session_token
from engineering_pulse.util import new_id, utcnow

COORD = "com.acme:billing-client"
PUBLIC = (("svc-orders", "1.2.0", "pom.xml"), ("svc-notify", "1.2.0", "pom.xml"), ("svc-payments", "1.1.0", "build.gradle"))


def _declare(session: Session, organization_id: object, project_id: object, repo: str, version: str, path: str) -> None:
    when = utcnow() - timedelta(days=1)
    evidence_id, _hits = upsert_evidence(
        session,
        organization_id=organization_id,  # type: ignore[arg-type]
        source_type="git",
        uri=f"git://{repo}/commit/billing-{version}",
        revision=f"billing-{repo}-{version}",
        resource_type="commit",
        resource_id=f"billing-{repo}",
        acl_resource_type="repository",
        acl_resource_id=repo,
        title=f"{repo} declares {COORD}",
        excerpt=f"{path} {COORD}",
        metadata={"path": path},
        captured_at=when,
    )
    upsert_event(
        session,
        organization_id=organization_id,  # type: ignore[arg-type]
        project_id=project_id,  # type: ignore[arg-type]
        source_type="git",
        event_type="DEPENDENCY_CHANGED",
        resource_type="dependency",
        resource_id=f"{repo}:{COORD}",
        event_timestamp=when,
        actor="fixture",
        title=f"{COORD} {version}",
        attributes={"coordinate": COORD, "previous_version": None, "new_version": version, "path": path},
        source_revision=f"billing-{repo}-{version}",
        evidence_id=evidence_id,
        acl_resource_type="repository",
        acl_resource_id=repo,
    )


def _git_grants(session: Session) -> list[dict[str, object]]:
    members: dict[str, list[str]] = {}
    for group in session.scalars(select(PrincipalGroup).where(PrincipalGroup.source_type == "git")).all():
        principal = session.get(Principal, group.principal_id)
        if principal is not None:
            members.setdefault(group.group_name, []).append(principal.external_id)
    grants: list[dict[str, object]] = []
    for entry in session.scalars(select(AccessEntry).where(AccessEntry.source_type == "git")).all():
        if entry.group_name:
            grants.append(
                {
                    "resource_type": entry.resource_type,
                    "resource_id": entry.resource_id,
                    "group_name": entry.group_name,
                    "members": members.get(entry.group_name, []),
                }
            )
    return grants


def test_dev_sees_three_billing_repos_and_not_the_restricted_version(session: Session, tmp_path: object) -> None:
    from pathlib import Path

    ingested = ingest_qa_org(session, Path(str(tmp_path)))
    org_id = ingested["organization_id"]
    project_id = ingested["project_id"]
    for repo, version, path in PUBLIC:
        _declare(session, org_id, project_id, repo, version, path)
    _declare(session, org_id, project_id, "svc-vault", "1.0.0", "pom.xml")
    security = session.scalar(select(Principal).where(Principal.external_id == "qa-security"))
    assert security is not None
    session.add(
        PrincipalGroup(
            id=new_id(),
            principal_id=security.id,
            group_name="git:svc-vault:security",
            source_type="git",
        )
    )
    session.add(
        AccessEntry(
            id=new_id(),
            resource_type="repository",
            resource_id="svc-vault",
            principal_id=None,
            group_name="git:svc-vault:security",
            permission="read",
            source_type="git",
            synced_at=utcnow(),
        )
    )
    session.flush()
    record_dependency_inconsistencies(session, organization_id=org_id, project_id=project_id)
    session.commit()

    rows = session.scalars(
        select(Finding).where(
            Finding.finding_type == FindingType.DEPENDENCY_VERSION_INCONSISTENT.value,
            Finding.acl_resource_id == "svc-payments",
        )
    ).all()
    billing = [row for row in rows if COORD in f"{row.title} {row.description} {row.metadata_json}"]
    assert billing
    text = billing[0].description
    assert text.count("=") == 3
    assert "svc-vault" not in text
    assert "1.0.0" not in text
    assert "svc-orders=1.2.0" in text and "svc-notify=1.2.0" in text and "svc-payments=1.1.0" in text

    vault_rows = [
        row
        for row in session.scalars(select(Finding).where(Finding.acl_resource_id == "svc-vault")).all()
        if COORD in row.description
    ]
    assert vault_rows
    assert "svc-vault=1.0.0" in vault_rows[0].description

    billing[0].description = text + " svc-vault=1.0.0"
    session.commit()
    replace_access(session, source_type="git", grants=_git_grants(session))
    session.commit()
    session.refresh(billing[0])
    assert billing[0].description.count("=") == 3
    assert "svc-vault" not in billing[0].description
    assert "1.0.0" not in billing[0].description

    client = TestClient(app)
    headers = {"Authorization": f"Bearer {issue_session_token('qa-dev')}"}
    listed = client.get("/api/v1/findings", headers=headers)
    radar = client.post(
        "/api/v1/reports/generate",
        headers=headers,
        json={"report_type": "change_radar", "days": 30},
    )
    assert listed.status_code == 200
    assert radar.status_code == 200
    for body in (listed.text, radar.text):
        assert "svc-vault" not in body
    descriptions = [
        item["description"]
        for item in listed.json()["findings"]
        if item["finding_type"] == FindingType.DEPENDENCY_VERSION_INCONSISTENT.value and COORD in item["description"]
    ]
    assert descriptions
    assert all(item.count("=") == 3 and "1.0.0" not in item for item in descriptions)
    report = radar.json()
    assert "svc-vault" not in report["summary"]
    assert "1.0.0" not in report["summary"]
    report_findings = [
        item["description"]
        for item in report["findings"]
        if item["finding_type"] == FindingType.DEPENDENCY_VERSION_INCONSISTENT.value and COORD in item["description"]
    ]
    assert report_findings
    assert all(item.count("=") == 3 and "1.0.0" not in item for item in report_findings)
