SHELL := /bin/bash
.DEFAULT_GOAL := help
COMPOSE ?= docker compose
PROFILE ?= full
STACK ?= demo
ENV_FILE ?= .env

# STACK=demo (default) adds the example platform and injector from demo/docker-compose.yml.
# STACK=product uses only the core compose file and blank example templates in config/
# (no demo/ directory required). PROFILE=lite disables optional demo observability services.
COMPOSE_FILES := -f docker-compose.yml
ifeq ($(PROFILE),lite)
	COMPOSE_FILES += -f docker-compose.lite.yml
endif
ifeq ($(STACK),demo)
	COMPOSE_FILES += -f demo/docker-compose.yml
	RUFF_DIRS := services tests demo/services/injector
	MYPY_DIRS := services/investigator services/gateway services/warehouse_reader services/change_log demo/services/injector
else
	RUFF_DIRS := services tests
	MYPY_DIRS := services/investigator services/gateway services/warehouse_reader services/change_log
endif

DC := $(COMPOSE) $(COMPOSE_FILES) --env-file $(ENV_FILE)
export DC

EVAL_REPEATS ?= 1

.PHONY: help setup up down demo demo-level2 reset inject lint test test-unit test-e2e test-safety product-check ui logs clean

help: ## Show targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS=":.*?## "}; {printf "\033[36m%-18s\033[0m %s\n", $$1, $$2}'

setup: ## Copy env file if missing
	@test -f .env || cp .env.example .env
	@echo ".env ready"

up: setup ## Start the platform
	$(DC) up -d --build

down: ## Stop and remove containers
	$(DC) down -v --remove-orphans

logs: ## Tail logs
	$(DC) logs -f --tail=200

ps: ## Show services
	$(DC) ps

reset: setup ## Reset platform to clean healthy baseline
	$(DC) run --rm injector python -m injector.cli reset

inject: setup ## Inject a fault: make inject SCENARIO=<name>
	$(DC) run --rm injector python -m injector.cli inject --scenario $(SCENARIO)

demo: setup ## One-command demo: start, wait for healthy baseline, inject sample fault, run investigator
	./demo/scripts/demo.sh

demo-level2: setup ## Repeatable Level 2 incident-agent demo ending at the human approval gate
	./demo/scripts/demo_level2.sh

lint: ## Run lint/type checks in Docker
	$(DC) --profile tools run --rm tools ruff check $(RUFF_DIRS)
	$(DC) --profile tools run --rm tools mypy $(MYPY_DIRS)

test: test-unit test-safety ## Run all tests in Docker

test-unit: ## Unit tests
	$(DC) --profile tools run --rm tools pytest -q tests/unit

test-safety: ## Safety/read-only enforcement tests
	$(DC) --profile tools run --rm tools pytest -q tests/safety

test-local: ## Run unit+safety tests locally (fallback when Docker image build is unavailable)
	bash scripts/test_local.sh

test-e2e: ## End-to-end tests (requires platform up)
	$(DC) --profile tools run --rm netprobe
	$(DC) --profile tools run --rm tools pytest -q tests/e2e

eval: setup ## Run benchmark evaluation (EVAL_REPEATS=2 for repeats)
	$(DC) --profile tools run --rm -e EVAL_REPEATS=$(EVAL_REPEATS) tools python -m evaluation.run --config config/evaluation.yaml

report: ## Generate usage declaration from audit log
	$(DC) --profile tools run --rm tools python -m scripts.usage_report

product-check: setup ## Validate that the product compose and blank example config start without demo/
	docker compose -f docker-compose.yml --env-file $(ENV_FILE) config -q
	docker compose -f docker-compose.yml --env-file $(ENV_FILE) --profile tools run --rm tools python -c "from investigator.config import load_settings; from investigator.startup_validation import validate_startup_config; validate_startup_config(load_settings()); print('product startup config OK')"

clean: down ## Remove generated artifacts
	rm -rf reports/out/* .pytest_cache .mypy_cache .ruff_cache
