import re
import shutil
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


def _install(bindir: Path, name: str, body: str) -> None:
    bindir.mkdir(parents=True, exist_ok=True)
    path = bindir / name
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def test_fake_lsof_on_path_refuses_wide_and_accepts_loopback(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    _install(bindir, "lsof", "#!/bin/sh\nprintf '%s\\n' 'n0.0.0.0:11434'\n")
    env = dict(**{key: value for key, value in __import__("os").environ.items() if key != "PULSE_LSOF_CMD"})
    env["PATH"] = f"{bindir}:{env.get('PATH', '')}"
    wide = subprocess.run(
        ["bash", "-c", 'source "$1"; ollama_is_local', "bash", str(ROOT / "run.sh")],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert wide.returncode != 0
    assert "not localhost" in wide.stderr
    _install(bindir, "lsof", "#!/bin/sh\nprintf '%s\\n' 'n127.0.0.1:11434'\n")
    loop = subprocess.run(
        ["bash", "-c", 'source "$1"; ollama_is_local', "bash", str(ROOT / "run.sh")],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert loop.returncode == 0, loop.stderr


def test_missing_lsof_and_ss_refuses(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    real_dirname = shutil.which("dirname")
    assert real_dirname is not None
    (bindir / "dirname").symlink_to(real_dirname)
    env = {"PATH": str(bindir), "HOME": str(tmp_path)}
    result = subprocess.run(
        ["/bin/bash", "-c", 'source "$1"; ollama_is_local', "bash", str(ROOT / "run.sh")],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode != 0
    assert "Neither lsof nor ss" in result.stderr


def test_secrets_stay_out_of_trace(tmp_path: Path) -> None:
    password = "db-pass-zz-unique"
    token = "sess-token-zz-unique"
    bindir = tmp_path / "bin"
    _install(
        bindir,
        "python3",
        "#!/bin/sh\n"
        "case \"$*\" in\n"
        "  *get_secret*) printf '%s' '" + password + "' ;;\n"
        "  *issue_session_token*) printf '%s' '" + token + "' ;;\n"
        "esac\nexit 0\n",
    )
    _install(bindir, "lsof", "#!/bin/sh\nprintf '%s\\n' 'n127.0.0.1:11434'\n")
    _install(bindir, "make", "#!/bin/sh\nexit 0\n")
    _install(bindir, "docker", "#!/bin/sh\nexit 0\n")
    env = {
        "PATH": f"{bindir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "PYTHON": str(bindir / "python3"),
        "PULSE_DB_PASSWORD": "",
    }
    result = subprocess.run(
        ["bash", "-x", str(ROOT / "run.sh")],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
    )
    combined = result.stdout + result.stderr
    assert password not in combined
    assert token not in combined


def test_stop_does_not_pass_volume_flags(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    record = tmp_path / "docker-args"
    _install(
        bindir,
        "docker",
        "#!/bin/sh\nprintf '%s\\n' \"$*\" >> '" + str(record) + "'\nexit 0\n",
    )
    env = dict(**{key: value for key, value in __import__("os").environ.items()})
    env["PATH"] = f"{bindir}:{env.get('PATH', '')}"
    result = subprocess.run(
        [str(ROOT / "run.sh"), "stop"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr
    recorded = record.read_text(encoding="utf-8")
    assert "compose" in recorded and "down" in recorded
    assert "--volumes" not in recorded
    assert " -v" not in f" {recorded}"
    assert not recorded.strip().endswith("-v")


def test_dashboard_flag_stays_on_loopback() -> None:
    script = (ROOT / "run.sh").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:3000" in script
    assert "--profile dashboard" in script
    assert "127.0.0.1:3000:3000" in compose
    assert "0.0.0.0:3000" not in compose
    assert "PULSE_LSOF_CMD" not in script


def test_configured_wide_ollama_host_is_refused() -> None:
    result = subprocess.run(
        ["bash", "-c", 'source "$1"; OLLAMA_HOST=0.0.0.0 ollama_host_is_local', "bash", str(ROOT / "run.sh")],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "OLLAMA_HOST" in result.stderr
