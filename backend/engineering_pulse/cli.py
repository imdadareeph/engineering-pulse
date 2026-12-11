"""Command line entry points for ingest and Change Radar."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from engineering_pulse.analyzers.change_radar import generate_change_radar
from engineering_pulse.analyzers.drift import generate_drift
from engineering_pulse.db import session_scope
from engineering_pulse.demo.run import ingest_demo
from engineering_pulse.llm.ollama import build_model
from engineering_pulse.llm.registry import base_url_for, model_for_provider
from engineering_pulse.security.authz import principal_by_external_id
from engineering_pulse.security.keychain import configure_keyring, get_or_create_db_password
from engineering_pulse.security.logging import install_redacting_logs
from engineering_pulse.security.projection import load_caller_scope, project_report_content
from engineering_pulse.security.session_token import issue_session_token
from engineering_pulse.settings import get_settings
from engineering_pulse.util import resolve_window


def _print_briefing(report: dict[str, Any]) -> None:
    window = report["window"]
    print(f"Change Radar — {window['label']}")
    print(f"Window: {window['start']} .. {window['end']}")
    print(f"Principal: {report['principal']}")
    print()
    print(report["summary"])
    print()
    print("Repository activity:")
    for row in report["repository_activity"]:
        print(f"- {row['repository']}: {row['commits']} commits")
    print()
    print("Jira correlation:")
    links = report["jira_correlation"]
    if not links:
        print("- none")
    for link in links:
        pull = f" via {link['pull_request']}" if link.get("pull_request") else ""
        print(f"- {link['jira_key']} <- {str(link['revision'])[:12]}{pull}")
    print()
    print("Configuration:")
    for change in report["configuration_changes"]:
        print(f"- {change['path']} {change['key_path']} {change['change_type']}")
    print()
    print("Secret exposure:")
    secrets = report["secret_exposure"]
    if not secrets:
        print("- none")
    for finding in secrets:
        print(f"- {finding['severity']}: {finding['title']}")
    print()
    print(f"Report id: {report['report_id']}")


def _print_drift(report: dict[str, Any]) -> None:
    window = report["window"]
    print(f"Drift — {window['label']}")
    print(f"Window: {window['start']} .. {window['end']}")
    print(f"Principal: {report['principal']}")
    print()
    print(report["summary"])
    print()
    findings = report["findings"]
    if not findings:
        print("Findings: none")
    for finding in findings:
        print(f"- {finding['finding_type']}: {finding['title']}")
        correlation = finding.get("correlation") or {}
        jira = ", ".join(correlation.get("jira_keys") or []) or "none"
        pages = ", ".join(correlation.get("confluence_pages") or []) or "none"
        commits = ", ".join(str(item)[:12] for item in (correlation.get("commits") or [])) or "none"
        print(f"  jira {jira}; confluence {pages}; commits {commits}")
        for evidence in finding.get("evidence") or []:
            print(f"  evidence {evidence['source_type']} {evidence['uri']}")
    print()
    print(f"Report id: {report['report_id']}")


def main(argv: list[str] | None = None) -> None:
    install_redacting_logs()
    settings = get_settings()
    configure_keyring(settings.keyring_backend)
    parser = argparse.ArgumentParser(prog="engineering-pulse")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("ingest-demo")
    sub.add_parser("print-db-password")
    radar = sub.add_parser("radar")
    radar.add_argument("--days", type=int, default=30)
    radar.add_argument("--window", default=None)
    radar.add_argument("--principal", default="demo-user")
    radar.add_argument("--repository", default=None)
    radar.add_argument("--finding-type", default=None)
    drift = sub.add_parser("drift")
    drift.add_argument("--days", type=int, default=30)
    drift.add_argument("--window", default=None)
    drift.add_argument("--principal", default="demo-user")
    drift.add_argument("--repository", default=None)
    drift.add_argument("--finding-type", default=None)
    args = parser.parse_args(argv)

    if args.command == "print-db-password":
        print(get_or_create_db_password())
        return

    if args.command == "ingest-demo":
        with session_scope(settings) as session:
            result = ingest_demo(session, settings=settings)
        print(json.dumps(result, indent=2))
        return

    issue_session_token(args.principal)
    start, end, label = resolve_window(days=args.days, window=args.window)
    with session_scope(settings) as session:
        principal = principal_by_external_id(session, args.principal)
        if principal is None:
            raise SystemExit(f"unknown principal {args.principal}")
        from sqlalchemy import select

        from engineering_pulse.models import Project

        project = session.scalar(select(Project).limit(1))
        if project is None:
            raise SystemExit("no project ingested; run ingest-demo first")
        common = {
            "principal_id": principal.id,
            "principal_external_id": principal.external_id,
            "organization_id": project.organization_id,
            "project_id": project.id,
            "start": start,
            "end": end,
            "label": label,
            "repository": args.repository,
            "finding_type": getattr(args, "finding_type", None),
        }
        if args.command == "drift":
            report = generate_drift(session, **common)
            filename = "drift.json"
        else:
            base_url = base_url_for(settings.llm_provider, settings)
            model = build_model(
                settings.llm_provider,
                model_for_provider(settings.llm_provider, settings),
                base_url,
                allow_remote=settings.allow_remote_llm,
                principal_id=principal.id,
                session=session,
            )
            report = generate_change_radar(session, model=model, **common)
            filename = "latest.json"
        scope = load_caller_scope(session, principal.id)
        report = project_report_content(
            report,
            scope["visible"],
            visible_jira=scope["jira"],
            visible_pages=scope["pages"],
        )
    out = Path(settings.data_dir) / "reports" / filename
    _write_report(out, report)
    if args.command == "drift":
        _print_drift(report)
    else:
        _print_briefing(report)


def _write_report(path: Path, report: dict[str, Any]) -> None:
    """Write a report so only the local user can read the file.

    Directories this call creates are mode 0700. A directory that already
    existed keeps its mode, so writing into ~/Downloads does not lock it down.
    """
    _create_private_directories(path.parent)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")
    os.chmod(path, 0o600)


def _create_private_directories(directory: Path) -> None:
    """Create missing parents as 0700. Never chmod a directory that already exists."""
    missing: list[Path] = []
    current = directory
    while not current.exists():
        missing.append(current)
        parent = current.parent
        if parent == current:
            break
        current = parent
    for folder in reversed(missing):
        try:
            folder.mkdir(mode=0o700, exist_ok=False)
        except FileExistsError:
            continue
        os.chmod(folder, 0o700)


if __name__ == "__main__":
    main()
