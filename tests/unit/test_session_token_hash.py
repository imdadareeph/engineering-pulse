import json
import os
import threading
from pathlib import Path

import pytest

from engineering_pulse.security.session_token import issue_session_token, resolve_session_token
from engineering_pulse.util import sha256_text


def test_store_keeps_the_hash_and_not_the_raw_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PULSE_DATA_DIR", str(tmp_path))
    issued = issue_session_token("qa-dev")
    path = tmp_path / "session-tokens.json"
    raw = path.read_text(encoding="utf-8")
    assert issued not in raw
    payload = json.loads(raw)
    assert "by_token" not in payload
    digest = sha256_text(issued)
    assert payload["by_hash"][digest] == "qa-dev"
    assert payload["by_principal"]["qa-dev"] == digest
    assert resolve_session_token(issued) == "qa-dev"
    assert resolve_session_token("not-a-session") is None
    workspace_store = Path("/workspace/data/session-tokens.json")
    if workspace_store.exists():
        assert issued not in workspace_store.read_text(encoding="utf-8")


def test_pulse_data_dir_is_read_when_the_token_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    monkeypatch.setenv("PULSE_DATA_DIR", str(first))
    from engineering_pulse.settings import get_settings

    cached = get_settings()
    monkeypatch.setenv("PULSE_DATA_DIR", str(second))
    issued = issue_session_token("qa-dev", settings=cached)
    assert (second / "session-tokens.json").is_file()
    assert not (first / "session-tokens.json").exists()
    assert resolve_session_token(issued, settings=cached) == "qa-dev"
    assert issued not in (second / "session-tokens.json").read_text(encoding="utf-8")


def test_legacy_raw_token_file_is_rewritten_as_a_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PULSE_DATA_DIR", str(tmp_path))
    path = tmp_path / "session-tokens.json"
    path.write_text(
        json.dumps({"by_token": {"legacy-token-value": "dev"}, "by_principal": {"dev": "legacy-token-value"}}),
        encoding="utf-8",
    )
    os.chmod(path, 0o600)
    assert resolve_session_token("legacy-token-value") == "dev"
    rewritten = path.read_text(encoding="utf-8")
    assert "legacy-token-value" not in rewritten
    assert issue_session_token("dev") == "legacy-token-value"


def test_concurrent_issues_keep_every_principal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PULSE_DATA_DIR", str(tmp_path))
    names = [f"principal-{index}" for index in range(8)]
    barrier = threading.Barrier(len(names))
    errors: list[BaseException] = []

    def issue(name: str) -> None:
        try:
            barrier.wait()
            issue_session_token(name)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=issue, args=(name,)) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    payload = json.loads((tmp_path / "session-tokens.json").read_text(encoding="utf-8"))
    assert set(payload["by_principal"]) == set(names)
    leftovers = [path.name for path in tmp_path.iterdir() if path.name.startswith(".session-tokens.json.")]
    assert leftovers == [".session-tokens.json.lock"]
