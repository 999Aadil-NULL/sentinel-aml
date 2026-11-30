PY := uv run python

.PHONY: setup ingest test lint
setup:
	uv sync
ingest:
	$(PY) -m src.ingest
test:
	uv run pytest -q
lint:
	uv run ruff check src tests
