PYTHON      ?= python3
PORT        ?= 8080
UPLOADS_DIR ?= ./uploads

.PHONY: run test

run:
	$(PYTHON) main.py --port $(PORT) --uploads-dir $(UPLOADS_DIR)

test:
	PYTHONPATH=.. $(PYTHON) -m unittest discover -s tests -p 'test_*.py' -t ..
