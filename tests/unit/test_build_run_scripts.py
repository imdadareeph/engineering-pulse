import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = (ROOT / "build.sh", ROOT / "run.sh")


def test_scripts_parse_and_stay_local() -> None:
    for script in SCRIPTS:
        text = script.read_text(encoding="utf-8")
        assert "set -euo pipefail" in text
        assert "0.0.0.0" not in text
        assert "curl" not in text
        assert "| bash" not in text
        assert "| sh" not in text
        completed = subprocess.run(["bash", "-n", str(script)], check=False, capture_output=True, text=True)
        assert completed.returncode == 0, completed.stderr
