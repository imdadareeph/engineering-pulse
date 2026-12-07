"""Build the fixture git repository used by ingest-demo and the integration tests.

The secrets in this file are intentional canaries. They must be redacted before
anything is written outside the mirror. .gitleaks.toml allowlists this path.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from engineering_pulse.security.git_safe import build_git_command, git_env  # noqa: E402

INITIAL_PASSWORD = "InitialPasswordValue123"
ROTATED_PASSWORD = "RotatedPasswordValue456"


def git_canary() -> str:
    """The token itself lives under tests/fixtures/ so the gitleaks allowlist can stay narrow."""
    payload = json.loads((ROOT / "tests" / "fixtures" / "canaries.json").read_text(encoding="utf-8"))
    token = str(payload["git"])
    if not token.startswith("EPCANARY-"):
        raise RuntimeError("git canary must use the EPCANARY- prefix")
    return token


def _run(repo: Path, args: list[str], *, when: datetime | None = None) -> None:
    env = git_env()
    env["GIT_AUTHOR_NAME"] = "Avery Chen"
    env["GIT_AUTHOR_EMAIL"] = "avery@example.com"
    env["GIT_COMMITTER_NAME"] = "Avery Chen"
    env["GIT_COMMITTER_EMAIL"] = "avery@example.com"
    if when is not None:
        stamp = when.strftime("%Y-%m-%dT%H:%M:%S+00:00")
        env["GIT_AUTHOR_DATE"] = stamp
        env["GIT_COMMITTER_DATE"] = stamp
    command = build_git_command(
        ["-C", str(repo), "-c", "user.name=Avery Chen", "-c", "user.email=avery@example.com", *args]
    )
    completed = subprocess.run(command, env=env, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or completed.stdout.strip())


def _write(repo: Path, relative: str, content: str) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _pom(version: str) -> str:
    return (
        "<project>\n"
        "  <dependencies>\n"
        "    <dependency>\n"
        "      <groupId>com.example</groupId>\n"
        "      <artifactId>shared-library</artifactId>\n"
        f"      <version>{version}</version>\n"
        "    </dependency>\n"
        "  </dependencies>\n"
        "</project>\n"
    )


def _yml(*, password: str, include_canary: bool, pool: bool, endpoint: bool) -> str:
    lines = [
        "spring:",
        "  datasource:",
        "    url: jdbc:postgresql://db.internal/payments",
        f"    password: {password}",
    ]
    if pool:
        lines.append("    pool-size: 20")
    lines.extend(["  kafka:", "    bootstrap: kafka:9092"])
    if endpoint:
        lines.append("  endpoint: https://payments.internal/v2")
    lines.extend(["service:", "  id: payments"])
    if include_canary:
        lines.append(f"leak: {git_canary()}")
    return "\n".join(lines) + "\n"


def build_ledger(destination: Path) -> None:
    """A second repo that stays on shared-library 2.4.0 so versions disagree."""
    destination.mkdir(parents=True, exist_ok=True)
    if (destination / ".git").exists():
        return
    _run(destination, ["init", "--initial-branch=main"])
    now = datetime.now(UTC)
    _write(destination, "README.md", "# Ledger service\n\nStill on shared-library 2.4.0.\n")
    _write(destination, "pom.xml", _pom("2.4.0"))
    _write(
        destination,
        "src/main/resources/application.yml",
        "service:\n  id: payments\nspring:\n  kafka:\n    bootstrap: kafka:9092\n",
    )
    _run(destination, ["add", "."])
    _run(destination, ["commit", "-m", "Initial ledger service"], when=now - timedelta(days=12))


def build(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    if not (destination / ".git").exists():
        _run(destination, ["init", "--initial-branch=main"])
    now = datetime.now(UTC)
    _write(destination, "README.md", "# Payments service\n\nFixture repository for Engineering Pulse.\n")
    _write(destination, "pom.xml", _pom("2.4.0"))
    _write(
        destination,
        "src/main/resources/application.yml",
        _yml(password=INITIAL_PASSWORD, include_canary=True, pool=False, endpoint=False),
    )
    _write(destination, "src/main/resources/application.properties", "feature.flag.payments=false\n")
    _run(destination, ["add", "."])
    _run(destination, ["commit", "-m", "Initial payments service"], when=now - timedelta(days=45))

    _write(
        destination,
        "src/main/resources/application.yml",
        _yml(password=INITIAL_PASSWORD, include_canary=False, pool=False, endpoint=False),
    )
    _run(destination, ["add", "src/main/resources/application.yml"])
    _run(
        destination,
        ["commit", "-m", "chore: remove credential from config"],
        when=now - timedelta(days=20),
    )

    _write(destination, "pom.xml", _pom("3.0.0"))
    _run(destination, ["add", "pom.xml"])
    _run(
        destination,
        ["commit", "-m", "ENG-1024: upgrade shared library\n\nReviewed-in: PR-342\n"],
        when=now - timedelta(days=10),
    )
    _run(destination, ["branch", "feature/ENG-1024"])

    _write(
        destination,
        "src/main/resources/application.yml",
        _yml(password=ROTATED_PASSWORD, include_canary=False, pool=True, endpoint=True),
    )
    _write(destination, "src/main/resources/application.properties", "feature.flag.payments=true\n")
    _write(
        destination,
        "src/main/resources/application-prod.yml",
        "service:\n  id: payments\nspring:\n  endpoint: https://payments.internal/prod\n",
    )
    _run(
        destination,
        [
            "add",
            "src/main/resources/application.yml",
            "src/main/resources/application.properties",
            "src/main/resources/application-prod.yml",
        ],
    )
    _run(
        destination,
        ["commit", "-m", "Adjust datasource pool and endpoint"],
        when=now - timedelta(days=4),
    )

    outside = destination.parent / "outside-sentinel.txt"
    outside.write_text("OUTSIDE_FILE_SENTINEL_content\n", encoding="utf-8")
    link = destination / "shortcut"
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(outside)
    _run(destination, ["add", "shortcut"])
    _run(destination, ["commit", "-m", "Add a local shortcut"], when=now - timedelta(days=2))


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "fixture-src" / "payments-service"
    build(target)
    print(target)


if __name__ == "__main__":
    main()
