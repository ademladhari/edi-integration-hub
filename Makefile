# Recipes are single plain commands, so they run under sh and under Windows cmd.
.DEFAULT_GOAL := help
RUN := uv run --locked
COMPOSE := docker compose --env-file .env -f ops/docker-compose.yml

.PHONY: help install format lint typecheck test integration specs schemas generator-check sim-partners simulate loadtest load-profile chaos keys up smoke send confirm demo-traffic alert-tests alert-drill status logs restart down e2e

help:
	@echo "install    install dependencies and the pre-commit hooks"
	@echo "format     format the code and apply safe lint fixes"
	@echo "lint       check formatting and lint rules"
	@echo "typecheck  mypy in strict mode"
	@echo "test       unit tests, with the 90% coverage gate on edi_core"
	@echo "integration  tests that need the running stack (make up first)"
	@echo "specs      rebuild specs/d96a from the UNECE zip in specs/source"
	@echo "schemas    rebuild docs/schemas from the canonical models"
	@echo "up         start the local stack and wait until all of it is healthy"
	@echo "smoke      check that every part of the running stack works"
	@echo "send       upload a file as a partner: make send FILE=order.edi PARTNER=partner-b"
	@echo "confirm    answer our order responses as the partners do; REFUSE=1 to refuse them"
	@echo "demo-traffic  send files for some minutes: make demo-traffic MINUTES=2"
	@echo "alert-tests  test the alert rules and check the settings of Alertmanager"
	@echo "alert-drill  cause every alert on the running stack, about 25 minutes"
	@echo "generator-check  does the validator find every error that the generator makes?"
	@echo "sim-partners  create test partners, then make up: make sim-partners COUNT=10"
	@echo "simulate   test partners trade with the hub, then everything is counted: RATE=5 MINUTES=1"
	@echo "loadtest   80 minutes, needs ten test partners: make loadtest NAME=before"
	@echo "load-profile  where the processor spends its time under a burst, 2 minutes"
	@echo "chaos      break one thing at a time under traffic, 50 minutes: make chaos ONLY=3"
	@echo "status     show the containers and their health"
	@echo "logs       show the last log lines: make logs SERVICE=intake, or with SINCE=1h all of an hour"
	@echo "restart    restart one service: make restart SERVICE=intake"
	@echo "down       stop the stack and delete its data"
	@echo "keys       create SSH keys and passwords, if missing (make up does this)"
	@echo "e2e        end-to-end tests on the running stack, some of which stop services"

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

integration:
	$(RUN) pytest tests/integration

specs:
	$(RUN) python tools/specgen/generate.py specs/source/d96a.zip specs/d96a

schemas:
	$(RUN) python -m edi_mapping.schemas docs/schemas

TRADES := 12000
generator-check:
	$(RUN) python tools/generator/check.py --trades $(TRADES) --report docs/results/generator.md

# COUNT=0 removes them again.
COUNT := 10
sim-partners:
	$(RUN) python tools/generator/accounts.py $(COUNT)

RATE := 5
simulate:
	$(RUN) python tools/generator/simulate.py --minutes $(MINUTES) --rate $(RATE)

NAME := latest
loadtest:
	$(RUN) python tools/loadtest/run.py $(NAME)

load-profile:
	$(RUN) python tools/loadtest/stopwatch.py

ONLY :=
chaos:
	$(RUN) python tools/chaos/chaos.py $(ONLY)

keys:
	$(RUN) python tools/stack/keys.py

up: keys
	$(COMPOSE) up --detach --build --wait --wait-timeout 300

smoke:
	$(RUN) python tools/stack/smoke.py

PARTNER := partner-a
send:
	$(RUN) python tools/stack/send.py --new --partner $(PARTNER) $(FILE)

# Without PARTNER=...: all of them.
REFUSE :=
confirm:
	$(RUN) python tools/stack/confirm.py $(if $(filter command line,$(origin PARTNER)),$(PARTNER)) $(if $(REFUSE),--refuse)

MINUTES := 2
demo-traffic:
	$(RUN) python tools/stack/traffic.py --minutes $(MINUTES)

# Relative paths, because Git Bash on Windows would rewrite /etc/... into a Windows path.
alert-tests: keys
	$(COMPOSE) run --rm --no-deps -T --entrypoint promtool prometheus test rules ../etc/prometheus/tests/alerts.yml
	$(COMPOSE) run --rm --no-deps -T --entrypoint amtool alertmanager check-config ../etc/alertmanager/alertmanager.yml

# PART=messages or PART=services for one half of it, PART=partner for the shortest part.
PART := all
alert-drill:
	$(RUN) python tools/stack/alert_drill.py $(PART)

status:
	$(COMPOSE) ps --all

# Without a service: all of them.
SERVICE :=
logs:
	$(COMPOSE) logs $(if $(SINCE),--since $(SINCE),--tail 50) $(SERVICE)

restart:
	$(COMPOSE) restart $(SERVICE)

# Deletes the containers, the network and all stored data. The keys and .env stay.
down:
	$(COMPOSE) down --volumes --remove-orphans

# The browser is downloaded once, about 200 MB.
e2e:
	$(RUN) playwright install chromium
	$(RUN) pytest tests/e2e
