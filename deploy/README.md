# Local deployment

Engineering Pulse runs on one machine, normally an Apple Mac (M3 Max, 36 GB). Nothing here exposes a service to the network. For the threat model see [SECURITY.md](../SECURITY.md).

| Piece | How it runs | Listens on |
| --- | --- | --- |
| Postgres + pgvector | Docker Compose (`make up`) | `127.0.0.1:5432` |
| Ollama (Qwen4-35B-A3B) | Native on the host, for the Metal GPU | `127.0.0.1:11434` |
| API (`make api`) | uvicorn on the host | `127.0.0.1:8080` |
| Worker (`make worker`) | Host process, no socket | none |
| MCP adapter (`make mcp`) | stdio, no socket | none |
| Dashboard (optional) | Compose profile `dashboard` | `127.0.0.1:3000` |

## 1. Host baseline

1. Turn on FileVault. It covers the Docker volume, Git mirrors, `data/` and backups on this disk.
2. Run as a normal user. Only that user needs the keychain items below.
3. Keep Docker Desktop's "expose daemon on tcp://localhost:2375" off.

## 2. Secrets: keychain only

Secrets live in the OS keychain under service `engineering-pulse` (Python `keyring`). `.env` and YAML hold item names, never values. `.env` and `.env.*` are git-ignored.

Store a source token. `keyring set` prompts on the terminal, so the value is not in shell history or the process list:

```bash
keyring set engineering-pulse jira-eng-token
keyring set engineering-pulse confluence-arch-token
```

Item names come from `config/sources.yaml`. Use read-only tokens scoped to the in-scope projects and spaces, one per source.

The database password is keychain item `db-password`:

- `make up` uses `PULSE_DB_PASSWORD` if it is set. Otherwise it runs `python -m engineering_pulse.cli print-db-password`, which reads the keychain item and creates a random one on first use. It passes the value to `docker compose` for that one command only.
- Compose has no default password. It refuses to start if `PULSE_DB_PASSWORD` is empty.
- The API and worker read the same item. Leave `PULSE_DATABASE_URL` unset so no URL with a password is written anywhere. Do not run `docker compose up` by hand with the password typed on the command line.

Rotation, at least every 90 days and at once after any suspected exposure:

1. Create a new read-only token at the source (Atlassian or the Git host).
2. Overwrite the item: `keyring set engineering-pulse jira-eng-token`.
3. Revoke the old token at the source.
4. For the database password, change it in Postgres (`ALTER ROLE pulse PASSWORD ...`) and then in the keychain item `db-password`. Recreating the volume (`docker compose down -v`) also works but deletes the index.

Never paste a live token into a document, chat, ticket or pull request. If one escapes, rotate it first.

On a host without a keychain, `PULSE_KEYRING=memory` keeps secrets in the process only. Use it for tests and CI, not for real data.

## 3. Loopback binds

The root `docker-compose.yml` publishes `127.0.0.1:5432` and `127.0.0.1:3000` only. Do not change those to `5432:5432`, `0.0.0.0` or a LAN address, including in an override file. Check after any change or Docker upgrade:

```bash
lsof -nP -iTCP:5432 -sTCP:LISTEN
lsof -nP -iTCP:8080 -sTCP:LISTEN
lsof -nP -iTCP:11434 -sTCP:LISTEN
```

Every listen address must be `127.0.0.1` (or `localhost`). The API defaults to `PULSE_API_HOST=127.0.0.1`.

## 4. Native Ollama

Install Ollama for macOS from the official distribution, not a container. Bind it to loopback and leave RAM for Postgres:

```bash
export OLLAMA_HOST=127.0.0.1:11434
ollama serve
```

If you use the Ollama app or a Launch Agent, set `OLLAMA_HOST` in that service's environment so it cannot listen on `0.0.0.0`. Hosted model APIs stay off unless you set `PULSE_ALLOW_REMOTE_LLM=true` and name the provider.

## 5. API session tokens

The API, the MCP adapter and the dashboard need a local session token. `make radar` (or `issue_session_token`) creates one per principal. The token is stored in the keychain as `session-token:<principal>` and in `data/session-tokens.json` with mode `0600`. That file is git-ignored; keep it out of backups that leave the machine, and out of any synced folder.

```bash
export PULSE_SESSION_TOKEN="$(keyring get engineering-pulse session-token:demo-user)"
curl -H "Authorization: Bearer $PULSE_SESSION_TOKEN" http://127.0.0.1:8080/...
```

A request without a valid bearer token gets 401. `X-Pulse-Principal` is not a credential. To revoke a token, delete its entry from the keychain and the file and issue a new one.

The dashboard needs `PULSE_SESSION_TOKEN` in its environment. Start it only on a single-user machine: `docker inspect` shows container environment variables.

## 6. What never leaves the machine

With the `stub` or `ollama` provider:

- Source content (code, diffs, tickets, pages), the index, embeddings, reports, prompts and logs.
- Tokens, the database password, session tokens, and model API keys.
- Model inference stays on this machine. Ollama is local. The engine does not call a hosted model.

The only intended outbound connections in that mode are HTTPS to the configured Git, Jira and Confluence hosts. Connectors are read-only. The engine refuses PUT, PATCH, DELETE and any POST except Jira's search endpoint.

### When a cloud provider is enabled

Set `PULSE_LLM_PROVIDER` to `anthropic`, `openai`, `gemini`, `openai_compatible`, or `claude_cli`, and set `PULSE_ALLOW_REMOTE_LLM=true`. Until both are set, those providers do not run. `claude_cli` is one of those switches: the local `claude` binary sends the prompt to Anthropic. Each HTTP provider uses its own https host, not the Ollama address.

What can leave, and only to that provider's allowlisted host:

- The redacted briefing prompt: counts, classifications, and ids the caller is allowed to see. Secrets are replaced. `svc-vault`, `SEC-7`, `ENG-7777`, and `EPCANARY-` markers are removed before the request is built.
- The provider name and model name are recorded locally. The audit log stores a SHA-256 of the exact payload, the requester, and the timestamp. It does not store the payload or the API key.

What still does not leave:

- Raw source, diffs, config values, the database password, session tokens, and API keys (the key is a request header on this machine, not a field in the stored payload).
- Embeddings. `PULSE_EMBED_PROVIDER` stays `ollama`. The vector row stores the embedding model name and dimension and refuses a mix, so a cloud chat model does not re-embed the index.

`claude_cli` runs the local `claude` binary with tools disabled (`--disallowedTools "*"`, `--permission-mode dontAsk`), `--strict-mcp-config`, an empty MCP config, and either `--safe-mode` or `--setting-sources` with no user, project, or local settings. It does not use `--bare`. The prompt is on stdin and the working directory is an empty temp directory. It does not read `PULSE_ANTHROPIC_API_KEY`. Restricted scopes are sent as counts and severities unless named in `PULSE_REMOTE_RESTRICTED_DETAIL_SCOPES`.

## 7. Egress allowlist (host configuration)

This is operator policy, not enforced by the repo. The macOS application firewall mainly filters inbound traffic, so use one or both of:

- **pf**: an anchor that denies egress by default and allows TCP 443 to the named source API hosts, plus DNS. Load it with `pfctl`. Keep a template in your own notes rather than committing real internal hostnames.
- **LuLu** (Objective-See): a per-application allowlist for the engine, connectors and `git`. Deny unexpected clients such as a browser or package manager started by the engine.

A denied connection is a signal. Investigate it; do not bypass it.

## 8. Data layout and Git mirrors

By default `PULSE_DATA_DIR` is `data/` in the checkout, which holds mirrors (`data/mirrors/`), reports and `session-tokens.json`. `data/`, `mirrors/`, `index/`, `logs/`, `*.db`, `.env*` and `.fixture-org/` are git-ignored so none of it can be committed by accident. To keep it outside the working tree, set `PULSE_DATA_DIR` to a path such as `~/Library/Application Support/engineering-pulse`.

The engine reads mirrors with `security/git_safe.py`, which disables hooks, filters and symlinks, turns on `fetch.fsckObjects` and `transfer.fsckObjects`, and refuses `git config` and `git checkout`. If you inspect a mirror by hand, use the same flags:

```bash
git -C "$mirror" \
  -c core.hooksPath=/dev/null -c core.symlinks=false -c core.fsmonitor= \
  -c fetch.fsckObjects=true -c transfer.fsckObjects=true \
  log --oneline
```

## 9. Backups

- Dump with `pg_dump` and encrypt the file (for example with `age`) before it leaves the host.
- Tokens are not in the database, so they are not in the dump. Do not add keychain exports or `session-tokens.json` to a backup.
- Mirrors are proprietary source. Encrypt them the same way, or re-fetch instead of keeping a second copy.
- Keep retention in line with the policy table in [SECURITY.md](../SECURITY.md#4-retention-policy-defaults).
- Test a restore on a schedule.

## 10. Pre-commit hook for contributors

The repo pins a gitleaks hook (v8.30.1) in `.pre-commit-config.yaml`:

```bash
python3 -m pip install pre-commit
pre-commit install
```

It scans staged changes with `.gitleaks.toml`. CI scans the full history regardless.

## 11. Quick checks

- [ ] FileVault on
- [ ] `lsof` shows 5432, 8080 and 11434 on loopback only
- [ ] `docker-compose.yml` still binds `127.0.0.1:`
- [ ] `db-password` and source tokens are in the keychain, not in `.env` or the repo
- [ ] `PULSE_SESSION_TOKEN` is not in shell history or committed files
- [ ] Egress allowlist in place
- [ ] Source tokens rotated within 90 days
- [ ] Canary tests pass on this release
