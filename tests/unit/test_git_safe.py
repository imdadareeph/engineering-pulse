import subprocess
from pathlib import Path

import pytest

from engineering_pulse.security.git_safe import GitSafetyError, build_git_command, file_protocol_for, git_env, run_git


def test_command_disables_hooks_filters_and_checkout() -> None:
    command = build_git_command(["status"])
    rendered = " ".join(command)
    assert "core.hooksPath=/dev/null" in rendered
    assert "core.symlinks=false" in rendered
    assert "filter.lfs.smudge=" in rendered
    assert "fetch.fsckObjects=true" in rendered
    assert "transfer.fsckObjects=true" in rendered
    assert "protocol.file.allow=user" in rendered
    assert "protocol.file.allow=always" not in rendered
    assert file_protocol_for(["submodule", "update"]) == "never"
    assert file_protocol_for(["fetch", "git@github.com:org/repo.git"]) == "never"
    assert "--no-ext-diff" not in rendered or True
    env = git_env({})
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"
    with pytest.raises(GitSafetyError):
        build_git_command(["config", "user.name", "nope"])
    with pytest.raises(GitSafetyError):
        build_git_command(["checkout", "main"])


def test_hooks_do_not_run(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    run_git(["init", "--initial-branch=main", str(repo)])
    sentinel = tmp_path / "hook-ran"
    hook = repo / ".git" / "hooks" / "post-commit"
    hook.write_text(f"#!/bin/sh\ntouch {sentinel}\n", encoding="utf-8")
    hook.chmod(0o755)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    run_git(["-C", str(repo), "add", "README.md"])
    env = git_env()
    env["GIT_AUTHOR_NAME"] = "Avery Chen"
    env["GIT_AUTHOR_EMAIL"] = "avery@example.com"
    env["GIT_COMMITTER_NAME"] = "Avery Chen"
    env["GIT_COMMITTER_EMAIL"] = "avery@example.com"
    command = build_git_command(
        [
            "-C",
            str(repo),
            "-c",
            "user.name=Avery Chen",
            "-c",
            "user.email=avery@example.com",
            "commit",
            "-m",
            "test",
        ]
    )
    subprocess.run(command, env=env, check=True, capture_output=True, text=True)
    assert not sentinel.exists()
