# Data model

PostgreSQL 15+ is required for `UNIQUE NULLS NOT DISTINCT`. The migration is `backend/alembic/versions/0001_initial.py`. pgvector is enabled and unused by the demo path.

## Identity and access

| Table | Role |
| --- | --- |
| `organizations`, `projects` | Tenant and project. |
| `principals` | A person, keyed by `external_id`. |
| `roles`, `role_assignments` | Capabilities. A role does not grant visibility. `UNIQUE NULLS NOT DISTINCT` allows one org-wide assignment (`project_id` NULL) and one per project. |
| `principal_groups` | Membership synced from a source. Group names are source-qualified (`git:payments-service:engineering`, `jira:ENG:Developers`, `confluence:ARCH:engineering`) so the same label in two systems does not leak across them. |
| `access_entries` | Visibility grants. A row is either a principal or a group, permission `read`, plus `source_type` and `synced_at`. |
| `audit_log` | Append-only. Queries and report generation. Detail is redacted and does not store excerpts. |

A row is visible when an access entry matches its `acl_resource_type` and `acl_resource_id` for the principal or one of their groups. Findings are hidden when any linked evidence row fails that test, so a finding cannot describe a restricted record.

## Evidence and events

`evidence` is immutable (`BEFORE UPDATE OR DELETE` trigger). Columns: `source_type`, `uri`, `revision`, `content_hash`, `captured_at`, `resource_type`, `resource_id`, ACL columns, redacted title and excerpt, metadata. Uniqueness is `UNIQUE NULLS NOT DISTINCT (source_type, uri, revision, content_hash)`.

`engineering_events` keeps `event_timestamp` (when it happened at the source) and `ingested_at` (when Pulse saw it). The natural key is `UNIQUE NULLS NOT DISTINCT (source_type, resource_id, source_revision, event_type, content_hash)`.

`fingerprint` is an additional unique column:

```
revision_part = source_revision if present else "\0null:" + content_hash
fingerprint   = sha256(source_type, resource_id, event_type, revision_part, content_hash)
```

Two events with a NULL revision and different content hashes are different rows. Re-ingesting the same fact is the same row.

Event types used in milestone 1: `COMMIT`, `FILE_ADDED`, `FILE_MODIFIED`, `FILE_DELETED`, `CONFIG_KEY_ADDED`, `CONFIG_KEY_REMOVED`, `CONFIG_VALUE_CHANGED`, `DEPENDENCY_CHANGED`, `JIRA_ISSUE_UPDATED`, `JIRA_TRANSITION`, `CONFLUENCE_PAGE_REVISED`.

## Findings

Finding types are the `FindingType` enum in `backend/engineering_pulse/finding_types.py`. The stored value is the member name. These are the names an answer key should use:

| Finding type | When it is emitted |
| --- | --- |
| `SECRET_IN_HISTORY_ROTATE` | A secret pattern was found in Git history. Rotate the credential. The value is not stored. |
| `SECRET_IN_SOURCE_ROTATE` | The same kind of secret was found in Jira or Confluence. |
| `CONFIG_ENDPOINT_CHANGED` | An application config key whose path contains `endpoint` was added, removed, or changed. The value is only a salted hash. |
| `CONFIG_KEY_ADDED` | Any other configuration key was added. |
| `CONFIG_KEY_REMOVED` | Any other configuration key was removed. |
| `CONFIG_VALUE_CHANGED` | Any other configuration key changed value. |
| `DEPENDENCY_VERSION_CHANGED` | A direct Maven, Gradle, or npm declaration in one repository changed version. |
| `DEPENDENCY_VERSION_INCONSISTENT` | The latest declarations of one coordinate disagree across the repositories this finding's readers can all see. A restricted repository and its version are omitted. If the only disagreement is restricted, the caller does not receive the finding. |
| `DEPENDENCY_UPGRADE_MISSED` | A repository still declares an older version after another repository's commit moved that coordinate from an older version to a newer one. |
| `CONFIG_KEY_MISSING_IN_ENV` | A config key is present in one profile, or in another repository that shares the `service.id` hash, and absent in the named profile. |
| `CONFIG_DRIFT_UNTICKETED` | The same key's salted hashes differ and the newer commit has no Jira key. Endpoint, host, and url keys use this rule when the other copy was not updated. |
| `COMMIT_WITHOUT_JIRA` | A commit subject, body, and branch names contain no configured Jira key. |

### Dependency findings

`DEPENDENCY_VERSION_INCONSISTENT` compares the latest parsed version of one coordinate in every repository that declares it. Two repositories that were created on different versions, and never changed, still produce this finding. It does not require an upgrade commit.

`DEPENDENCY_UPGRADE_MISSED` requires at least one commit that changed the coordinate from an older version to a newer one. Each repository whose latest version is still older than that upgraded version gets its own finding. A repository that never declared the library is not included. A repository already on the upgraded version is not included. The finding names the lagging repository and links the upgrade commits, their Jira keys, pull request ids, and Confluence pages whose text mentions the artifact. The fingerprint is `sha256(DEPENDENCY_UPGRADE_MISSED + coordinate + "|" + repository)` and does not include the version, so a later run updates the same row.

### Config drift

Profiles come from `application.yml` / `application.properties` (`default`) and `application-<profile>.yml`. Repositories share a service when the salted hash of `service.id` in the default profile is the same. Raw values are never stored or written into finding text.

`CONFIG_KEY_MISSING_IN_ENV` fingerprint: `repository|profile|key_path`.

`CONFIG_DRIFT_UNTICKETED` fingerprint: `repository|profile|key_path`. A newer commit that already contains a Jira key does not emit this type. The description says when the key is an endpoint, host, or url and the other profile or repository still has a different hash.

Drift does not emit doc-staleness findings. Pages and issues are evidence links only. `DOCUMENTATION_STALE` remains a Knowledge-milestone type and is not in `FindingType`.

### Drift report

`report_type` is `drift`. Each finding object has `finding_type`, `title`, `description`, `repository`, `metadata`, `evidence` (`uri`, `source_type`, `resource_id`, `revision`), and `correlation` (`jira_keys`, `confluence_pages`, `commits`, `pull_requests`). Titles:

- `{coordinate} upgrade to {version} missed by {repository}`
- `{key_path} missing in {repository} {profile}`
- `{key_path} drifted in {repository} {profile} without a ticket`

A finding is omitted when the caller cannot see the finding's repository or any linked evidence row. Every read path (findings, Change Radar, drift, MCP, cached report reads, the report list, and `drift.json`) projects metadata and rebuilds descriptions from what remains: repositories, declarations, upgrade repos, commits, Jira keys, and evidence. The window keeps a finding when at least one linked evidence `captured_at` falls inside it. Optional filters are `repository` and `finding_type`.

`findings.fingerprint` is stable across runs (`sha256(finding_type + natural key)`). The row is updated in place for severity and last-seen time. It is not duplicated.

`finding_observations` has one row per `(finding_id, analysis_run_id)`.

`finding_evidence` links a finding to evidence. `citation_status` is `verified` for parser-built links. Model citations that do not resolve are omitted from the report and listed in `flagged_citations`.

`evidence_class` is `verified` or `inference`.

Secret findings use policy `secret_in_history_requires_rotation` or `secret_in_source_requires_rotation`. Metadata holds `rule_id`, `value_fingerprint` (SHA-256 of the matched secret), location, and revision. The secret string is not a column.

## Configuration

`configurations` stores `key_path`, `change_type` (`added`, `removed`, `value_changed`), `sensitive`, `value_hash`, and `previous_value_hash`. Hashes are HMAC-SHA256 with the salt in the keychain item `config-value-salt`. There is no value column.

## Graph and vectors

`graph_nodes` and `graph_edges`. Edges have `provenance` of `observed`, `documented`, or `inferred`, a confidence, `valid_from`, and nullable `valid_to`. A partial unique index keeps one current edge per `(src, dst, kind)`. A changed relationship closes the old edge and inserts a new one. Milestone 1 inserts once and does not rewrite history.

`embeddings` is `vector(384)` with the same ACL columns as evidence. `PgVectorStore.search` filters before distance ordering.

## Reports

`reports.access_scope` is the sorted list of `resource_type:resource_id` keys visible to the requester when the report was built. A later reader sees the report only when their current visible set is a superset of that list. That is stricter than "anyone who can see some of the rows" and it still lets a broader principal open a report a narrower teammate produced. An exact-set match would hide the report from the person who can already see every included record plus others.

`report_findings` records which findings were included.

## Other tables

`connectors` stores the keychain item name, deployment (`cloud`, `datacenter`, `local`), and non-secret JSON config. `sync_runs` and `sync_cursors` record each attempt. `repositories` points at the mirror path. `jira_issues`, `confluence_pages`, and `document_revisions` are the source records those connectors normalize. `analysis_runs` records the module, provider, and model name.

## Impact formula

The spec's formula lost its variable names. They are restored as:

```
Impact = 0.30*B + 0.25*D + 0.20*S + 0.15*R + 0.10*O
```

| Input | Scale, all clamped to 0–100 |
| --- | --- |
| B blast radius | `10 * repositories + 15 * services` |
| D dependency criticality | patch 40, minor 70, major 100, removed 100, added 50, otherwise 0 |
| S service criticality | critical 90, standard 50, library 30 |
| R operational relevance | config/runtime 80, API or contract 60, code 40, docs 20, otherwise 30 |
| O organizational reach | `20 * teams` |

```
Risk = Impact * (Confidence / 100)
```

Severity: `>= 80` critical, `>= 60` high, `>= 35` medium, else low. Secret policies force critical and keep the numeric risk plus `policy_rationale`.

Confidence for a direct diff, an explicit Jira key, or a parsed dependency is 100. Those are the only confidence values milestone 1 writes. The spec's lower bands for semantic matches and LLM-only inference are reserved for later modules.
