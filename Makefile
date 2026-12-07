.PHONY: install up down migrate ingest-demo radar drift test lint typecheck api worker mcp

PYTHON ?= python3
export PULSE_LLM_PROVIDER ?= stub
export PULSE_LLM_MODEL ?= Qwen4-35B-A3B

install:
	$(PYTHON) -m pip install -e ".[dev]"

up:
	@password="$${PULSE_DB_PASSWORD:-$$($(PYTHON) -m engineering_pulse.cli print-db-password)}"; \
	test -n "$$password"; \
	PULSE_DB_PASSWORD="$$password" docker compose up -d postgres

down:
	docker compose down

migrate:
	$(PYTHON) -m alembic upgrade head

ingest-demo: migrate
	$(PYTHON) -m engineering_pulse.cli ingest-demo

radar:
	$(PYTHON) -m engineering_pulse.cli radar --days 30 --principal demo-user

drift:
	$(PYTHON) -m engineering_pulse.cli drift --days 30 --principal demo-user

lint:
	$(PYTHON) -m ruff check backend tests scripts

typecheck:
	$(PYTHON) -m mypy

test: lint typecheck
	$(PYTHON) -m pytest

api:
	$(PYTHON) -m uvicorn engineering_pulse.api.app:app --app-dir backend --host 127.0.0.1 --port 8080

worker:
	$(PYTHON) -m engineering_pulse.worker

mcp:
	$(PYTHON) -m engineering_pulse.mcp_server
