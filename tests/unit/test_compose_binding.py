
import yaml

from engineering_pulse.settings import REPO_ROOT


def test_compose_binds_localhost_and_requires_a_password() -> None:
    document = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    postgres = document["services"]["postgres"]
    dashboard = document["services"]["dashboard"]
    assert postgres["ports"] == ["127.0.0.1:5432:5432"]
    assert dashboard["ports"] == ["127.0.0.1:3000:3000"]
    password = postgres["environment"]["POSTGRES_PASSWORD"]
    assert "pulse" != password
    assert "PULSE_DB_PASSWORD" in password
    assert "required" in password
    image = postgres["image"]
    assert "@sha256:" in image
    assert image.startswith("pgvector/pgvector:pg16@")
    dockerfile = (REPO_ROOT / "dashboard" / "Dockerfile").read_text(encoding="utf-8")
    assert "npm ci" in dockerfile
    assert "@sha256:" in dockerfile
    assert (REPO_ROOT / "dashboard" / "package-lock.json").is_file()
