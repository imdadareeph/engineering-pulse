# Engineering Pulse — product requirements

Version 0.1.0, milestone 1. This is the baseline spec condensed with the decisions that override it.

## Problem

Engineering knowledge is split across Git, Jira, Confluence, and application configuration. Dashboards count activity. Engineering Pulse has to explain what changed, which records support that explanation, and who is allowed to see it.

## Milestone 1 outcome

An operator on a single machine can mirror a Git repository, ingest Jira and Confluence (Cloud or Data Center), extract application configuration changes, and produce a Change Radar briefing for a time window. The briefing cites evidence, hides records the caller cannot see, and does not contain secret values.

The other nine modules (architecture, dependencies, delivery, configuration intelligence, knowledge, incidents, release, ownership, decision archaeology) are not in this milestone. They will be analyzers on the same event model.

## Users and access

Roles say what a person can do: administer sources, run a sync, generate a report, read data, read the audit log. Roles do not reveal data.

Each record carries the source access list: repository membership, Jira project role or issue security group, Confluence page restriction. Queries filter on that list. Graph edges are returned only when both ends are visible. A stored report is visible only to someone whose current grants cover the requester's access scope at generation time.

## Change Radar

For 24 hours, 7, 15, 30, 90 days, or a custom range, the briefing includes:

- repository activity and a comparison with the previous window of the same length
- commits classified as feature, bugfix, refactoring, infrastructure, configuration, or other
- file additions, modifications, and deletions
- explicit Jira keys found in commit messages and branch names, plus `PR-n` trailers
- direct Maven version changes in `pom.xml`
- configuration key additions, removals, and value changes for `application.yml`, `application.yaml`, and `*.properties`
- secret-exposure findings, including secrets that appear anywhere in Git history, with a recommendation to rotate the credential

A completed Jira ticket is not treated as proof of deployment. A missing Jira key is an observation about the commit text, not proof that no ticket exists.

## Intelligence rules

Deterministic parsers extract facts. The language model only writes a narrative from those facts. It has no tools and no write access. The default provider is a deterministic stub. Ollama is optional, on the host, model `Qwen4-35B-A3B` unless `PULSE_LLM_MODEL` is set.

Every model citation must already exist in the evidence table. Unknown citations are dropped and flagged. If the narrative contains a secret, an instruction marker, or claims that nothing changed while commits exist, the service discards it and keeps the deterministic summary.

Findings are `verified` or `inference`. Milestone 1 findings are verified observations. A secret in Git history forces severity to critical even when the numeric risk is lower. The rationale is stored with the finding.

## Impact

```
Impact = 0.30*B + 0.25*D + 0.20*S + 0.15*R + 0.10*O
Risk   = Impact * (Confidence / 100)
```

B is blast radius, D dependency criticality, S service criticality, R operational relevance, O organizational reach. Each input is 0–100. Severity bands are 80 critical, 60 high, 35 medium, otherwise low, unless a secret policy overrides them. The weights and input scales are in `config/scoring.yaml` and `backend/engineering_pulse/scoring.py`.

## Sources

- Git: `git fetch` into a local mirror. No GitHub or GitLab history API. Hooks, smudge filters, textconv, and checkout are disabled. Symlink targets are not opened.
- Jira and Confluence: one adapter with Cloud and Data Center URL shapes. The HTTP client allows GET and the documented Jira search POST. Every other write is refused.
- Configuration: parsed in memory. The stored change is the key and a salted hash of the value.

## Non-goals for this milestone

Neo4j, Qdrant, Temporal, Gradle resolution, architecture drift, and a full dashboard. pgvector and recursive SQL are the v1 graph and vector backends. Neo4j and Qdrant exist only as interfaces that refuse to construct.
