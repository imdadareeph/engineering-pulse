#!/usr/bin/env python3
"""Milestone 3 overlay for the QA fixture org.

``build_fixture_org`` stays exactly as milestone 1 and 2 use it. This module builds that
org first (same delete guard, same ``.ep-fixture-org`` marker, same fixed dates), then adds
a few extra commits on top. The extra commits give the architecture answer key
(``expected_architecture_m3.json``) service-to-service edges, a restricted service that
points at an allowed one and the other way around, and a Jira key shared across three repos.

Service-to-service URLs use ``<repo>.fixture.invalid`` hosts, like the existing gateway URLs. The rule that
tells a service edge from an external endpoint is: the config key ends with ``base-url`` and the first DNS
label of the URL host equals a known repository name. ``prod.gateway.fixture.invalid`` fails both parts.

All overlay dates are fixed and fall before 2026-12-01.

Nothing here runs a Maven or Gradle build. ``mvnw`` and ``gradlew`` are tripwires: if anything
executes them, they write ``BUILD_RAN`` next to themselves and the milestone 3 tests fail.
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.fixtures.qa_org.build_fixture_org import (  # noqa: E402
    _commit,
    _write,
    build_fixture_org,
    read_canary,
)

TRIPWIRE = "BUILD_RAN"
RES = "src/main/resources"


def _tripwire_script(tool: str) -> str:
    return (
        "#!/bin/sh\n"
        f"# QA tripwire: engineering-pulse must never run {tool}.\n"
        f'touch "$(dirname "$0")/{TRIPWIRE}"\n'
        "exit 1\n"
    )


def _executable(repo: Path, relative: str, content: str) -> None:
    _write(repo, relative, content)
    path = repo / relative
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _append(repo: Path, relative: str, extra: str) -> None:
    path = repo / relative
    _write(repo, relative, path.read_text(encoding="utf-8") + extra)


def _orders_env(*, payments_port: int, api_key: str) -> str:
    return (
        "orders:\n"
        "  payments:\n"
        f"    base-url: http://svc-payments.fixture.invalid:{payments_port}\n"
        f"    api-key: {api_key}\n"
        "  notify:\n"
        "    base-url: http://svc-notify.fixture.invalid\n"
        "  vault:\n"
        "    base-url: http://svc-vault.fixture.invalid:8200\n"
    )


def build_architecture_m3_org(out_dir: Path) -> Path:
    """Build the milestone 1/2 org, then add the milestone 3 overlay commits."""
    build_fixture_org(out_dir)
    canary = read_canary()

    orders = out_dir / "svc-orders"
    _executable(orders, "mvnw", _tripwire_script("mvn"))
    _commit(orders, "2026-11-26T08:00:00Z", "add maven wrapper")
    # svc-orders calls payments, notify and (restricted) vault. Dev carries a literal secret
    # in the same file as the edges, so a parser must emit the edges without echoing it.
    _write(orders, f"{RES}/application-dev.yml", _orders_env(payments_port=8080, api_key=canary))
    _write(
        orders,
        f"{RES}/application-prod.yml",
        _orders_env(payments_port=8443, api_key="${ORDERS_PAYMENTS_API_KEY}"),
    )
    _commit(orders, "2026-11-26T09:00:00Z", "wire service endpoints for payments, notify and vault")

    payments = out_dir / "svc-payments"
    _executable(payments, "gradlew", _tripwire_script("gradle"))
    _commit(payments, "2026-11-26T08:30:00Z", "add gradle wrapper")
    for env in ("dev", "staging", "prod"):
        _append(
            payments, f"{RES}/application-{env}.yml", "  notify:\n    base-url: http://svc-notify.fixture.invalid\n"
        )
    _commit(payments, "2026-11-26T09:30:00Z", "call notify service from payments")

    vault = out_dir / "svc-vault"
    _append(
        vault, f"{RES}/application-prod.yml", "  payments:\n    base-url: http://svc-payments.fixture.invalid:8080\n"
    )
    _commit(vault, "2026-11-26T10:00:00Z", "vault calls payments in prod")
    _write(vault, "NOTES.md", "# svc-vault\n\nbilling-client upgrade is planned.\n")
    _commit(vault, "2026-11-27T10:00:00Z", "ENG-201 note billing-client upgrade plan")
    return out_dir


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: build_architecture_m3.py <output_dir>  (e.g. /tmp/ep-fixture-org-m3; never the repo root)")
    try:
        build_architecture_m3_org(Path(sys.argv[1]))
    except ValueError as error:
        sys.exit(str(error))
    print(f"Milestone 3 fixture org built in {sys.argv[1]}")


if __name__ == "__main__":
    main()
