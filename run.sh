#!/usr/bin/env bash
# Start the local stack. Postgres stays up after Ctrl-C. ./run.sh stop stops it.
# The database password and the session token are never printed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

load_db_password() {
  local xtrace=0 value
  case $- in
    *x*) xtrace=1; set +x ;;
  esac
  if [[ -n "${PULSE_DB_PASSWORD:-}" ]]; then
    export PULSE_DB_PASSWORD
    if [[ "$xtrace" -eq 1 ]]; then set -x; fi
    return 0
  fi
  value="$("$python_bin" -c 'from engineering_pulse.security.keychain import get_secret
import sys
found = get_secret("db-password")
sys.stdout.write(found or "")')" || value=""
  if [[ -z "$value" ]]; then
    if [[ "$xtrace" -eq 1 ]]; then set -x; fi
    echo "PULSE_DB_PASSWORD is unset and keychain item db-password is missing. Refusing to start. There is no default password. Set the environment variable or store the keychain item the same way make up expects, then retry." >&2
    exit 1
  fi
  export PULSE_DB_PASSWORD="$value"
  if [[ "$xtrace" -eq 1 ]]; then set -x; fi
}

# Host part of host:port. Bracketed IPv6 keeps the brackets: [::1]:11434 -> [::1].
listener_host() {
  local address="$1"
  printf '%s' "${address%:*}"
}

listener_is_loopback() {
  case "$(listener_host "$1")" in
    127.0.0.1|"[::1]"|localhost) return 0 ;;
    *) return 1 ;;
  esac
}

# Read lsof -Fn lines (nADDRESS) or `ss -ltn` lines from stdin.
# Exit 1 when any listen address is not 127.0.0.1, [::1], or localhost.
judge_ollama_listeners() {
  local line address host
  local saw=0
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ -z "$line" ]] && continue
    address=""
    if [[ "$line" == n* ]]; then
      address="${line#n}"
    elif [[ "$line" == LISTEN* ]]; then
      # State Recv-Q Send-Q Local-Address:Port Peer-Address:Port
      local -a fields=()
      read -r -a fields <<<"$line"
      if [[ "${#fields[@]}" -ge 4 ]]; then
        address="${fields[3]}"
      fi
    fi
    [[ -z "$address" ]] && continue
    saw=1
    host="$(listener_host "$address")"
    case "$host" in
      "*"|"0.0.0.0"|"[::]"|"::")
        echo "Ollama is listening on ${address}, which is not localhost. Refusing to start. Bind it to 127.0.0.1:11434 only." >&2
        return 1
        ;;
    esac
    if ! listener_is_loopback "$address"; then
      echo "Ollama is listening on ${address}, which is not localhost. Refusing to start. Bind it to 127.0.0.1:11434 only." >&2
      return 1
    fi
  done
  if [[ "$saw" -eq 0 ]]; then
    echo "Ollama is not listening on port 11434. Continuing with the stub provider unless PULSE_LLM_PROVIDER is set. The app is pointed at http://127.0.0.1:11434." >&2
  fi
  return 0
}

collect_ollama_listeners() {
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:11434 -sTCP:LISTEN -Fn 2>/dev/null || true
    return 0
  fi
  if command -v ss >/dev/null 2>&1; then
    ss -ltnH 'sport = :11434' 2>/dev/null || true
    return 0
  fi
  echo "Neither lsof nor ss is available. Refusing to start because the Ollama listen address cannot be checked." >&2
  return 1
}

ollama_host_is_local() {
  local configured="${OLLAMA_HOST:-}"
  case "$configured" in
    "") return 0 ;;
    *0.0.0.0*|*"[::]"*|"*"|"::")
      echo "Ollama is configured to listen beyond localhost (OLLAMA_HOST=${configured}). Refusing to start. Point it at 127.0.0.1:11434." >&2
      return 1
      ;;
  esac
  return 0
}

ollama_is_local() {
  export PULSE_OLLAMA_BASE_URL="http://127.0.0.1:11434"
  ollama_host_is_local
  local listeners
  listeners="$(collect_ollama_listeners)"
  printf '%s\n' "$listeners" | judge_ollama_listeners
}

main() {
  cd "$ROOT"
  if [[ "${1:-}" == "stop" ]]; then
    make down
    exit 0
  fi

  demo=0
  with_dashboard=0
  local arg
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

  if [[ -n "${PYTHON:-}" ]]; then
    python_bin="$PYTHON"
  elif [[ -x "$ROOT/.venv/bin/python" ]]; then
    python_bin="$ROOT/.venv/bin/python"
  elif command -v python3.12 >/dev/null 2>&1; then
    python_bin="python3.12"
  else
    python_bin="python3"
  fi

  load_db_password
  ollama_is_local

  make up

  local ready=0
  local _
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

  local token xtrace=0
  case $- in
    *x*) xtrace=1; set +x ;;
  esac
  token="$("$python_bin" -c 'from engineering_pulse.security.session_token import issue_session_token
import sys
sys.stdout.write(issue_session_token("demo-user"))')"
  export PULSE_SESSION_TOKEN="$token"
  if [[ "$xtrace" -eq 1 ]]; then set -x; fi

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
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
