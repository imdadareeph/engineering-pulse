# Engineering Pulse

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

Local-first engineering intelligence. Milestone 1 is the platform foundation and Change Radar: what changed across a Git mirror, Jira, Confluence, and application configuration, with evidence and access control.

Ollama runs on the host so a Mac can use the Metal GPU. Docker Compose runs PostgreSQL with pgvector. The default model name is `Qwen4-35B-A3B` and is configurable. The demo briefing uses a deterministic stub so it runs without a model.

## Quick start

```bash
./build.sh
./run.sh --demo
./run.sh --demo --dashboard   # also starts the Compose dashboard on 127.0.0.1:3000
./run.sh stop                 # docker compose down
```

`./build.sh` checks for python3.12 (or uv), node/npm, git, Docker Compose v2, and ollama, then runs `make install`, the dashboard production build, and `docker compose pull` for the pinned Postgres image. It does not install missing tools and it does not build any mirrored repository. `./run.sh` is a wrapper around `make up`, `make migrate`, and `make api`. The database password comes from `PULSE_DB_PASSWORD` or the keychain item `db-password`. If neither is set, the script stops. It never prints the password or the session token.

`make radar` prints a Change Radar briefing for the last 30 days and writes `data/reports/latest.json`. `make drift` prints dependency and config drift for that window and writes `data/reports/drift.json`.

Source tokens are not configuration. Store each one in the OS keychain under the service name `engineering-pulse`:

```bash
keyring set engineering-pulse jira-eng-token
keyring set engineering-pulse confluence-arch-token
```

On a machine without a keyring daemon, `PULSE_KEYRING=memory` keeps secrets in the process only. Do not put tokens in `.env` or YAML.

`PULSE_LLM_PROVIDER` selects the briefing model. `stub` and `ollama` stay on this machine. `ollama` is the local model path (default model `Qwen4-35B-A3B`, base URL `http://127.0.0.1:11434`). A Claude Pro or Max subscription works through `claude_cli`: install the Claude Code CLI, log in, and set `PULSE_LLM_PROVIDER=claude_cli`. That adapter does not take an API key; it runs `claude` with every tool disabled. The `anthropic` adapter is separate and needs an API key in the keychain item `anthropic-api-key` or `PULSE_ANTHROPIC_API_KEY`. `openai`, `gemini`, and `openai_compatible` (OpenRouter, xAI, Groq, LM Studio, vLLM, llama.cpp server) are the same: keychain or `PULSE_*_API_KEY`, never a config file. Any of those cloud providers also requires `PULSE_ALLOW_REMOTE_LLM=true`. Embeddings stay on Ollama (`PULSE_EMBED_PROVIDER=ollama`, `PULSE_EMBED_MODEL`) and a change of model or dimension must re-embed; the store refuses to mix them.

The API listens on `127.0.0.1:8080` and requires `Authorization: Bearer` with a local session token. The raw token is stored in the OS keychain. The mode-0600 file stores only the SHA-256 of the token and the server looks the principal up by that hash. `X-Pulse-Principal` is not a credential. Postgres in Compose binds to `127.0.0.1` and refuses to start without `PULSE_DB_PASSWORD` (`make up` loads it from keychain item `db-password`). The stdio MCP adapter reads `PULSE_SESSION_TOKEN` and does not open a port.

```bash
make api
make worker   # scheduled sync and access-list resync
```

The optional dashboard is `dashboard/` (Next.js). It is not part of `make up`. It serves Overview, Change Radar, Drift, Chat, and Settings.

```bash
cd dashboard && npm install && npm run dev
```

## Dashboard Screenshots

Landing page hero and overview, with navbar, sidebar, and live demo metrics.

![Landing page hero and overview](docs/screenshots/01-landing-hero.png)

Module cards, recent highlights, connected sources, and footer links.

![Module cards and footer](docs/screenshots/02-landing-footer.png)

Change Radar briefing, filters, and findings from the local API.

![Change Radar](docs/screenshots/03-change-radar.png)

Drift findings for missing config keys and disagreeing dependency versions.

![Drift](docs/screenshots/04-drift.png)

Chat workspace with history, type chips, and a grounded conversation.

![Chat workspace with history, types, and grounded conversation](docs/screenshots/05-chat-workspace.png)

Chat search and the new-chat name and type flow.

![Chat search and new chat flow](docs/screenshots/06-chat-new-and-search.png)

## Layout

- `backend/engineering_pulse/` — FastAPI modular monolith, connectors, Change Radar, security controls
- `skill/engineering-pulse/SKILL.md` — `/engineering-pulse` agent skill
- `tests/fixtures/` — recorded payloads and the demo organization. Extend this tree for new fixtures.
- `deploy/` — local deployment guide (loopback binds, keychain secrets, egress, backups). Threat model and reporting: `SECURITY.md`
- `docs/` — architecture, data model, security notes in `docs/architecture.md`, and dashboard screenshots in `docs/screenshots/`

## Tests

```bash
make test
```

GitHub Actions runs Ruff, mypy, pytest against Postgres with pgvector, and gitleaks on the full history (installer pinned by SHA-256). Fixture canaries are allowlisted in `.gitleaks.toml` only under `tests/fixtures/` because they exist only to prove redaction. Contributors can enable the pinned pre-commit hook with `pre-commit install`.
