PYTHON ?= python

.PHONY: setup lint test cov mutate local-check live-user ollama record docs

setup:
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -e ".[dev]"
	$(PYTHON) -m pre_commit install

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .
	$(PYTHON) -m mypy src/ytmcp/domain
	lint-imports

test:
	$(PYTHON) -m pytest -m "not live"

cov:
	$(PYTHON) -m pytest -m "not live" --cov=ytmcp --cov-report=term-missing --cov-fail-under=80

mutate:
	$(PYTHON) -m mutmut run

local-check:
	$(PYTHON) scripts/local_check.py

live-user:
	$(PYTHON) scripts/live_user.py

record:
	$(PYTHON) scripts/record_fixtures.py --dry-run

docs:
	$(PYTHON) scripts/build_docs.py
	$(PYTHON) scripts/build_docs.py --check

ollama:
	$(PYTHON) scripts/ollama_chat.py
