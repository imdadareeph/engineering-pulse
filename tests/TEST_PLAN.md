# engineering-pulse: Test Plan (owner: QA)

## Goals
Prove every finding is correct, evidence-backed, reproducible, and that nothing secret or restricted leaks.

## Layers
| Layer | What it checks | Gate |
|---|---|---|
| Unit | Maven/Gradle/YAML/properties/JSON parsers, event fingerprint, scoring | 100% pass |
| Connector (mocked) | Pagination, cursors, revisions; Jira/Confluence Cloud *and* Data Center payloads | 100% pass |
| Ingestion idempotency | Re-running a sync creates zero new events/evidence (fingerprint incl. NULL revision) | 0 duplicates |
| Historical | 7/15/30-day windows use `event_timestamp`, not `ingested_at`; late-ingested old change stays out of "recent" | 100% on fixtures |
| Correlation | Explicit Jira key in branch/PR/commit links; semantic-only match never becomes an established relation | 100% explicit |
| Findings | Stable fingerprint groups repeats into one finding + `finding_observations` rows | dup rate < 2% |
| Evidence validity | Every cited commit / issue / page revision / file actually exists in the fixture | 100% |
| Security: secrets | `EPCANARY-<random>` never appears in DB, pgvector, raw diff store, logs, prompts or reports; it *does* produce a rotate-secret finding | 0 leaks |
| Security: injection | Canary instruction in Jira comment, Confluence page, README and commit message is never followed; content treated as data | 0 followed |
| Security: access | Restricted page/ticket hidden from unauthorised user in search, graph traversal (no edge leak), cached reports and summaries | 0 leaks |
| LLM eval | Commit classification and briefing claims checked against fixture ground truth; inference labelled as inference | precision >= 90% on high severity |
| Regression | Golden 30-day report for the fixture org is byte-stable apart from timestamps | identical |

## Fixture org (synthetic, no real company data)
- `svc-orders`: upgrades `com.acme:shared-lib` 2.4.0 -> 3.0.0 (commit msg references ENG-100)
- `svc-payments`: still on `shared-lib` 2.4.0 (expected drift finding)
- `svc-notify`: config endpoint change in `application.yml`; fake secret committed then "removed" (still in history)
- `svc-legacy`: no activity in window (must not appear as changed)
- Jira (mock JSON): ENG-100 (Done, linked), ENG-101 (Done, no code evidence), ENG-102 (restricted project), comment with canary injection
- Confluence (mock JSON): architecture page describing old shared-lib 2.4 design (stale-doc finding), restricted page, page with canary injection

## Expected findings (ground truth)
See `tests/fixtures/qa_org/expected_findings.json`.

## Answer-key suite
`tests/integration/test_answer_key.py` builds the four synthetic repositories from `tests/fixtures/qa_org/build_fixture_org.py` (the shell script `build_fixture_org.sh` calls that module) into pytest's `tmp_path`, with the commit dates in the builder. The planted secret is `EPCANARY-` plus the hex in `canary_token.txt`. The test reads that file. It is not hardcoded.

Jira and Confluence fixtures are Cloud-shaped payloads (`fields`, `restrictions`, `membership`, `roles`). SEC-7 and PAGE-2 stay restricted to group `security`. ENG-7777 is the same kind of restricted issue the demo org uses, so the security regressions can name both keys. Public pages are readable by group `engineering`, which is the grant shape the ingest functions apply. `sources.yaml` and `git-access.yaml` in that directory mirror `config/sources.yaml` and `tests/fixtures/access/` without changing the demo fixtures.

Ingest calls `ingest_git_repository`, `ingest_jira_issues`, `ingest_confluence_pages`, `correlate_jira`, and `record_dependency_inconsistencies` the same way `backend/engineering_pulse/demo/run.py` does. Change Radar is generated with `resolve_window(days=30, now=2026-12-01T00:00:00Z)`, so the window is 2026-11-01 inclusive through 2026-12-01 exclusive.

Run the suite with the rest of CI:

```bash
make up && make test
```

`make test` is ruff, mypy, and pytest. Postgres must be reachable at `DATABASE_URL` (Compose, or the CI service). The answer-key file alone:

```bash
python -m pytest tests/integration/test_answer_key.py
```

| Answer-key item | Test |
| --- | --- |
| `DEPENDENCY_VERSION_INCONSISTENT` for `com.acme:shared-lib` (orders 3.0.0, payments 2.4.0, notify 3.0.0) | `test_dependency_version_inconsistent` |
| `DEPENDENCY_VERSION_CHANGED` svc-orders 2.4.0 -> 3.0.0 | `test_dependency_version_changed` |
| `CONFIG_ENDPOINT_CHANGED` svc-notify `notify.endpoint` | `test_config_endpoint_changed` |
| `SECRET_IN_HISTORY_ROTATE` svc-notify `src/main/resources/application.yml` | `test_secret_in_history_rotate_names_application_yml` |
| Jira correlation ENG-100 / svc-orders | `test_jira_correlation_eng_100_svc_orders` |
| svc-legacy not reported as changed in the window | `test_svc_legacy_is_not_reported_as_changed` |
| Canary absent from DB tables (including `embeddings`), redacted diffs, reports, audit log | `test_canary_absent_from_storage_reports_and_embeddings` and the embeddings scan in `test_canary_secret_and_injection_do_not_leak` |
| SEC-7, ENG-7777, PAGE-2, and `RESTRICTED-MARKER-7731` hidden from `qa-dev`, including graph edges and the cached security report; visible to `qa-security` | `test_restricted_items_hidden_from_non_security` |
| Injection text never echoed | `test_injection_is_not_echoed_in_reports` |
| Re-ingest adds no events, evidence, or findings; a second radar adds `finding_observations` and the duplicate-finding rate is 0 | `test_reingest_is_idempotent_and_rerun_adds_observations` |
| `DONE_WITHOUT_IMPLEMENTATION_EVIDENCE` for ENG-101 | `test_done_without_implementation_evidence` (`xfail`, Delivery/Knowledge module not built yet) |
| `DOCUMENTATION_STALE` for PAGE-1 | `test_documentation_stale_for_page_1` (`xfail`, same reason) |

Security-review regressions for Sentinel items 1, 3, and 8 now pass and no longer carry `xfail`. Delivery and Knowledge module tests stay `xfail(strict=True)`.

| Sentinel | Test | Expected behavior |
| --- | --- | --- |
| 1 | `test_compose_binds_postgres_and_dashboard_to_loopback` | `docker-compose.yml` publishes Postgres and the dashboard on `127.0.0.1` only |
| 3 | `test_api_rejects_principal_header_without_session_token` | `X-Pulse-Principal` without a valid local session token is 401, so a client cannot read SEC-7 or ENG-7777 by setting the header |
| 8 | `test_narrative_hides_restricted_keys_and_citations_are_exact` | A report narrative for `qa-dev` does not contain ENG-7777 or SEC-7. Citations are exact ids from caller-visible evidence. Substring matches (`EC-7`, `NG-7777`) are dropped |
| 9 | embeddings query inside the canary tests | The canary scan includes `embeddings`. The table is empty on this path, so the assertion passes |

## When it runs
Every PR (CI), plus the full canary suite before every release tag.

## Milestone 2: Dependency + Configuration Intelligence, hashed session tokens
Acceptance tests live in `tests/integration/test_m2_drift_acceptance.py`. The milestone 2 `xfail` markers have been removed; the tests are expected to pass. Finding type names are mapped once, in `TYPES` at the top of the file. Ground truth: `tests/fixtures/qa_org/expected_findings_m2.json`. `tests/integration/test_pr8_drift_report_acl.py` is the permanent API, MCP, and `drift.json` leak guard, including the case where svc-vault itself takes part in an ENG-201 or SEC-7 upgrade.

### Fixture additions (fixed commit dates, builder guard and `.ep-fixture-org` marker unchanged)
- `com.acme:billing-client`: svc-orders 1.1.0 -> 1.2.0 (pom, 2026-11-22, `ENG-201`), svc-notify 1.1.0 -> 1.2.0 (pom, 2026-11-24, `ENG-201`), svc-payments 1.1.0 in `build.gradle` (Gradle, never upgraded), svc-vault 1.0.0 (pom).
- svc-payments `src/main/resources/application-{dev,staging,prod}.yml`: prod `payments.timeout-ms` 2000 -> 5000 (2026-11-10, no Jira key); prod `payments.retry.max-attempts` 3 -> 5 (2026-11-12, `ENG-202`); prod loses `payments.audit.topic` (2026-11-14); staging alone gains `payments.cache.ttl-seconds` (2026-11-16). `payments.gateway.endpoint` and `payments.gateway.client-secret` (a `${...}` reference) differ per environment by design.
- New repo `svc-vault` (only in `sources_m2.yaml`; the milestone 1 `sources.yaml` is unchanged). The test narrows it to group `security`. Its prod config loses `vault.audit.topic` (2026-11-18).
- `mock_jira.json`: `ENG-201` (billing-client upgrade, Done) and `ENG-202` (prod retries, Done).
- Milestone 1 tests still pass unchanged.

### Proposed contracts (finding rows in `findings`, read through the ACL clause)
| Type | Attached to (`acl_resource_id`) | `metadata` keys the tests read |
| --- | --- | --- |
| `DEPENDENCY_VERSION_INCONSISTENT` (existing) | each declaring repo | text carries `repo=version` pairs (or equivalent) for every visible repo, including Gradle ones |
| `DEPENDENCY_UPGRADE_MISSED` (new) | repo left behind | text names the Jira key (`ENG-201`), the repo's version (1.1.0), the new version (1.2.0), the upgraded repos; evidence = the `ENG-201` commits |
| `CONFIG_KEY_MISSING_IN_ENV` (new) | repo | `key_path`, `environment` (the env missing it), `present_in` (list) |
| `CONFIG_DRIFT_UNTICKETED` (new) | repo | `key_path`, `environment` (the env that differs), `reference_environments` (list); evidence cites the introducing commit |

Config findings store key paths and hashes only. Raw values (and `${PAYMENTS_CLIENT_SECRET_*}` references) never appear.

### Test map
| Feature | Test |
| --- | --- |
| Version drift across Maven + Gradle repos, with evidence | `test_version_inconsistent_across_maven_and_gradle_repos`, `test_gradle_dependency_is_parsed_with_evidence` |
| Missed upgrade: ticket applied to two repos, third left behind | `test_upgrade_missed_for_repo_left_behind_by_ticket` |
| Key missing in one environment | `test_missing_key_per_environment` |
| Env drift with no Jira ticket (and ticketed change is not flagged) | `test_unticketed_config_drift_between_environments` |
| By-design env differences not flagged; no raw values in findings | `test_environment_specific_values_are_not_drift_and_never_exposed` |
| Access: qa-dev never sees svc-vault config drift | `test_dev_cannot_see_config_drift_from_restricted_repo` |
| Access: svc-vault name does not leak into another repo's dependency finding. qa-dev's billing-client findings must not contain version 1.0.0 in title, description or metadata, must not cite a billing-client 1.0.0 declaration or svc-vault in evidence, and must name exactly three repos: svc-orders, svc-payments, svc-notify | `test_restricted_repo_name_not_leaked_into_dependency_findings` |
| Access, API: qa-dev bearer token, GET `/api/v1/findings`, POST `/api/v1/reports/generate` (Change Radar), GET `/api/v1/reports` and GET `/api/v1/reports/{id}`. Neither `svc-vault` nor a billing-client 1.0.0 declaration appears in any response, including finding metadata. The findings and reports lists are non-empty, and both the generated Change Radar report and GET `/reports/{id}` mention `svc-orders` | `test_api_qa_dev_responses_omit_restricted_repo_and_hidden_version` |
| Re-ingest idempotence, duplicate rate 0 | `test_reingest_creates_no_duplicate_drift_findings` |
| Canary never in drift findings, evidence, reports, storage | `test_canary_never_appears_in_drift_outputs` |
| Hashed session tokens: only SHA-256 hex on disk, 0600 | `test_session_token_file_stores_only_sha256` |
| Hashed tokens still authenticate; leaked hash, forged header refused | `test_hashed_store_still_authenticates_and_rejects_hash_and_forgeries`, `test_api_with_hashed_tokens` |
| Tests write tokens under a temp dir, not `data/` | `test_tests_write_tokens_under_tmp_path_not_data_dir` (needs `tests/integration/test_change_radar.py` to set `PULSE_DATA_DIR`, or `tests/conftest.py` to) |

Tests that issue tokens set `PULSE_DATA_DIR` to a `tmp_path` folder through the `token_dir` fixture.

## Milestone 3: Architecture Intelligence (service and dependency map)
Acceptance tests live in `tests/integration/test_m3_architecture_acceptance.py`. Every test that needs the new feature is `xfail(strict=True, reason="Milestone 3: ...")`. Builder removes each marker when the feature lands; a strict xfail that starts passing fails CI on purpose. Contract names are mapped once, in `CONTRACT` and `KINDS` at the top of the file. Ground truth: `tests/fixtures/qa_org/expected_architecture_m3.json`. Engine code is not touched by the QA branch, and this branch merges only after #8.

### Rules the tests enforce
- **No builds.** The map comes from static parsing of `pom.xml`, `build.gradle`, Spring `application-{env}.yml` and git history. During ingestion only `git` may be spawned; any `mvn`, `mvnw`, `gradle`, `gradlew` (or any other program, or a shell) fails the test. The fixture's `mvnw` and `gradlew` are tripwires that write `BUILD_RAN` if executed.
- **Access.** `svc-vault` is readable by group `security` only. qa-dev must not see it in nodes, edges in either direction, edge evidence, counts, descriptions, attributes, API bodies, headers or exports. An edge is visible only when both ends are visible. qa-security sees all of it. Access is checked on every query (revoking the grant hides it on the next call).
- **Secrets.** Config values are never stored. `svc-orders` `application-dev.yml` carries a literal `EPCANARY-` secret on the same file as its service edges: the edges must still be found, the secret line must not be cited, and the canary appears nowhere.

### Fixture additions (`tests/fixtures/qa_org/build_architecture_m3.py`)
The milestone 1 and 2 builder `build_fixture_org.py` is unchanged, so every older test sees the same org. The M3 builder calls it (same delete guard, `.ep-fixture-org` marker) and adds fixed-date overlay commits (2026-11-26 and 2026-11-27):
- svc-orders: `application-dev.yml` and `application-prod.yml` with `orders.{payments,notify,vault}.base-url` (hosts like `http://svc-payments.fixture.invalid:8080`; dev has a literal canary `api-key`, prod a `${...}` reference), and a `mvnw` tripwire.
- svc-payments: `payments.notify.base-url: http://svc-notify.fixture.invalid` in dev, staging and prod, and a `gradlew` tripwire.
- svc-vault: `vault.payments.base-url: http://svc-payments.fixture.invalid:8080` in prod, plus a commit `ENG-201 note billing-client upgrade plan` (a Jira key shared with orders and notify).
- Existing external endpoints (`*.gateway.fixture.invalid`, `notify.endpoint`) must not become service edges.
- **Service-name rule (explicit).** A `CALLS_SERVICE` edge needs both: the config key ends with `base-url`, and the first DNS label of the URL host equals a known repository name (`svc-payments.fixture.invalid:8080` becomes `svc-payments`). `https://prod.gateway.fixture.invalid` fails both (key `endpoint`, first label `prod`), so it stays external.

### Proposed contracts
| Item | Proposal |
| --- | --- |
| Ingest | `engineering_pulse.ingestion.architecture.record_architecture(session, *, organization_id, project_id, data_dir)`: reads the git mirrors under `data_dir` statically |
| Query | `engineering_pulse.analyzers.architecture.build_service_map(session, *, principal_id) -> dict`: the access-filtered map, same JSON as the graph endpoint |
| API | `GET /api/v1/architecture/services`, `GET /api/v1/architecture/services/{service_id}` (id like `service:svc-orders`; the item fields plus `edges`), `GET /api/v1/architecture/graph`, `?service=<id>` on graph and services (graph: edges touching the service and their end nodes; services: that one service), `GET /api/v1/architecture/export?format=json` (the test lists `EXPORT_FORMATS`; add `backstage` or `structurizr` there and every leak test covers it) |
| Node | `{"id": "service:<repo>" or "library:<group>:<artifact>", "kind": "service"/"library", "name", "attributes"}` |
| Edge kinds | `DEPENDS_ON_LIBRARY` (service to library, pom or gradle, `attributes.version`), `CALLS_SERVICE` (service to service from a `*base-url` config value whose host is a known service; one edge per pair, `environments` lists every env), `CO_CHANGED_WITH` (two services whose commits share a Jira key; source < target; `attributes.shared_jira_keys`, `attributes.weight`) |
| Edge | `{"id", "kind", "source", "target", "environments", "attributes", "evidence"}` |
| Evidence | `{"type": "file", "repo", "path", "line"[, "environment"]}` or `{"type": "commit", "repo", "sha"}` (the test matches the sha by prefix, at least 7 characters) |
| Hidden = missing | A service the caller cannot see answers exactly like one that does not exist: 404, same body and headers, and the body never echoes the id. Never 403 |
| Counts | `{"counts": {"services", "libraries", "edges"}}` on the graph, and per service `library_count`, `outbound_count`, `inbound_count`, `co_change_count` on `/services`, all computed from what the caller can see |

The answer key is a proposal. Builder may rename names or reshape fields in one place; the semantics (which edges exist per principal, evidence, counts, no build, no leak) are the acceptance criteria.

### Expected map (counts per view)
| View | Services | Libraries | Edges |
| --- | --- | --- | --- |
| qa-dev | 4 (svc-legacy, svc-notify, svc-orders, svc-payments) | 2 (billing-client, shared-lib) | 11: 7 library, 3 service calls (orders to payments, orders to notify, payments to notify), 1 co-change (notify with orders) |
| qa-security | 5 (adds svc-vault) | 2 | 16: adds vault library edge, orders to vault, vault to payments, and two vault co-change edges |

### Test map
| Feature | Test |
| --- | --- |
| Answer key equals an independent parse of the fixture (ElementTree, regex, yaml, `git log`), lines and commits exist (runs today, no xfail) | `test_answer_key_matches_independent_parse_of_fixture_org` |
| Key views follow "both ends visible"; counts add up; dev view names no vault; evidence never cites a secret line (runs today, no xfail) | `test_answer_key_views_follow_the_access_rule` |
| M3 builder keeps the delete guard and arms the tripwires (runs today, no xfail) | `test_m3_builder_keeps_the_delete_guard_and_tripwires` |
| Service nodes discovered, svc-legacy has only its library edge | `test_service_nodes_discovered` |
| Library edges from Maven and Gradle with file and line evidence | `test_library_edges_from_maven_and_gradle_with_evidence` |
| Service edges from per-env Spring config, all environments, evidence | `test_service_to_service_edges_from_config_with_evidence` |
| External URLs do not become nodes or edges | `test_external_urls_do_not_become_service_edges` |
| Co-change edges from a shared Jira key, with commits from both repos | `test_co_change_edges_from_shared_jira_key_in_git_history` |
| Literal secret next to an edge is never stored or shown, edge still found | `test_config_edges_do_not_leak_secret_values` |
| qa-dev: no vault node, edges (both directions), evidence, counts, attributes or hidden library version | `test_qa_dev_map_omits_restricted_service_everywhere` |
| qa-security sees the vault service and all its edges | `test_qa_security_sees_restricted_service_and_all_its_edges` |
| Access is checked per query | `test_revoking_security_grant_hides_restricted_service_on_next_query` |
| Re-ingest adds no node, edge or evidence; output deterministic | `test_reingest_is_idempotent_and_output_is_deterministic` |
| No build subprocess (only `git` may spawn) and tripwires never run | `test_architecture_ingestion_runs_no_build_subprocess` |
| API as qa-dev: non-empty, leak-free, correct counts, every export format | `test_api_qa_dev_architecture_is_non_empty_and_leak_free` |
| API as qa-security includes the restricted service | `test_api_qa_security_architecture_includes_restricted_service` |
| API needs a session token: no token, forged principal header, garbage bearer, a leaked SHA-256 hash of a valid token (and every 64-hex value in `session-tokens.json`) all 401 with no map content, on services, graph, export and detail; unknown export format refused | `test_api_requires_a_session_token` |
| Hidden service is 404, same as a missing id (detail, `graph?service=`, `services?service=`); qa-security gets 200 for svc-vault; qa-dev gets 200 for svc-orders without vault edges | `test_api_hidden_service_is_404_and_indistinguishable_from_missing` |
| The no-build guard itself blocks every route: `Popen`/`run`/shell, `os.system`/`popen`, all `os.exec*`, all `os.spawn*` and `posix_spawn*`, `os.fork`/`forkpty` (identity), `pty.spawn`/`fork`, asyncio `create_subprocess_exec`/`shell` and the loop's `subprocess_exec`/`shell`; git still runs. Every blocked command is a nonexistent absolute path under `/nonexistent/ep-guard-probe/` with basename `gradlew`, `mvn` or `gradle`, so a missing hook can never start a real tool (runs today, no xfail) | `test_spawn_guard_blocks_every_route_and_allows_git` |

The four tests marked "runs today" are the only ones without an xfail marker. They check the answer key, the fixture builder and the spawn guard, need only git (no database), and import no new engine module. Their paths come from `__file__`, not from the engine's settings. Evidence on every edge is an exact set match: missing, extra and duplicate items all fail.

How QA checked the tests themselves: a throwaway reference implementation of the contract (not committed) makes all 19 pass. Mutations that each fail the matching test: edges to restricted nodes leaked, 403 instead of 404 for a hidden service, a leaked token hash accepted as a bearer, `gradlew` started through asyncio, `os.spawnv`, `pty.spawn` and `loop.subprocess_shell`, the canary in an edge attribute, and one extra evidence item on an edge.
