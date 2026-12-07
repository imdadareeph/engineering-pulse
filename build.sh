#!/usr/bin/env bash
# Idempotent local setup for macOS (Apple Silicon) and Linux.
# Wraps the Makefile. Does not install missing tools and does not build mirrored repos.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

missing=0

hint() {
  echo "missing: $1" >&2
  echo "  $2" >&2
  missing=1
}

if command -v python3.12 >/dev/null 2>&1; then
  export PYTHON=python3.12
elif command -v uv >/dev/null 2>&1; then
  if uv python find 3.12 >/dev/null 2>&1; then
    PYTHON="$(uv python find 3.12)"
    export PYTHON
  else
    hint "python3.12" "uv is installed but cannot find Python 3.12. Install Python 3.12 from your package manager. This script does not install it."
  fi
else
  hint "python3.12 or uv" "macOS: brew install python@3.12. Linux: install the python3.12 package. uv is also accepted when it can find Python 3.12."
fi

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  hint "node and npm" "macOS: brew install node. Linux: install nodejs and npm from your distribution."
fi

if ! command -v git >/dev/null 2>&1; then
  hint "git" "macOS: xcode-select --install or brew install git. Linux: install the git package."
fi

if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  hint "docker compose v2" "Install Docker with the compose v2 plugin (docker compose, not a separate compose binary). This script does not download an installer."
fi

if ! command -v ollama >/dev/null 2>&1; then
  echo "optional: ollama is not installed, so the model will not be pulled. The demo briefing can use the stub provider. macOS: brew install ollama. Linux: install ollama from your package manager." >&2
fi

if [[ "$missing" -ne 0 ]]; then
  echo "Install the missing tools, then run ./build.sh again. Nothing was installed automatically." >&2
  exit 1
fi

make install

(
  cd dashboard
  npm ci
  npm run build
)

# Compose interpolates PULSE_DB_PASSWORD even for pull. The placeholder is not a
# database password and is not printed or stored. The pinned image is the one
# named in docker-compose.yml.
if [[ -z "${PULSE_DB_PASSWORD:-}" ]]; then
  PULSE_DB_PASSWORD="unused-for-image-pull" docker compose pull postgres
else
  docker compose pull postgres
fi

if command -v ollama >/dev/null 2>&1; then
  model="${PULSE_LLM_MODEL:-Qwen4-35B-A3B}"
  ollama pull "$model"
fi

echo "Build finished. Start the stack with ./run.sh (add --demo and/or --dashboard)."
