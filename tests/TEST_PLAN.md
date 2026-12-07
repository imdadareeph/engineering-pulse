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

## When it runs
Every PR (CI), plus the full canary suite before every release tag.
