.PHONY: install test lint build smoke

install:
	pip install -e ".[dev,mcp,files,excel,llm,sqlguard,period]"

test:
	pytest -q

lint:
	ruff check src tests

build:
	python -m build

smoke:
	python scripts/smoke.py
