PY := uv run python

.PHONY: setup ingest calibrate alerts evaluate test lint
setup:
	uv sync
ingest:
	$(PY) -m src.ingest
calibrate:
	$(PY) -m src.alerts --calibrate
alerts:
	$(PY) -m src.alerts
evaluate:
	$(PY) -m src.evaluate
test:
	uv run pytest -q
lint:
	uv run ruff check src tests
