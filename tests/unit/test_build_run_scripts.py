import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = (ROOT / "build.sh", ROOT / "run.sh")
# A bind, listen, --host, or HOST= assignment. A comparison or case arm may name the address.
BIND_ASSIGNMENT = re.compile(
    r"(?i)(?:--host(?:=|\s+)|(?:^|[\s;])(?:\w*_)?HOST\s*=\s*|bind(?:-address)?(?:=|\s+)|listen(?:-address)?(?:=|\s+))['\"]?0\.0\.0\.0"
)


def test_scripts_parse_and_do_not_bind_wide() -> None:
    for script in SCRIPTS:
        text = script.read_text(encoding="utf-8")
        assert "set -euo pipefail" in text
        assert "curl" not in text
        assert "| bash" not in text
        assert "| sh" not in text
        assert BIND_ASSIGNMENT.search(text) is None, script.name
        completed = subprocess.run(["bash", "-n", str(script)], check=False, capture_output=True, text=True)
        assert completed.returncode == 0, completed.stderr


def _judge(listener_text: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; printf "%s\\n" "$2" | judge_ollama_listeners',
            "bash",
            str(ROOT / "run.sh"),
            listener_text,
        ],
        check=False,
        capture_output=True,
        text=True,
    )


def test_wide_ollama_listeners_are_refused() -> None:
    samples = (
        "n0.0.0.0:11434",
        "n*:11434",
        "n[::]:11434",
        "n:::11434",
        "LISTEN 0 128 0.0.0.0:11434 0.0.0.0:*",
        "n127.0.0.1:11434\nn0.0.0.0:11434",
    )
    for sample in samples:
        result = _judge(sample)
        assert result.returncode != 0, sample
        assert "not localhost" in result.stderr


def test_loopback_ollama_listeners_pass() -> None:
    samples = (
        "n127.0.0.1:11434",
        "n[::1]:11434",
        "nlocalhost:11434",
        "LISTEN 0 128 127.0.0.1:11434 0.0.0.0:*",
        "LISTEN 0 128 [::1]:11434 [::]:*",
    )
    for sample in samples:
        result = _judge(sample)
        assert result.returncode == 0, f"{sample}\n{result.stderr}"


def test_lsof_command_override_refuses_a_wide_bind() -> None:
    result = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; PULSE_LSOF_CMD="$2" ollama_is_local',
            "bash",
            str(ROOT / "run.sh"),
            "printf '%s\\n' 'n0.0.0.0:11434'",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "not localhost" in result.stderr


def test_configured_wide_ollama_host_is_refused() -> None:
    result = subprocess.run(
        ["bash", "-c", 'source "$1"; OLLAMA_HOST=0.0.0.0 ollama_host_is_local', "bash", str(ROOT / "run.sh")],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "OLLAMA_HOST" in result.stderr
