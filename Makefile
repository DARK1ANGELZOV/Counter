.PHONY: help install run test lint fmt typecheck check lock deploy install-server backup redteam bench screens reset-analytics extension verify

DB ?= data/prilavok.db
PY := .venv/bin/python
HOST ?= prilavok

help:            ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'

install:         ## dev environment with the exact production versions
	python3 -m venv .venv && .venv/bin/pip install -r requirements.lock

run:             ## local server on :18990 (reads .env)
	.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 18990 --reload

test:            ## unit + API tests (hermetic: no .env, temp DB)
	$(PY) -m pytest

lint:            ## ruff
	.venv/bin/ruff check app tests bench scripts

fmt:             ## ruff autofix (imports, simple issues)
	.venv/bin/ruff check --fix app tests bench scripts

typecheck:       ## mypy on app/
	.venv/bin/mypy app

check: lint typecheck test   ## everything CI runs

lock:            ## refresh requirements.lock from the current venv
	{ echo "# Exact versions (pip freeze), $$(date -u +%F)."; .venv/bin/pip freeze --exclude-editable; } > requirements.lock

deploy:          ## checked deploy with automatic rollback (scripts/deploy.sh)
	bash scripts/deploy.sh $(HOST)

install-server:  ## one-time server setup (run ON the server, as root)
	bash deploy/install.sh

backup:          ## database backup now (normally the daily systemd timer does it)
	$(PY) -m scripts.backup --dir /var/backups/prilavok

redteam:         ## 100 attack scenarios against the mandate
	$(PY) -m bench.mandate_redteam --save $(DB)

bench: redteam   ## intent → payment benchmark
	set -a; [ -f .env ] && . ./.env; set +a; $(PY) -m bench.commerce_benchmark

screens:
	set -a; [ -f .env ] && . ./.env; set +a; $(PY) bench/screens.py

reset-analytics:
	$(PY) -m bench.reset_demo_analytics

extension:       ## build the browser extension zip
	$(PY) -m bench.build_extension

verify:          ## end-to-end check of the live system (70 checks) → /verify
	set -a; [ -f .env ] && . ./.env; set +a; $(PY) -m bench.verify_all
