SHELL := /bin/bash
.PHONY: install dev test lint typecheck fmt run discover docker

# Prefer the venv binaries when present; fall back to PATH otherwise.
VENV := .venv/bin
PY   := $(if $(wildcard $(VENV)/python),$(VENV)/python,python)
PIP  := $(if $(wildcard $(VENV)/pip),$(VENV)/pip,pip)
UVI  := $(if $(wildcard $(VENV)/uvicorn),$(VENV)/uvicorn,uvicorn)
PYT  := $(if $(wildcard $(VENV)/pytest),$(VENV)/pytest,pytest)
RUFF := $(if $(wildcard $(VENV)/ruff),$(VENV)/ruff,ruff)
MYP  := $(if $(wildcard $(VENV)/mypy),$(VENV)/mypy,mypy)

install:
	$(PIP) install -e ".[dev]"

run:
	@source scripts/load-secrets.sh && $(UVI) copilot.main:app --reload --host 0.0.0.0 --port 8080

discover:
	@source scripts/load-secrets.sh && $(PY) -m scripts.discover_metabase

test:
	$(PYT)

lint:
	$(RUFF) check src tests scripts

fmt:
	$(RUFF) format src tests scripts
	$(RUFF) check --fix src tests scripts

typecheck:
	$(MYP) src

docker:
	docker compose build
