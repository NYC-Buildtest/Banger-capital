.PHONY: help venv test lint clean

VENV := .venv
PY   := $(VENV)/bin/python

help:
	@echo "make venv   - create the development virtualenv"
	@echo "make test   - run the test suite"
	@echo "make lint   - shellcheck the installer scripts"

venv: $(VENV)/bin/activate
$(VENV)/bin/activate: pyproject.toml
	python3 -m venv $(VENV)
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -e ".[dev]"
	touch $@

test: venv
	$(PY) -m pytest -q

lint:
	shellcheck install/*.sh

clean:
	rm -rf $(VENV) .pytest_cache **/__pycache__ *.egg-info
