# deploy/

SecurityBot owns this directory. The intended layout:

- `deploy/docker-compose.override.yml` — host-specific port and volume overrides. The root compose file already runs Postgres with pgvector. Ollama stays on the host.
- `deploy/launchd/` or `deploy/systemd/` — schedules for `engineering-pulse worker` and a native Ollama service.
- `deploy/gitleaks/` — the pre-commit hook installer. CI already runs gitleaks via `.gitleaks.toml`.

Do not put source tokens, keychain exports, or customer configuration in this directory.
