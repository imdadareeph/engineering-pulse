import os
import shutil

import pytest
from scripts.check_gitleaks_scope import CONFIG, check


def test_config_has_no_global_path_allowlist() -> None:
    text = CONFIG.read_text(encoding="utf-8")
    assert "[[rules.allowlists]]" in text
    assert "\n[allowlist]" not in text
    assert "\n[[allowlists]]" not in text
    assert "tests/fixtures" in text


def test_canary_exemption_does_not_hide_other_secrets() -> None:
    if shutil.which("gitleaks") is None and os.environ.get("REQUIRE_GITLEAKS") != "1":
        pytest.skip("gitleaks is not installed")
    check()
