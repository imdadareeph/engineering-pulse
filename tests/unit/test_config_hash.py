from dataclasses import fields

from engineering_pulse.connectors.config_extract import diff_config_maps, parse_config
from engineering_pulse.util import hmac_sha256

SALT = "test-salt"
PASSWORD = "SuperSecretPasswordValue123"


def test_value_changes_store_hashes_only() -> None:
    previous = parse_config("application.yml", f"spring:\n  datasource:\n    password: {PASSWORD}\n")
    current = parse_config(
        "application.yml",
        "spring:\n  datasource:\n    password: RotatedValue456\n    pool-size: 20\n",
    )
    changes = diff_config_maps(previous, current, salt=SALT)
    assert [field.name for field in fields(changes[0])] == [
        "key_path",
        "change_type",
        "value_hash",
        "previous_value_hash",
        "sensitive",
    ]
    by_key = {change.key_path: change for change in changes}
    password = by_key["spring.datasource.password"]
    assert password.change_type == "value_changed"
    assert password.sensitive is True
    assert password.value_hash == hmac_sha256("RotatedValue456", SALT)
    assert password.previous_value_hash == hmac_sha256(PASSWORD, SALT)
    assert PASSWORD not in str(password)
    assert "RotatedValue456" not in str(password)
    assert by_key["spring.datasource.pool-size"].change_type == "added"


def test_properties_round_trip() -> None:
    parsed = parse_config("application.properties", "feature.flag.payments=false\n# comment\n")
    assert parsed == {"feature.flag.payments": "false"}
