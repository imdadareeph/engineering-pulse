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

Security-review regressions are `xfail(strict=True)` with reason `security fix pending (Sentinel item N)`. They fail until the engine matches the assertion, and a pass fails CI until the marker is removed.

| Sentinel | Test | Expected behavior |
| --- | --- | --- |
| 1 | `test_compose_binds_postgres_and_dashboard_to_loopback` | `docker-compose.yml` publishes Postgres and the dashboard on `127.0.0.1` only |
| 3 | `test_api_rejects_principal_header_without_session_token` | `X-Pulse-Principal` without a valid local session token is 401, so a client cannot read SEC-7 or ENG-7777 by setting the header |
| 8 | `test_narrative_hides_restricted_keys_and_citations_are_exact` | A report narrative for `qa-dev` does not contain ENG-7777 or SEC-7. Citations are exact ids from caller-visible evidence. Substring matches (`EC-7`, `NG-7777`) are dropped |
| 9 | embeddings query inside the canary tests | The canary scan includes `embeddings`. The table is empty on this path, so the assertion passes |

## When it runs
Every PR (CI), plus the full canary suite before every release tag.
