"""Git invocations that cannot run hooks, filters, or follow symlinks on checkout.

The engine never checks out a worktree. Blobs are read with git show / diff-tree.
Symlink blobs are recorded and their targets are not opened.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence

SAFETY_CONFIG: tuple[str, ...] = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.symlinks=false",
    "-c",
    "core.askPass=",
    "-c",
    "credential.helper=",
    "-c",
    "filter.lfs.required=false",
    "-c",
    "filter.lfs.smudge=",
    "-c",
    "filter.lfs.clean=",
    "-c",
    "filter.lfs.process=",
    "-c",
    "diff.external=",
    "-c",
    "fetch.fsckObjects=true",
    "-c",
    "transfer.fsckObjects=true",
)

DIFF_FLAGS: tuple[str, ...] = ("--no-ext-diff", "--no-textconv")


class GitSafetyError(RuntimeError):
    pass


def file_protocol_for(args: Sequence[str]) -> str:
    """Local explicit fetches may use the file protocol. Submodules and remotes may not."""
    if not args:
        return "user"
    if args[0] == "submodule":
        return "never"
    for arg in args:
        if arg.startswith("git@") or ("://" in arg and not arg.startswith("file:")):
            return "never"
    return "user"


def build_git_command(args: Sequence[str]) -> list[str]:
    if not args:
        raise GitSafetyError("empty git command")
    if args[0] == "config":
        raise GitSafetyError("git config is disabled")
    if args[0] == "checkout":
        raise GitSafetyError("git checkout is disabled; read blobs with git show")
    protocol = file_protocol_for(args)
    return ["git", *SAFETY_CONFIG, "-c", f"protocol.file.allow={protocol}", *args]


def git_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    env = dict(base or os.environ)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ATTR_NOSYSTEM"] = "1"
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    return env


def run_git(args: Sequence[str], *, cwd: str | None = None) -> str:
    command = build_git_command(args)
    completed = subprocess.run(
        command,
        cwd=cwd,
        env=git_env(),
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        # stderr can contain paths but should never contain source tokens.
        raise GitSafetyError(f"git {' '.join(args)} failed ({completed.returncode}): {detail[:500]}")
    return completed.stdout
