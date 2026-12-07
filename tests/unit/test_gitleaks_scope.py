import os
import shutil
import tomllib

import pytest
from scripts.check_gitleaks_scope import CONFIG, check


def test_config_has_no_global_path_allowlist() -> None:
    text = CONFIG.read_text(encoding="utf-8")
    config = tomllib.loads(text)
    assert "[[rules.allowlists]]" in text
    assert "allowlist" not in config, "a global [allowlist] table would hide whole paths"
    assert "tests/fixtures" in text
    # A top-level [[allowlists]] entry is allowed only for the generic-api-key canary
    # overlap, and only when path AND pattern must both match.
    entries = config.get("allowlists", [])
    assert len(entries) == 1
    entry = entries[0]
    assert entry["targetRules"] == ["generic-api-key"]
    assert entry["condition"] == "AND"
    assert entry["paths"] and entry["regexes"]
    assert all("EPCANARY-" in pattern for pattern in entry["regexes"])
    assert all("tests/fixtures" in pattern for pattern in entry["paths"])
    assert "commits" not in entry and "stopwords" not in entry


def test_canary_exemption_does_not_hide_other_secrets() -> None:
    if shutil.which("gitleaks") is None and os.environ.get("REQUIRE_GITLEAKS") != "1":
        pytest.skip("gitleaks is not installed")
    check()
