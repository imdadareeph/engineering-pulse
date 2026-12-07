import os
from pathlib import Path

from engineering_pulse.cli import _write_report


def test_report_file_and_folder_are_owner_only(tmp_path: Path) -> None:
    destination = tmp_path / "reports" / "drift.json"
    _write_report(destination, {"report_type": "drift", "findings": []})
    assert destination.is_file()
    assert destination.stat().st_mode & 0o777 == 0o600
    assert destination.parent.stat().st_mode & 0o777 == 0o700
    assert '"report_type": "drift"' in destination.read_text(encoding="utf-8")


def test_existing_output_folder_keeps_its_mode(tmp_path: Path) -> None:
    folder = tmp_path / "downloads"
    folder.mkdir()
    os.chmod(folder, 0o755)
    destination = folder / "drift.json"
    _write_report(destination, {"report_type": "drift", "findings": []})
    assert folder.stat().st_mode & 0o777 == 0o755
    assert destination.stat().st_mode & 0o777 == 0o600
