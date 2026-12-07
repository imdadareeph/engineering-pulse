"""Prove the canary allowlist does not hide other secrets.

Requires the gitleaks binary on PATH (CI installs v8.30.1). Two temporary files
are scanned with this repo's config:

- a provider-shaped token under tests/fixtures/ must be reported
- an EPCANARY token outside tests/fixtures/ must be reported
- an EPCANARY token inside tests/fixtures/ must not be reported
- an EPCANARY assignment inside tests/fixtures/ must not be reported by
  generic-api-key, but a different high-entropy assignment there must be
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG = REPO_ROOT / ".gitleaks.toml"


def _provider_shaped_token() -> str:
    # Built at runtime so this source file is not itself a gitleaks finding.
    # Charset matches the default aws-access-token rule: AKIA plus 16 base32 chars.
    return ("AK" + "IA") + ("M7K3P5R2" + "T4W6Y2ZB")


def _canary() -> str:
    return "EPCANARY-" + ("k7Qm9nP2" + "rT5vX8zA" + "3bC6dE1f")


def _generic_secret() -> str:
    # Runtime-built high-entropy value that is not an EPCANARY token.
    return "Zq8xT3mW" + "9vL2nB7c" + "D4fG6hJ1" + "kP5rS0aE"


def check(gitleaks: str | None = None) -> None:
    binary = gitleaks or shutil.which("gitleaks")
    if not binary:
        raise SystemExit("gitleaks is not on PATH")
    canary = _canary()
    provider = _provider_shaped_token()
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        fixture = root / "tests" / "fixtures"
        outside = root / "src"
        fixture.mkdir(parents=True)
        outside.mkdir()
        (fixture / "provider.txt").write_text(f"token={provider}\n", encoding="utf-8")
        (fixture / "canary.txt").write_text(f"token={canary}\n", encoding="utf-8")
        (outside / "canary.txt").write_text(f"token={canary}\n", encoding="utf-8")
        (fixture / "generic_canary.txt").write_text(f'api_key = "{canary}"\n', encoding="utf-8")
        (fixture / "generic_other.txt").write_text(f'secret_key = "{_generic_secret()}"\n', encoding="utf-8")
        report_path = root / "report.json"
        completed = subprocess.run(
            [
                binary,
                "detect",
                "--no-git",
                "--source",
                str(root),
                "--config",
                str(CONFIG),
                "--report-format",
                "json",
                "--report-path",
                str(report_path),
                "--exit-code",
                "1",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode not in {0, 1}:
            raise SystemExit(completed.stderr.strip() or completed.stdout.strip() or "gitleaks failed")
        findings = json.loads(report_path.read_text(encoding="utf-8") or "[]")
        flagged = {(item.get("RuleID"), item.get("File", "")) for item in findings}
        provider_hits = [item for item in flagged if item[0] == "aws-access-token" and "tests/fixtures/" in item[1]]
        outside_hits = [
            item for item in flagged if item[0] == "engineering-pulse-canary" and item[1].endswith("src/canary.txt")
        ]
        inside_hits = [
            item
            for item in flagged
            if item[0] == "engineering-pulse-canary" and "tests/fixtures/" in item[1]
        ]
        generic_canary_hits = [
            item for item in flagged if item[0] == "generic-api-key" and item[1].endswith("generic_canary.txt")
        ]
        generic_other_hits = [
            item for item in flagged if item[0] == "generic-api-key" and item[1].endswith("generic_other.txt")
        ]
        if generic_canary_hits:
            raise SystemExit(f"canary overlap with generic-api-key was flagged: {generic_canary_hits}")
        if not generic_other_hits:
            raise SystemExit(f"non-canary secret under tests/fixtures/ was not flagged: {sorted(flagged)}")
        if not provider_hits:
            raise SystemExit(f"provider-shaped token under tests/fixtures/ was not flagged: {sorted(flagged)}")
        if not outside_hits:
            raise SystemExit(f"canary outside tests/fixtures/ was not flagged: {sorted(flagged)}")
        if inside_hits:
            raise SystemExit(f"canary inside tests/fixtures/ was flagged: {inside_hits}")


def main() -> None:
    check()
    print("gitleaks scope ok")


if __name__ == "__main__":
    main()
