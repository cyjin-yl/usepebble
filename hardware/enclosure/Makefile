PYTHON ?= python3

.PHONY: models test
models:
	$(PYTHON) generate.py

test:
	cd ../.. && $(PYTHON) -m pytest -q hardware/enclosure/tests
