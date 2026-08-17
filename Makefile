.PHONY: install test lint sync-taxonomy daily daily-steam backfill backfill-dry web-dev web-build

# На Windows интерпретатор зовётся python, а самого make может не быть вовсе —
# прямые команды на этот случай собраны в DEPLOY.md.
PY ?= python3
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

# Пробный прогон без записи в БД: посмотреть, осмысленные ли данные,
# прежде чем занимать час.
backfill-dry:
	cd $(PIPELINE) && $(PY) -m gamescout.jobs.backfill --limit 20 --dry-run

web-dev:
	cd web && npm run dev

web-build:
	cd web && npm run build
