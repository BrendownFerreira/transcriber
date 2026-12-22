PYTHON ?= python3
BIN := .venv/bin

.PHONY: install run test lint fmt pre-commit

$(BIN)/python:
	$(PYTHON) -m venv .venv

install: $(BIN)/python
	$(BIN)/python -m pip install -e ".[dev]"

run:
	$(BIN)/transcriber

test:
	$(BIN)/python -m pytest

lint:
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

fmt:
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

pre-commit:
	$(BIN)/python -m pip install pre-commit
	$(BIN)/pre-commit install
