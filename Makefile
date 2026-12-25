# Recipes are single plain commands, so they run under sh and under Windows cmd.
.DEFAULT_GOAL := help
RUN := uv run --locked

.PHONY: help install format lint typecheck test specs up down e2e keys

help:
	@echo "install    install dependencies and the pre-commit hooks"
	@echo "format     format the code and apply safe lint fixes"
	@echo "lint       check formatting and lint rules"
	@echo "typecheck  mypy in strict mode"
	@echo "test       unit tests, with the 90% coverage gate on edi_core"
	@echo "specs      rebuild specs/d96a from the UNECE zip in specs/source"
	@echo "up, down, keys  local Docker stack (step 8, not built yet)"
	@echo "e2e        end-to-end test (Phase 2, not built yet)"

install:
	uv sync --locked
	$(RUN) pre-commit install

format:
	$(RUN) ruff check --fix .
	$(RUN) ruff format .

lint:
	$(RUN) ruff check .
	$(RUN) ruff format --check .

typecheck:
	$(RUN) mypy

test:
	$(RUN) pytest --cov

specs:
	$(RUN) python tools/specgen/generate.py specs/source/d96a.zip specs/d96a

# Not built yet. These fail on purpose, so nobody mistakes them for passing.
up down keys:
	@echo "make $@ arrives in step 8 (local Docker stack)" && exit 1

e2e:
	@echo "make e2e arrives in Phase 2, once the pipeline runs" && exit 1
