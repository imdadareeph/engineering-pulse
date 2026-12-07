# Progress

## UI checklist

Mirrors GitHub issue #14. A feature pull request ships the dashboard change or says "no UI impact" under a UI changes heading.

**Shipped**

- [x] Change Radar page (#1)
- [x] Drift page (#8), with ACL-projected metadata

**Milestone 3**

- [ ] Architecture page: React Flow service map with library, service-call and co-change edges, file and line evidence per edge, an export button, and the same ACL projection as the API. A hidden service looks exactly like one that doesn't exist ("not found").
- [ ] Architecture link in the navigation and on the home page

**AI providers**

- [x] Provider and model label on every generated answer
- [x] Persistent banner whenever a cloud provider is on, saying redacted, access-filtered data leaves this Mac
- [x] Read-only Settings/About panel. No key display or entry anywhere, and the session token stays server-side.

**General**

- [ ] Clear empty states on Drift and Architecture, plus consistent 401 and 404 states
- [ ] Check that `./run.sh --dashboard` keeps the dashboard on 127.0.0.1:3000 (test is on the scripts pull request)
- [ ] Finding detail view with its evidence list
- [ ] Demo fixture that triggers all four drift types

## Milestone 2 — cross-source drift and dashboard

Drift analyzers run on the same events, evidence, findings, and access checks as Change Radar.

- `DEPENDENCY_VERSION_INCONSISTENT` is unchanged: the latest declaration of one coordinate disagrees across repositories.
- `DEPENDENCY_UPGRADE_MISSED` is only when another repository's commit actually upgraded that coordinate and this repository is still older. The finding links that commit, its Jira keys, pull requests, and Confluence pages that mention the artifact.
- `CONFIG_KEY_MISSING_IN_ENV` and `CONFIG_DRIFT_UNTICKETED` compare salted hashes across `application` profiles and across repositories that share a `service.id` hash. Raw values are not stored. Endpoint, host, and url keys that differ without a Jira key are `CONFIG_DRIFT_UNTICKETED`.
- Doc-staleness is not part of this milestone. `DOCUMENTATION_STALE` is not emitted. The Delivery and Knowledge `xfail` markers in the answer-key suite are unchanged.
- `make drift` writes `data/reports/drift.json`. The API report type is `drift`. The dashboard has Change Radar and Drift pages that send the local session token and filter by window, repository, and finding type.
- Session tokens in `session-tokens.json` are SHA-256 hashes. Lookup is by that hash. The raw token stays in the keychain. Tests point `PULSE_DATA_DIR` at a temp directory.

Gradle (`build.gradle`, `build.gradle.kts`) and `package.json` join Maven as direct-dependency manifests. `ci.yml`, `.gitignore`, `.gitleaks.toml`, `SECURITY.md`, and `deploy/` were not changed.

## Security review fixes

On a branch after milestone 1:

- Postgres and the dashboard bind to `127.0.0.1` only. Compose has no default database password. `make up` loads keychain item `db-password` (creating it once) and Compose fails closed when `PULSE_DB_PASSWORD` is missing.
- The API requires `Authorization: Bearer` with a local session token stored in the OS keychain and a mode-0600 file. The server maps that token to a principal. `X-Pulse-Principal` cannot select or upgrade a principal. The CLI, skill, dashboard, and MCP adapter use the token.
- Git fetches verify objects (`fetch.fsckObjects`, `transfer.fsckObjects`). `protocol.file.allow` is `user` for local paths and `never` for submodules and non-file remotes. Hooks, filters, and symlinks stay disabled.
- Citation checks are exact ids against evidence the caller can see. Restricted keys such as `ENG-7777` and `SEC-7` are omitted from the narrative and recorded as flagged citations. Partial strings such as `EC-7` are not treated as matches.
- The canary scan covers every persisted text or JSON column and `embeddings.embedding`.
- The Postgres and dashboard images are pinned by version and digest. The dashboard installs from `package-lock.json` with `npm ci`.

`ci.yml`, `.gitignore`, and `.gitleaks.toml` were left for the security owner's pull request.

## Milestone 1 — done

The platform foundation and Change Radar run locally.

- Python 3.12 package, FastAPI, APScheduler worker, Alembic migration, Makefile, Docker Compose for Postgres with pgvector.
- Docs: `PRD.md`, `docs/architecture.md`, `docs/data-model.md`, this file.
- Schema: events with a NULL-safe fingerprint and `UNIQUE NULLS NOT DISTINCT`, immutable evidence, findings plus `finding_observations`, access entries separate from roles, append-only audit log, graph edges, pgvector table.
- Git mirror via `git fetch`, with hooks, filters, checkout, and symlink following disabled.
- Jira and Confluence adapters for Cloud and Data Center. Fixture mode replays recorded payloads. Live mode reads a per-source keychain token and refuses writes.
- Configuration extraction stores salted hashes, not values.
- Secret redaction before any write outside the mirror (diffs, excerpts, prompts, logs, indexed text). A secret in Git history becomes `SECRET_IN_HISTORY_ROTATE`. Finding type names are the `FindingType` enum in `backend/engineering_pulse/finding_types.py` and are listed in `docs/data-model.md`. The canary prefix is `EPCANARY-` (not a provider key). `.gitleaks.toml` matches that pattern. The `tests/fixtures/` exemption is a `[[rules.allowlists]]` on `engineering-pulse-canary` only, so other secrets in that folder are still reported. CI pins gitleaks v8.30.1 (SHA-256 verified) in a separate `gitleaks` job that scans full history. The `generic-api-key` overlap with canaries is exempted by a `[[allowlists]]` entry that needs both the `tests/fixtures/` path and the `EPCANARY-` pattern. The initial commit `69e7afb` assigned a high-entropy sample to a variable named `token` in `tests/unit/test_redactor.py`. That string is gone from the tree. `generic-api-key` ignores only that commit and path.
- Change Radar briefing for a time window, explicit Jira and PR correlation, deterministic stub, optional Ollama client with no tools. Citations that are not in the evidence table are dropped.
- REST API, `/engineering-pulse` skill, stdio MCP list/read/search tools, Next.js Change Radar page.
- Unit and integration tests, including a canary that plants a prompt injection and fake secrets. CI runs Ruff, mypy, pytest, and gitleaks.

`make up && make ingest-demo && make radar` is the demo. `make up` needs Docker. This workspace verified the same migrate, ingest, and radar commands against PostgreSQL 16 and pgvector installed on the host, because Docker was not available there.

## Decisions that differ from the original spec

- One database. Neo4j and Qdrant are interfaces only. Graph queries are recursive CTEs. Apache AGE was not added: milestone 1 walks are short, and AGE would add an extension and a second query language before the graph is large enough to need it.
- Ollama stays on the host. Compose does not run it. The demo provider is the stub so the briefing does not require a GPU or a pulled model. Set `PULSE_LLM_PROVIDER=ollama` and `PULSE_LLM_MODEL` to use a local model. The default model name is `Qwen4-35B-A3B`.
- Git history comes from a mirror, not the GitHub or GitLab API. Repository membership is a manifest next to the source config (`tests/fixtures/access/` in the demo). Jira and Confluence access lists come from their APIs.
- The impact formula's missing letters are B, D, S, R, and O, defined in `docs/data-model.md`.
- Report visibility is a superset check on the requester's stored access scope, not an exact set comparison. A narrower principal cannot open the report. A broader one can, because they can already see every record the report was allowed to include.
- Config values are never stored, including non-secret values such as URLs. The briefing names the key and the change type.
- Secrets in Jira and Confluence also become rotation findings, not only secrets in Git history. The Git ones use `secret_in_history_requires_rotation`.
- The local Compose database role is a superuser so the migration can create the `vector` extension. A later deploy should split a migration role from the application role. `deploy/` is reserved for that work.
- Maven, Gradle, and package.json direct versions are part of Change Radar and Drift. Transitive graphs and policy metadata are not started.
- Semantic embeddings are not computed. The pgvector table and store are in place for a local embedding model.
- The API process does not start the scheduler. `make worker` does.

## Where teammates add files

- `tests/fixtures/` — more recorded payloads, access manifests, and git fixtures. `tests/unit/` and `tests/integration/` are the current suites. `tests/evaluation/` is free for later ground-truth sets. Only `EPCANARY-` tokens are ignored under `tests/fixtures/`: by the `engineering-pulse-canary` rule exemption, and for the `generic-api-key` overlap only when path and pattern both match. A provider-shaped secret in that folder is still a gitleaks finding.
- `deploy/` — compose overrides, launchd or systemd units, and the gitleaks pre-commit hook. Root `SECURITY.md` (threat model, reporting, canary policy) and `deploy/README.md` (local deployment) describe the controls. The gitleaks pre-commit hook is pinned in `.pre-commit-config.yaml`. Implementation detail is in `docs/architecture.md`.
- `.gitignore` and the gitleaks CI step are already here.

## QA — answer-key suite

`tests/integration/test_answer_key.py` is the ground-truth suite for the fixture org under `tests/fixtures/qa_org/`. It does not change engine code or the demo fixtures.

- `build_fixture_org.py` (and `build_fixture_org.sh`, which calls it) writes svc-orders, svc-payments, svc-notify, and svc-legacy with the commit dates in the script. The canary is `EPCANARY-` plus the hex in `canary_token.txt`.
- Mock Jira and Confluence payloads use the Cloud field shape the ingest normalizers read. Group `security` still gates SEC-7 and PAGE-2. ENG-7777 is included as the demo's restricted issue so the security regressions can name both keys.
- `sources.yaml` and `git-access.yaml` mirror the demo source config and access manifest for this org only.
- The suite ingests through `ingest_git_repository`, `ingest_jira_issues`, `ingest_confluence_pages`, `correlate_jira`, and `record_dependency_inconsistencies`, then runs Change Radar for the 30 days ending 2026-12-01.
- Milestone 1 must-find items pass. Re-ingest does not add events, evidence, or findings. A second radar adds `finding_observations` and the duplicate-finding rate is 0.
- The canary is absent from database text, the `embeddings` table, redacted diffs, reports, and the audit log. Restricted SEC-7 / ENG-7777 / PAGE-2 content is hidden from `qa-dev`, including graph edges and the cached security report, and visible to `qa-security`. The injection string is not echoed.
- Later-milestone rows are `xfail(strict=True)` with reason `Delivery/Knowledge module not built yet`.
- Security-review gaps are `xfail(strict=True)` with reason `security fix pending (Sentinel item N)`: Compose ports are not bound to loopback (item 1), the API trusts `X-Pulse-Principal` with no session token (item 3), and narratives keep restricted keys while citations use `ILIKE` (item 8). Item 9 is the embeddings scan inside the canary tests and passes while that table is empty.

Run it with `make up && make test`, or `python -m pytest tests/integration/test_answer_key.py`. How the items map onto tests is in `tests/TEST_PLAN.md`.

## Milestone 2 — Architecture Intelligence

Add one analyzer, `analyzers/architecture/`, on the same events, evidence, findings, and graph.

- Discover services from repositories and from `application.yml` keys that name URLs, datasources, and messaging destinations. Store the relationship as `observed`.
- Read Confluence pages and ADR-style files already ingested and record `documented` edges when the page names a repository or service.
- Label anything the model suggests as `inferred`, and only after the citation check.
- Emit architecture-drift findings when a documented relationship has no observed edge, or an observed edge has no document. Do not treat a config reference as proof of a live integration.
- Reuse Change Radar's access filter, redaction, and report scope. Add `report_type=architecture` beside `change_radar`.
- Extend the skill and the dashboard with one Architecture page. Do not add Neo4j.

After that, milestone 3 is Dependency Intelligence: Gradle as well as Maven, version skew across repositories, and policy metadata that is local and explicitly not assumed to be current.
