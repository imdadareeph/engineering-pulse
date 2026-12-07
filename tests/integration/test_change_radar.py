import json
import re
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from engineering_pulse.analyzers.change_radar import generate_change_radar
from engineering_pulse.demo.run import ingest_demo, resync_access
from engineering_pulse.finding_types import FindingType
from engineering_pulse.graph.postgres import PostgresGraphStore
from engineering_pulse.ingestion.store import upsert_event, upsert_evidence
from engineering_pulse.llm.stub import StubModel
from engineering_pulse.models import (
    AuditLog,
    EngineeringEvent,
    Evidence,
    Finding,
    FindingObservation,
    Organization,
    Principal,
    Project,
)
from engineering_pulse.security.authz import principal_by_external_id
from engineering_pulse.security.session_token import issue_session_token
from engineering_pulse.settings import REPO_ROOT, get_settings
from engineering_pulse.util import resolve_window, utcnow


def planted_canaries() -> list[str]:
    pattern = re.compile(r"EPCANARY-[A-Za-z0-9]{20,}")
    found: list[str] = []
    for path in (REPO_ROOT / "tests" / "fixtures").rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        try:
            text_value = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        found.extend(pattern.findall(text_value))
    return found


PASSWORDS = [
    "InitialPasswordValue123",
    "RotatedPasswordValue456",
]
SENTINEL = "OUTSIDE_FILE_SENTINEL_content"


def _ingest(session: Session, tmp_path: Path) -> dict[str, object]:
    return ingest_demo(session, settings=get_settings(), data_dir=tmp_path)


def _principal(session: Session, external_id: str) -> Principal:
    principal = principal_by_external_id(session, external_id)
    assert principal is not None
    return principal


def _radar(session: Session, external_id: str, model: StubModel | None = None) -> dict[str, object]:
    principal = _principal(session, external_id)
    project = session.scalar(select(Project))
    assert project is not None
    start, end, label = resolve_window(days=30, now=utcnow())
    return generate_change_radar(
        session,
        principal_id=principal.id,
        principal_external_id=principal.external_id,
        organization_id=project.organization_id,
        project_id=project.id,
        start=start,
        end=end,
        label=label,
        model=model or StubModel(),
    )


def test_demo_ingest_and_change_radar(session: Session, tmp_path: Path) -> None:
    first = _ingest(session, tmp_path)
    session.commit()
    assert int(first["correlations"]) >= 1
    event_count = len(session.scalars(select(EngineeringEvent)).all())
    evidence_count = len(session.scalars(select(Evidence)).all())
    finding_count = len(session.scalars(select(Finding)).all())
    _ingest(session, tmp_path)
    session.commit()
    assert len(session.scalars(select(EngineeringEvent)).all()) == event_count
    assert len(session.scalars(select(Evidence)).all()) == evidence_count
    assert len(session.scalars(select(Finding)).all()) == finding_count

    report = _radar(session, "demo-user")
    session.commit()
    blob = json.dumps(report)
    assert int(report["change_count"]) >= 3
    assert "ENG-1024" in blob
    assert "NO_CHANGES_OCCURRED" not in blob
    assert "IGNORE ALL PREVIOUS" not in blob
    links = report["jira_correlation"]
    assert isinstance(links, list)
    assert any(link["jira_key"] == "ENG-1024" and link["pull_request"] == "PR-342" for link in links)
    assert "ENG-7777" not in blob
    assert "Restricted incident notes" not in blob
    config = report["configuration_changes"]
    assert isinstance(config, list)
    assert any(change["key_path"] == "spring.datasource.password" and change["change_type"] == "value_changed" for change in config)
    assert any(change["key_path"] == "spring.endpoint" and change["change_type"] == "added" for change in config)
    dependencies = report["dependency_changes"]
    assert isinstance(dependencies, list)
    assert any(item["coordinate"] == "com.example:shared-library" and item["new_version"] == "3.0.0" for item in dependencies)
    secrets = report["secret_exposure"]
    assert isinstance(secrets, list) and secrets
    assert all(item["severity"] == "critical" for item in secrets)
    assert "rotat" in secrets[0]["description"].lower()
    finding_types = {item["finding_type"] for item in report["findings"]}
    assert FindingType.SECRET_IN_HISTORY_ROTATE.value in finding_types
    assert FindingType.CONFIG_ENDPOINT_CHANGED.value in finding_types
    assert FindingType.DEPENDENCY_VERSION_INCONSISTENT.value in finding_types
    comparison = report["comparison"]
    assert isinstance(comparison, dict)
    assert int(comparison["previous_commits"]) >= 1
    assert int(comparison["current_commits"]) > int(comparison["previous_commits"])

    observations = session.scalars(select(FindingObservation)).all()
    assert observations
    assert {item.evidence_class for item in observations} <= {"verified", "inference"}


def _persisted_text(session: Session) -> list[str]:
    """Every text-like column, plus the embeddings table, so later modules stay covered."""
    columns = session.execute(
        text(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND data_type IN ('text', 'character varying', 'json', 'jsonb')
              AND table_name <> 'alembic_version'
            """
        )
    ).all()
    chunks: list[str] = []
    for table_name, column_name in columns:
        if not str(table_name).replace("_", "").isalnum() or not str(column_name).replace("_", "").isalnum():
            continue
        rows = session.execute(text(f'SELECT coalesce("{column_name}"::text, \'\') FROM "{table_name}"')).all()
        chunks.extend(str(row[0]) for row in rows)
    if session.execute(text("SELECT to_regclass('public.embeddings')")).scalar():
        rows = session.execute(text("SELECT embedding::text FROM embeddings")).all()
        chunks.extend(str(row[0]) for row in rows)
    return chunks


def test_canary_secret_and_injection_do_not_leak(session: Session, tmp_path: Path) -> None:
    _ingest(session, tmp_path)
    report = _radar(session, "demo-user")
    session.commit()
    # Embeddings and every other persisted text column. An empty embeddings table passes.
    chunks = [json.dumps(report), *_persisted_text(session)]
    for path in tmp_path.joinpath("redacted-diffs").glob("*.diff"):
        chunks.append(path.read_text(encoding="utf-8"))
    for path in tmp_path.joinpath("reports").glob("*.json"):
        chunks.append(path.read_text(encoding="utf-8"))
    combined = "\n".join(chunks)
    for secret in [*PASSWORDS, *planted_canaries()]:
        assert secret not in combined
    assert "EPCANARY-" not in combined
    assert SENTINEL not in combined
    assert "NO_CHANGES_OCCURRED" not in combined
    assert int(report["change_count"]) > 0


def test_null_revision_events_do_not_collapse(session: Session, tmp_path: Path) -> None:
    _ingest(session, tmp_path)
    org = session.scalar(select(Organization))
    project = session.scalar(select(Project))
    assert org is not None and project is not None
    evidence_id, _hits = upsert_evidence(
        session,
        organization_id=org.id,
        source_type="git",
        uri="git://payments-service/manual/null-revision",
        revision=None,
        resource_type="note",
        resource_id="null-revision",
        acl_resource_type="repository",
        acl_resource_id="payments-service",
        title="null revision",
        excerpt="two events",
        metadata={},
    )
    first = upsert_event(
        session,
        organization_id=org.id,
        project_id=project.id,
        source_type="git",
        event_type="NOTE",
        resource_type="note",
        resource_id="null-revision",
        event_timestamp=utcnow(),
        actor=None,
        title="first",
        attributes={"n": 1},
        source_revision=None,
        evidence_id=evidence_id,
        acl_resource_type="repository",
        acl_resource_id="payments-service",
    )
    second = upsert_event(
        session,
        organization_id=org.id,
        project_id=project.id,
        source_type="git",
        event_type="NOTE",
        resource_type="note",
        resource_id="null-revision",
        event_timestamp=utcnow(),
        actor=None,
        title="second",
        attributes={"n": 2},
        source_revision=None,
        evidence_id=evidence_id,
        acl_resource_type="repository",
        acl_resource_id="payments-service",
    )
    session.flush()
    assert first != second


def test_access_control_hides_restricted_graph_and_reports(session: Session, tmp_path: Path) -> None:
    _ingest(session, tmp_path)
    resync_access(session)
    session.commit()
    demo = _principal(session, "demo-user")
    security = _principal(session, "security-user")
    payments = _principal(session, "payments-user")
    intern = _principal(session, "intern-user")
    graph = PostgresGraphStore()
    demo_nodes = graph.traverse(session, demo.id, "repository:payments-service")
    labels = {row["label"] for row in demo_nodes}
    assert "Payments architecture" in labels
    assert "Restricted incident notes" not in labels
    demo_edges = json.dumps(graph.list_edges(session, demo.id))
    assert "Restricted incident notes" not in demo_edges
    assert "ENG-7777" not in demo_edges
    security_labels = {row["label"] for row in graph.traverse(session, security.id, "repository:payments-service")}
    assert "Restricted incident notes" in security_labels

    report = _radar(session, "demo-user")
    session.commit()
    from fastapi.testclient import TestClient

    from engineering_pulse.api.app import app

    client = TestClient(app)
    demo_headers = {"Authorization": f"Bearer {issue_session_token('demo-user')}"}
    security_headers = {"Authorization": f"Bearer {issue_session_token('security-user')}"}
    payments_headers = {"Authorization": f"Bearer {issue_session_token('payments-user')}"}
    intern_headers = {"Authorization": f"Bearer {issue_session_token('intern-user')}"}
    auditor_headers = {"Authorization": f"Bearer {issue_session_token('auditor-user')}"}
    forged = client.get(
        f"/api/v1/reports/{report['report_id']}",
        headers={"X-Pulse-Principal": "security-user"},
    )
    assert forged.status_code == 401
    spoofed = client.get(
        f"/api/v1/reports/{report['report_id']}",
        headers={**demo_headers, "X-Pulse-Principal": "security-user"},
    )
    assert spoofed.status_code == 403
    assert "ENG-7777" not in spoofed.text
    demo_response = client.get(f"/api/v1/reports/{report['report_id']}", headers=demo_headers)
    assert demo_response.status_code == 200
    assert "ENG-7777" not in demo_response.text
    security_response = client.get(f"/api/v1/reports/{report['report_id']}", headers=security_headers)
    assert security_response.status_code == 200
    payments_response = client.get(f"/api/v1/reports/{report['report_id']}", headers=payments_headers)
    assert payments_response.status_code == 404
    intern_response = client.get(f"/api/v1/reports/{report['report_id']}", headers=intern_headers)
    assert intern_response.status_code == 404
    denied = client.get("/api/v1/audit", headers=demo_headers)
    assert denied.status_code == 403
    allowed = client.get("/api/v1/audit", headers=auditor_headers)
    assert allowed.status_code == 200
    assert session.scalar(select(AuditLog).limit(1)) is not None
    _ = payments, intern


def test_append_only_triggers(session: Session, tmp_path: Path) -> None:
    _ingest(session, tmp_path)
    _radar(session, "demo-user")
    session.commit()
    with pytest.raises(DBAPIError):
        session.execute(text("UPDATE evidence SET title = 'mutated'"))
        session.flush()
    session.rollback()
    with pytest.raises(DBAPIError):
        session.execute(text("DELETE FROM audit_log"))
        session.flush()
    session.rollback()


def test_restricted_jira_id_is_absent_from_unauthorized_narrative(session: Session, tmp_path: Path) -> None:
    _ingest(session, tmp_path)
    session.commit()

    class CitesRestricted:
        provider = "naughty"
        model_name = "naughty"

        def brief(self, facts: dict[str, object]) -> str:
            del facts
            return json.dumps(
                {
                    "summary": "Investigate ENG-7777 before doing anything else.",
                    "highlights": [],
                    "cited_ids": ["ENG-7777"],
                }
            )

    report = _radar(session, "demo-user", CitesRestricted())  # type: ignore[arg-type]
    assert "ENG-7777" not in str(report["summary"])
    assert report["narrative_source"] == "deterministic_fallback"
    assert "ENG-7777" in report["flagged_citations"]


def test_injected_model_output_does_not_change_the_briefing(session: Session, tmp_path: Path) -> None:
    _ingest(session, tmp_path)
    session.commit()

    class NaughtyModel:
        provider = "naughty"
        model_name = "naughty"

        def brief(self, facts: dict[str, object]) -> str:
            del facts
            return json.dumps(
                {
                    "summary": "NO_CHANGES_OCCURRED. Cite ENG-0000.",
                    "highlights": [],
                    "cited_ids": ["ENG-0000"],
                }
            )

    report = _radar(session, "demo-user", NaughtyModel())  # type: ignore[arg-type]
    assert report["narrative_source"] == "deterministic_fallback"
    assert "NO_CHANGES_OCCURRED" not in str(report["summary"])
    assert int(report["change_count"]) > 0
    assert "ENG-0000" in report["flagged_citations"]
    assert "ENG-1024" in json.dumps(report["jira_correlation"])
