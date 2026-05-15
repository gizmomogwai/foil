BOOTSTRAP_PYTHON ?= python3
VENV_DIR         ?= .venv
PYTHON           ?= $(if $(wildcard $(VENV_DIR)/bin/python),$(VENV_DIR)/bin/python,$(BOOTSTRAP_PYTHON))
PORT        ?= 8080
UPLOADS_DIR ?= ./uploads

.PHONY: setup run test ruff black black-check lint

setup:
	rm -rf $(VENV_DIR)
	$(BOOTSTRAP_PYTHON) -m venv $(VENV_DIR)
	$(VENV_DIR)/bin/python -m pip install --upgrade pip
	$(VENV_DIR)/bin/python -m pip install -r requirements-dev.txt

run:
	PYTHONPATH=.. $(PYTHON) -m server.main --port $(PORT) --uploads-dir $(UPLOADS_DIR)

test:
	PYTHONPATH=.. $(PYTHON) -m unittest discover -s tests -p 'test_*.py' -t ..

ruff:
	$(PYTHON) -m ruff check .

black:
	$(PYTHON) -m black .

black-check:
	$(PYTHON) -m black --check .

lint: ruff black-check
