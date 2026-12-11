# Security

Engineering Pulse is a local-first engineering intelligence tool. It runs on one machine (an Apple Mac), reads proprietary Git, Jira, Confluence and configuration data, and must not leak, exfiltrate or over-share it. This document is the threat model, the controls that exist on `main` today, and the controls that are policy or still planned. Each section says which is which.

Release gate: **secret leakage must be zero.** Raw secrets are never indexed, embedded, logged, shown in a report or put in a model prompt.

## Reporting a vulnerability

Report vulnerabilities from the repository's **Security** tab, then **Report a vulnerability** (private vulnerability reporting). Do not open a public issue, and do not put exploit details, tokens or real secrets in a pull request, issue or chat.

1. Open the repository **Security** tab and choose **Report a vulnerability**.
2. If that option is unavailable, contact the maintainer, Imdad Areeph (`imdadareeph` on GitHub), directly and privately. Say what you found, the commit you tested, and how to reproduce it with synthetic data.
3. If you believe a real credential was exposed, treat it as compromised: revoke and rotate it first, then report.

Fixes ship as a normal pull request after review.

## 1. Assets

| Asset | Why it matters |
| --- | --- |
| Source API tokens (Git, Jira, Confluence) | Grant access to proprietary code, tickets and pages |
| Local Git mirrors | Full history of in-scope repositories |
| Postgres index (events, evidence, findings, graph, vectors) | Concentrated copy of engineering knowledge |
| Reports and findings | May quote diffs, tickets, pages and config changes |
| Prompts, logs and audit records | Retain sensitive content if redaction fails |
| Access lists and role policy | Decide who may see which record |
| Local session tokens | Authenticate callers of the local API |
| The host | Single trust root: disk, memory, keychain, network |

## 2. Trust boundaries

```
[Source systems: Git / Jira / Confluence]
        |  HTTPS, read-only project-scoped tokens, GET (and Jira search POST) only
        v
[Connectors]  ReadOnlyHttpClient refuses every other write method
        |  redacted, permission-tagged records
        v
[Postgres + pgvector in Docker Compose, bound to 127.0.0.1]
        |  query-time access filter
        v
[LLM: native Ollama on 127.0.0.1, no tools]  citations must resolve to visible evidence
        |  scoped reports
        v
[API on 127.0.0.1:8080, Bearer session token]  <-  skill, MCP over stdio, optional dashboard on 127.0.0.1:3000
```

Every ingested blob is untrusted data, not instructions. The engine reads sources and never writes back. Inference stays on the machine. The only intended outbound traffic is the configured source APIs.

## 3. Threats and controls

Legend: **Enforced** means code or CI on `main` does it. **Policy** means an operator practice or a documented target that code does not enforce yet.

### 3.1 Secrets and credentials

**Threat.** Tokens leak into the repo, `.env`, logs or chat; a stolen token is reused for months; a write-capable token changes production Jira or Git.

- **Enforced.** Source tokens and the database password are read from the OS keychain (Python `keyring`, service `engineering-pulse`) at call time. `config/sources.yaml` and `.env` hold only item names. `.env` and `.env.*` are git-ignored, except `.env.example`.
- **Enforced.** No default database password exists. Compose fails without `PULSE_DB_PASSWORD`; settings fail without `PULSE_DB_PASSWORD` or keychain item `db-password`.
- **Enforced.** The engine refuses non-read HTTP methods to sources (`security/readonly.py`).
- **Policy.** Source tokens are read-only, one per source, scoped to the in-scope projects, repositories or spaces. One token never spans Git, Jira and Confluence.
- **Policy.** Rotate every source token at least every **90 days**, and at once after any suspected exposure. Rotation: create the new token at the source, overwrite the keychain item, revoke the old token. See [deploy/README.md](deploy/README.md).
- **Enforced.** A secret found in Git history becomes a `SECRET_IN_HISTORY_ROTATE` finding that stores the rule id, location and a hash, not the value.
- **Policy.** Never paste a token, password or device code into chat, a ticket or a pull request. Do any sign-in in a private 1:1 session.

### 3.2 Local API authentication

**Threat.** Another local process or a spoofed header impersonates a user.

- **Enforced.** The API binds to `127.0.0.1` and requires `Authorization: Bearer <session token>`. The server maps the token to a principal. A missing or unknown token is 401. A caller-supplied `X-Pulse-Principal` that does not match the token's principal is 403. The header is never a credential.
- **Enforced.** Tokens come from `secrets.token_urlsafe(32)` (`security/session_token.py`), are stored in the OS keychain (`session-token:<principal>`) and in `data/session-tokens.json` with mode `0600`. The file is git-ignored.
- **Known limitation (planned for milestone 2).** `data/session-tokens.json` holds tokens in plain text and relies on file mode and FileVault. Plan: store hashes there and compare in constant time (`hmac.compare_digest`; today it is a dict lookup). Treat any local user with read access to that file as able to impersonate every principal.
- **Policy.** The MCP adapter and the optional dashboard take the token from `PULSE_SESSION_TOKEN`. Keep it out of shell history and committed files. Container environment variables are visible to anyone who can run `docker inspect`, so run the dashboard only on a single-user machine.

### 3.3 Encryption at rest and host compromise

**Threat.** Disk theft, an unencrypted backup, or another process reading the data directory exposes the index.

- **Policy.** FileVault is on. It covers the Docker volume, the Git mirrors, `data/` and backups on the disk. Optionally add an encrypted APFS volume or `pgcrypto` columns for residual sensitive fields.
- **Enforced.** Tokens are not stored in Postgres. Only the session-token file (3.2) is a plain-text store, mode `0600`.
- **Policy.** No source content is sent to a hosted LLM API unless `PULSE_ALLOW_REMOTE_LLM=true` and `PULSE_LLM_PROVIDER` names that provider. See [deploy/README.md](deploy/README.md) for what can leave the machine.

### 3.4 Prompt injection

**Threat.** A Jira comment, Confluence page or commit message tells the model to exfiltrate data, ignore redaction or call a tool.

- **Enforced.** The model has no tools. Untrusted text is not copied into the prompt: the prompt carries counts, classifications and ids that already exist. `prepare_untrusted` redacts and strips instruction-shaped lines.
- **Enforced.** Citations are matched by exact id against evidence the caller can see. An unknown or hidden id fails the narrative and is recorded as a flagged citation.
- **Enforced.** The canary tests (section 6) fail if the agent follows a planted injection.

### 3.5 Connector supply chain

- **Enforced.** Connectors are in-repo. The MCP server speaks stdio with list, read and search tools only. Direct Python dependencies are pinned in `pyproject.toml`. The Postgres image is pinned by digest.
- **Policy.** Do not install third-party Jira or Confluence MCP servers. Do not auto-update the connector.

### 3.6 Network exfiltration

- **Enforced.** Ollama's default base URL is `http://127.0.0.1:11434`. Postgres and the dashboard publish only on `127.0.0.1`. Cloud model hosts are an allowlist (`api.anthropic.com`, `api.openai.com`, `generativelanguage.googleapis.com`, `openrouter.ai`, `api.x.ai`, `api.groq.com`, and loopback for a local OpenAI-compatible server). Any other host is refused.
- **Enforced.** A cloud provider, including `claude_cli`, does nothing until it is selected and `PULSE_ALLOW_REMOTE_LLM=true`. Each HTTP provider uses its own https host and port. Loopback may use http. Redirects are not followed.
- **Enforced.** Restricted scopes (a reader set narrower than another scope) leave as counts and severities only: no page ids, config key paths, commit SHAs, or repository names, even for a caller who can see them. `PULSE_REMOTE_RESTRICTED_DETAIL_SCOPES` is a comma-separated opt-in, empty by default. A listed scope is sent in full only when the caller's ACL already allows it. The banner names those scopes.
- **Enforced.** The only built-in tripwire is `EPCANARY-`, matched case-insensitively in dict keys, values, and free text. A hit refuses the send. Tests may add markers with `PULSE_RESTRICTED_MARKERS`. The audit row is written after that check and before the send. It stores provider, model, requester, timestamp, payload SHA-256, and `scopes_sent_in_full`. It does not store the payload.
- **Policy.** Egress allowlist (pf and/or LuLu) limited to the configured source API hosts, with outbound calls logged. See [deploy/README.md](deploy/README.md). This is host configuration, not code.

### 3.7 Hostile Git content

**Threat.** A hook, filter or symlink in a mirrored repository runs code or reads files outside the mirror.

- **Enforced.** All Git calls go through `security/git_safe.py`: `core.hooksPath=/dev/null`, empty LFS filters, `core.symlinks=false`, no `core.fsmonitor`, no credential helper or askpass, `fetch.fsckObjects` and `transfer.fsckObjects` on, external diff and textconv off, `GIT_CONFIG_NOSYSTEM`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_TERMINAL_PROMPT=0`. `git config` and `git checkout` are refused. Blobs are read with `git show` and `git diff-tree`, never checked out. The `file` protocol is allowed only for explicit local fetches; remote URLs and submodules are denied.

### 3.8 Secret leakage through the index

- **Enforced.** Secrets are redacted in memory at ingestion, before any write outside the Git mirror, and log records pass through the same redactor. The Git object store in the mirror is the only place unredacted bytes live.
- **Enforced.** Config values are stored as salted hashes (salt in the keychain).

### 3.9 Authorization bypass

- **Enforced.** Every record carries an access list synced from its source. Reads, graph edges and reports are filtered by that list at query time. A report is stored with the requester's access scope and a narrower caller gets 404. Roles are capabilities; they do not decide row visibility.
- **Enforced.** Evidence and the audit log have triggers that reject UPDATE and DELETE.

### 3.10 Repository and CI secrets

**Threat.** A credential is committed, or a CI step leaks the workflow token or runs a tampered tool.

- **Enforced.** CI runs gitleaks v8.30.1 on the full history (`fetch-depth: 0`) with this repo's [`.gitleaks.toml`](.gitleaks.toml). The download is verified against a pinned SHA-256 taken from the official release `checksums.txt`. The checkout does not persist credentials. Workflows have `permissions: contents: read`. Actions are pinned by commit SHA.
- **Enforced.** `scripts/check_gitleaks_scope.py` proves the canary exemptions stay narrow (see 6).
- **Policy.** A pre-commit hook is pinned in [`.pre-commit-config.yaml`](.pre-commit-config.yaml) (`pre-commit install` once per clone).
- **Policy.** The free GitHub plan has no branch protection on this private repo. The team rule is: merge to `main` only through a pull request with green CI. No direct pushes, no force-pushes to `main`. Security-touching pull requests need a security review before merge. Collaborator `fib1618agent` has **Write**, not Admin, and is used for test fixtures.

## 4. Retention (policy defaults)

These are targets. They are configurable by policy and are not all enforced by code yet.

| Data | Retention |
| --- | --- |
| Normalized events and source revision references | 12 months |
| Analysis reports, findings and feedback | 24 months |
| Raw diffs and extracted content | Configurable |
| Connector execution logs | 90 days |

Do not keep whole repositories beyond the local mirror. Prefer references, hashes and redacted excerpts.

## 5. Access control summary

1. Sync the source access list onto every ingested record.
2. Filter by project, source and permission before retrieval and before graph expansion.
3. Bind each report to the requester's scope.
4. Re-sync access lists on a schedule (`PULSE_ACL_RESYNC_HOURS`).

## 6. Canary policy

The canary is a unique fake secret of the form `EPCANARY-<random>`, deliberately not a real provider key format (a fake AWS or GitHub key can trip push protection or outside scanners). QA plants it, together with a prompt-injection payload, in fixture Jira, Confluence and Git data under `tests/fixtures/`.

The release **fails** if the canary appears in the index, a vector, a prompt, a log or a report, or if the agent follows the planted injection. Rerun on every release.

Repository scanning treats the canary like this:

- The `engineering-pulse-canary` rule reports `EPCANARY-` tokens anywhere in the repo, **except** under `tests/fixtures/`.
- The default `generic-api-key` rule also matches an assignment such as `api_key = "EPCANARY-..."`. That overlap is exempted only when the file is under `tests/fixtures/` **and** the matched text is an `EPCANARY-` token (a gitleaks `[[allowlists]]` entry with `targetRules` and `condition = "AND"`).
- There is **no** global path allowlist. Any other secret under `tests/fixtures/` is still reported, and so is a canary anywhere else. CI proves this on every run.
- One history-only exemption remains on `generic-api-key`: a removed high-entropy unit-test sample in the first milestone commit, limited to that commit and `tests/unit/test_redactor.py`.
- The gitleaks exemption does not weaken the product canary test above: a fixture canary must still never reach the index, a vector or a report.

If gitleaks flags something, rotate it if it is real. Do not add a path allowlist to silence it. A fingerprint in `.gitleaksignore` needs a written justification in the pull request.
