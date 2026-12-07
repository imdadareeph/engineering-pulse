# Fixture layout

XBot can add more fixtures under this directory without changing the engine layout.

- `access/` — repository visibility manifests synced by the git connector.
- `jira/issues.json` — demo Jira payload, including a prompt-injection canary and a restricted issue.
- `confluence/pages.json` — demo Confluence payload, including an older revision that contains a canary secret.
- `jira/recorded/` and `confluence/recorded/` — API response fixtures for the Cloud and Data Center adapters.

Canary secrets use the prefix `EPCANARY-` plus a high-entropy suffix. That pattern is not an AWS, GitHub, or other provider key. The redactor and `.gitleaks.toml` both match `EPCANARY-[A-Za-z0-9]{20,}`. The gitleaks allowlist is only this directory. The same token anywhere else in the repo fails the scan. `canaries.json` is the copy the fixture builder reads. Ingest must redact every canary before it reaches the database, reports, or the redacted diff store.
