# Progress

## Milestone 1 — done

The platform foundation and Change Radar run locally.

- Python 3.12 package, FastAPI, APScheduler worker, Alembic migration, Makefile, Docker Compose for Postgres with pgvector.
- Docs: `PRD.md`, `docs/architecture.md`, `docs/data-model.md`, this file.
- Schema: events with a NULL-safe fingerprint and `UNIQUE NULLS NOT DISTINCT`, immutable evidence, findings plus `finding_observations`, access entries separate from roles, append-only audit log, graph edges, pgvector table.
- Git mirror via `git fetch`, with hooks, filters, checkout, and symlink following disabled.
- Jira and Confluence adapters for Cloud and Data Center. Fixture mode replays recorded payloads. Live mode reads a per-source keychain token and refuses writes.
- Configuration extraction stores salted hashes, not values.
- Secret redaction before any write outside the mirror (diffs, excerpts, prompts, logs, indexed text). A secret in Git history becomes `SECRET_IN_HISTORY_ROTATE`. Finding type names are the `FindingType` enum in `backend/engineering_pulse/finding_types.py` and are listed in `docs/data-model.md`. The canary prefix is `EPCANARY-` (not a provider key). `.gitleaks.toml` matches that pattern. The `tests/fixtures/` exemption is a `[[rules.allowlists]]` on `engineering-pulse-canary` only, so other secrets in that folder are still reported. CI pins gitleaks v8.30.1 in a separate `gitleaks` job. The initial commit `69e7afb` assigned a high-entropy sample to a variable named `token` in `tests/unit/test_redactor.py`. That string is gone from the tree. `generic-api-key` ignores only that commit and path.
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
- Maven version diffs are part of Change Radar because the module requires "what dependencies changed". The dependency-intelligence module (convergence, transitive graphs, policy) is not started. Gradle is not parsed.
- Semantic embeddings are not computed. The pgvector table and store are in place for a local embedding model.
- The API process does not start the scheduler. `make worker` does.

## Where teammates add files

- `tests/fixtures/` — more recorded payloads, access manifests, and git fixtures. `tests/unit/` and `tests/integration/` are the current suites. `tests/evaluation/` is free for later ground-truth sets. Only the `engineering-pulse-canary` rule ignores `EPCANARY-` tokens under `tests/fixtures/`. A provider-shaped secret in that folder is still a gitleaks finding.
- `deploy/` — compose overrides, launchd or systemd units, and the gitleaks pre-commit hook. Root `SECURITY.md` is not in this milestone so that hook and policy doc can land together. Security behavior is described in `docs/architecture.md`.
- `.gitignore` and the gitleaks CI step are already here.

## Milestone 2 — Architecture Intelligence

Add one analyzer, `analyzers/architecture/`, on the same events, evidence, findings, and graph.

- Discover services from repositories and from `application.yml` keys that name URLs, datasources, and messaging destinations. Store the relationship as `observed`.
- Read Confluence pages and ADR-style files already ingested and record `documented` edges when the page names a repository or service.
- Label anything the model suggests as `inferred`, and only after the citation check.
- Emit architecture-drift findings when a documented relationship has no observed edge, or an observed edge has no document. Do not treat a config reference as proof of a live integration.
- Reuse Change Radar's access filter, redaction, and report scope. Add `report_type=architecture` beside `change_radar`.
- Extend the skill and the dashboard with one Architecture page. Do not add Neo4j.

After that, milestone 3 is Dependency Intelligence: Gradle as well as Maven, version skew across repositories, and policy metadata that is local and explicitly not assumed to be current.
