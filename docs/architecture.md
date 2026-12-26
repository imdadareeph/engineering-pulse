# Architecture

Engineering Pulse is a Python 3.12 modular monolith. One process serves the API. A second process runs APScheduler for sync and access-list resync. Both talk to PostgreSQL. Workers are modules, not services.

```
Git mirror ──┐
Jira API ────┼─► connectors ─► redact ─► evidence + events ─► Change Radar ─► API
Confluence ──┤                     │                              │
config files ┘                     ▼                              ├─ Agent skill
                              findings, graph edges               └─ Dashboard
                              access entries, audit
```

## Runtime

| Piece | Choice |
| --- | --- |
| API | FastAPI on `127.0.0.1:8080` |
| Database | PostgreSQL 16 with pgvector, started by Docker Compose |
| Graph | `graph_edges` plus recursive CTEs. Apache AGE is not used. The walks in this milestone are bounded neighbor walks, and a second query language is not worth the extension yet. |
| Vectors | `embeddings vector(384)` behind `PgVectorStore`. Nothing is embedded in the demo path. |
| Neo4j / Qdrant | `Neo4jGraphStore` and `QdrantVectorStore` raise `NotImplementedError`. |
| LLM | `PULSE_LLM_PROVIDER=stub` (default in Make and CI) or `ollama` (local default model `Qwen4-35B-A3B`). Cloud providers `anthropic`, `openai`, `gemini`, and `openai_compatible` stay off unless `PULSE_ALLOW_REMOTE_LLM=true`. `claude_cli` uses a logged-in local `claude` binary with tools disabled. Embeddings stay on Ollama (`PULSE_EMBED_PROVIDER` / `PULSE_EMBED_MODEL`). |
| Scheduler | APScheduler intervals from `PULSE_SYNC_INTERVAL_MINUTES` (60) and `PULSE_ACL_RESYNC_HOURS` (6). The API does not start the scheduler unless `PULSE_ENABLE_SCHEDULER=true`. |
| Agent | `skill/engineering-pulse/SKILL.md` calls the REST API. `python -m engineering_pulse.mcp_server` speaks MCP over stdio with list, read, and search tools only. |

## Pipeline

1. Read the sync cursor and fetch new revisions. Git fetch updates the mirror. Jira and Confluence clients page through read endpoints. Fixture mode replays recorded JSON through the same normalizers.
2. Redact secrets in memory. The only unredacted bytes outside the source system are the Git object store in the mirror.
3. Write immutable evidence, then an engineering event. Dedup uses a fingerprint so a NULL `source_revision` does not collapse unrelated events. Postgres also has `UNIQUE NULLS NOT DISTINCT` on the natural key including `content_hash`.
4. Extract configuration hashes and Maven version changes.
5. Record a secret-exposure finding when a scanner hit occurs. The finding stores a hash of the value, the rule id, and the location. It does not store the value.
6. Replace that source's access entries and group membership.
7. Link commits to Jira issues when the key is explicit and the issue was ingested.
8. Change Radar reads the window through the caller's access list, asks the model for a narrative, validates citations, and stores the report with the caller's access scope. Drift uses the same access check on dependency and configuration findings and links Jira, Confluence, and commits as evidence. It does not emit a doc-staleness finding.

Ingestion is idempotent. A second sync does not insert a second event or finding. Radar appends one `finding_observations` row per analysis run.

## Security boundaries

- Connectors are read-only. `ReadOnlyHttpClient` refuses PUT, PATCH, DELETE, and POST except Jira search.
- Tokens are read from the keychain (`keyring`, service `engineering-pulse`) at call time. Settings and YAML hold the item name only.
- `prepare_untrusted` redacts, strips instruction-shaped lines, then refuses to continue if a secret pattern remains. Log records pass through the same redactor.
- Git commands are built in `security/git_safe.py`: `core.hooksPath=/dev/null`, empty LFS filters, `core.symlinks=false`, `fetch.fsckObjects` and `transfer.fsckObjects`, no `git config`, no checkout. `GIT_CONFIG_NOSYSTEM=1`.
- Untrusted text is not copied into the model prompt. The prompt is counts, classifications, and ids that already exist.
- Evidence and the audit log have triggers that reject UPDATE and DELETE.
- Direct dependencies are pinned in `pyproject.toml`.

## Access control

`access_entries` is the visibility list synced from the source. `principal_groups` is membership. `roles` and `role_assignments` are capabilities and are not consulted when deciding whether a row is visible.

An edge query joins both endpoints and drops the edge unless both are visible, so a link cannot reveal a restricted page or issue. Report reads compare the stored `access_scope` to the caller's current grants. A narrower caller receives 404.

Git membership does not come from the GitHub or GitLab API, because history is mirrored with `git fetch`. The git connector reads `tests/fixtures/access/` (or the manifest path in `config/sources.yaml`). Jira project roles and Confluence page restrictions come from the API payload. Resync reloads those lists on the scheduler without re-copying content.

## Processes

- `make up` starts Postgres only.
- `make api` serves HTTP.
- `make worker` runs sync and access resync.
- `make mcp` is stdio, not a socket.

The dashboard container is a Compose profile (`dashboard`) and is optional. It calls the same API.
