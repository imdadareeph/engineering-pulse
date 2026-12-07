import sys
from pathlib import Path

import pytest

from engineering_pulse.settings import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "tests" / "fixtures" / "qa_org"))
from build_fixture_org import MARKER, build_fixture_org  # noqa: E402


def test_refuses_repo_root() -> None:
    with pytest.raises(ValueError, match="git work tree"):
        build_fixture_org(REPO_ROOT)


def test_refuses_path_inside_repo() -> None:
    with pytest.raises(ValueError, match="git work tree"):
        build_fixture_org(REPO_ROOT / ".fixture-org")


def test_refuses_non_empty_folder_without_marker(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_text("precious", encoding="utf-8")
    with pytest.raises(ValueError, match="marker"):
        build_fixture_org(tmp_path)
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "precious"


def test_rebuilds_folder_it_created(tmp_path: Path) -> None:
    out = tmp_path / "org"
    build_fixture_org(out)
    assert (out / MARKER).is_file()
    build_fixture_org(out)
    assert (out / "svc-orders").is_dir()
