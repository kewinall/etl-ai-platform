COMPOSE_PROJECT_NAME := etl-ai-trial
COMPOSE := docker compose -p $(COMPOSE_PROJECT_NAME) -f compose.yaml
PYTHON_IMAGE := python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159
BACKEND_RUN := docker run --rm --network host -v $(CURDIR)/backend:/work/backend:Z -v $(CURDIR)/scripts:/work/scripts:ro,z -v $(CURDIR)/contracts:/work/contracts:ro,z -w /work $(PYTHON_IMAGE)

.PHONY: preflight check test-p1 build deploy-trial smoke-p1 backup-verify rollback-trial

preflight:
	python3 scripts/preflight.py

check:
	$(BACKEND_RUN) sh -c 'pip install --quiet -r backend/requirements-dev.lock && python -m compileall -q backend/app && ruff check backend scripts && python scripts/export_openapi.py --check'
	npm --prefix frontend ci
	npm --prefix frontend run check

test-p1:
	$(BACKEND_RUN) sh -c 'pip install --quiet -r backend/requirements-dev.lock && PYTHONPATH=/work/backend pytest -q backend/tests'
	sh scripts/test_integration.sh

build:
	$(COMPOSE) build --pull=false

deploy-trial:
	@echo 'P1 deploy gate not ready: implement migration, authorization, queue, backup and smoke first.' >&2
	@exit 2

smoke-p1:
	@echo 'P1 smoke gate not ready: implement full P1 contract first.' >&2
	@exit 2

backup-verify:
	@echo 'P1 backup verification not ready: implement restore test first.' >&2
	@exit 2

rollback-trial:
	@echo 'P1 rollback gate not ready: stop dispatch and verify backup before enabling.' >&2
	@exit 2
