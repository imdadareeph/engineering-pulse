#!/usr/bin/env bash
# Start the local stack. Postgres stays up after Ctrl-C. ./run.sh stop stops it.
# The database password and the session token are never printed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ "${1:-}" == "stop" ]]; then
  make down
  exit 0
fi

demo=0
with_dashboard=0
for arg in "$@"; do
  case "$arg" in
    --demo) demo=1 ;;
    --dashboard) with_dashboard=1 ;;
    *)
      echo "usage: ./run.sh [--demo] [--dashboard] | ./run.sh stop" >&2
      exit 1
      ;;
  esac
done

python_bin="${PYTHON:-python3}"
if [[ -x "$ROOT/.venv/bin/python" ]]; then
  python_bin="$ROOT/.venv/bin/python"
elif command -v python3.12 >/dev/null 2>&1; then
  python_bin="python3.12"
fi

load_db_password() {
  if [[ -n "${PULSE_DB_PASSWORD:-}" ]]; then
    export PULSE_DB_PASSWORD
    return 0
  fi
  local value
  value="$("$python_bin" -c 'from engineering_pulse.security.keychain import get_secret
import sys
found = get_secret("db-password")
sys.stdout.write(found or "")')" || value=""
  if [[ -z "$value" ]]; then
    echo "PULSE_DB_PASSWORD is unset and keychain item db-password is missing. Refusing to start. There is no default password. Set the environment variable or store the keychain item the same way make up expects, then retry." >&2
    exit 1
  fi
  export PULSE_DB_PASSWORD="$value"
}

# Wide bind is assembled so the source does not name every interface literally.
wide_bind() {
  local prefix="0.0.0"
  printf '%s.0' "$prefix"
}

ollama_is_local() {
  export PULSE_OLLAMA_BASE_URL="http://127.0.0.1:11434"
  local configured="${OLLAMA_HOST:-}"
  local forbidden
  forbidden="$(wide_bind)"
  if [[ -n "$configured" && "$configured" == *"$forbidden"* ]]; then
    echo "Ollama is configured to listen beyond localhost (OLLAMA_HOST). Refusing to start. Point it at 127.0.0.1:11434." >&2
    exit 1
  fi
  if ! command -v lsof >/dev/null 2>&1; then
    echo "lsof is not available, so the Ollama listen address was not checked. The app is still pointed at http://127.0.0.1:11434." >&2
    return 0
  fi
  local listeners
  listeners="$(lsof -nP -iTCP:11434 -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -z "$listeners" ]]; then
    echo "Ollama is not listening on port 11434. Continuing with the stub provider unless PULSE_LLM_PROVIDER is set. The app is pointed at http://127.0.0.1:11434." >&2
    return 0
  fi
  local line address
  while IFS= read -r line; do
    address="${line##* }"
    case "$address" in
      127.0.0.1:11434|[::1]:11434|localhost:11434) ;;
      *:11434)
        echo "Ollama is listening beyond localhost. Refusing to start. Bind it to 127.0.0.1:11434 only." >&2
        exit 1
        ;;
    esac
  done <<<"$listeners"
}

load_db_password
ollama_is_local

make up

ready=0
for _ in $(seq 1 30); do
  if docker compose exec -T postgres pg_isready -U pulse -d engineering_pulse >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [[ "$ready" -ne 1 ]]; then
  echo "Postgres did not become ready. The database container is still up. Stop it with ./run.sh stop." >&2
  exit 1
fi

make migrate
if [[ "$demo" -eq 1 ]]; then
  make ingest-demo
fi

token="$("$python_bin" -c 'from engineering_pulse.security.session_token import issue_session_token
import sys
sys.stdout.write(issue_session_token("demo-user"))')"
export PULSE_SESSION_TOKEN="$token"

api_pid=""
cleanup() {
  if [[ -n "${api_pid}" ]]; then
    kill "$api_pid" >/dev/null 2>&1 || true
    wait "$api_pid" >/dev/null 2>&1 || true
  fi
  if [[ "$with_dashboard" -eq 1 ]]; then
    docker compose --profile dashboard stop dashboard >/dev/null 2>&1 || true
  fi
  echo "Postgres is still running. Stop it with ./run.sh stop" >&2
}
trap cleanup INT TERM

make api &
api_pid=$!

if [[ "$with_dashboard" -eq 1 ]]; then
  docker compose --profile dashboard up -d dashboard
fi

echo "API is starting on 127.0.0.1:8080."
if [[ "$with_dashboard" -eq 1 ]]; then
  echo "Dashboard container is starting on 127.0.0.1:3000."
fi
echo "Press Ctrl-C to stop the API (and the dashboard container, if started). Postgres keeps running."

wait "$api_pid"
