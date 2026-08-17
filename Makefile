.PHONY: install test lint sync-taxonomy daily daily-steam backfill web-dev web-build

PY := python3
PIPELINE := pipeline

install:
	$(PY) -m pip install -r $(PIPELINE)/requirements-dev.txt

test:
	cd $(PIPELINE) && $(PY) -m pytest tests/ -q

lint:
	cd $(PIPELINE) && $(PY) -m ruff check gamescout tests

sync-taxonomy:
	cd $(PIPELINE) && $(PY) -m gamescout.jobs.sync_taxonomy

daily:
	cd $(PIPELINE) && $(PY) -m gamescout.jobs.daily

# Первые две недели имеет смысл гонять только Steam:
# если список быстрорастущих мелких игр сам по себе не удивляет,
# Reddit и Trends этого не спасут.
daily-steam:
	cd $(PIPELINE) && $(PY) -m gamescout.jobs.daily --only steam signals

backfill:
	cd $(PIPELINE) && $(PY) -m gamescout.jobs.backfill

web-dev:
	cd web && npm run dev

web-build:
	cd web && npm run build
