COMPOSE_PROJECT_NAME := etl-ai-trial
COMPOSE := docker compose -p $(COMPOSE_PROJECT_NAME) -f compose.yaml
PYTHON_IMAGE := python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159
BACKEND_RUN := docker run --rm --network host -v $(CURDIR)/backend:/work/backend:Z -v $(CURDIR)/scripts:/work/scripts:ro,z -v $(CURDIR)/contracts:/work/contracts:ro,z -w /work $(PYTHON_IMAGE)

.PHONY: probe-p4-runtime-stage-table probe-p4-runtime-final test-p4-runtime-api-run-vertica test-p4-runtime-api-absent-vertica test-p4-runtime-api-lost-ack-vertica test-p4-customer-stage-vertica test-p4-customer-final-vertica test-p4-customer-false-oracle-vertica test-p4-decimal-stage-vertica test-p4-decimal-final-vertica

.PHONY: preflight check test-p1 build build-model build-proxy test-model-boundary test-proxy-policy test-hop-source test-hop-select test-hop-filter test-hop-sort test-hop-numeric-cast test-hop-typed-source test-hop-temporal-cast test-hop-typed-filter test-hop-typed-sort test-hop-cast-matrix test-hop-composed test-hop-linear test-hop-append-draft test-hop-fixed-drafts test-hop-staging test-hop-staging-vertica test-p4-api-run-vertica test-p4-runtime-secrets provision-p4-trial-roles test-p4-runtime-schema provision-p4-runtime-schema test-p4-vertica-backup backup-p4-vertica test-p4-vertica-restore-check restore-check-p4-vertica test-hop-sandbox test-hop-real test-hop-tempdb test-hop-aggregate test-hop-dedup test-hop-join deploy-trial smoke-p1 smoke-p3-model smoke-p3-queue backup-verify rollback-trial

preflight:
	python3 scripts/preflight.py

check:
	$(BACKEND_RUN) sh -c 'pip install --quiet -r backend/requirements-dev.lock && python -m compileall -q backend/app && ruff check backend scripts && python scripts/export_openapi.py --check && python scripts/export_design_schema.py --check && python scripts/export_ai_schema.py --check'
	npm --prefix frontend ci
	npm --prefix frontend run check
	python3 scripts/check_model_isolation.py

test-p1:
	$(BACKEND_RUN) sh -c 'pip install --quiet -r backend/requirements-dev.lock && PYTHONPATH=/work/backend pytest -q backend/tests'
	sh scripts/test_integration.sh

build:
	$(COMPOSE) build --pull=false

build-model:
	docker build --pull=false -f backend/Dockerfile.model -t etl-ai-model:$(or $(ETL_AI_IMAGE_TAG),local) backend

build-proxy:
	docker build --pull=false -t etl-ai-proxy:$(or $(ETL_AI_IMAGE_TAG),local) proxy

test-proxy-policy:
	python3 scripts/test_proxy_policy.py etl-ai-proxy:$(or $(ETL_AI_IMAGE_TAG),local) etl-ai-model:$(or $(ETL_AI_IMAGE_TAG),local)

test-hop-source:
	sh scripts/test_p3_hop_source.sh

test-hop-select:
	sh scripts/test_p3_hop_select.sh

test-hop-filter:
	sh scripts/test_p3_hop_filter.sh

test-hop-sort:
	sh scripts/test_p3_hop_sort.sh

test-hop-numeric-cast:
	sh scripts/test_p3_hop_numeric_cast.sh

test-hop-typed-source:
	sh scripts/test_p3_hop_typed_source.sh

test-hop-temporal-cast:
	sh scripts/test_p3_hop_temporal_cast.sh

test-hop-typed-filter:
	sh scripts/test_p3_hop_typed_filter.sh

test-hop-typed-sort:
	sh scripts/test_p3_hop_typed_sort.sh

test-hop-cast-matrix:
	sh scripts/test_p3_hop_cast_matrix.sh

test-hop-composed:
	sh scripts/test_p3_hop_composed.sh

test-hop-linear:
	sh scripts/test_p3_hop_linear.sh

test-hop-append-draft:
	sh scripts/test_p3_hop_append.sh

test-hop-fixed-drafts:
	sh scripts/test_p3_hop_fixed_drafts.sh

test-hop-staging:
	sh scripts/test_p4_staging_h2.sh

test-hop-staging-vertica:
	python3 scripts/test_p4_staging_vertica.py

test-p4-api-run-vertica:
	python3 scripts/test_p4_api_run_vertica.py

test-p4-runtime-secrets:
	python3 scripts/test_p4_runtime_secrets.py

provision-p4-trial-roles:
	python3 scripts/p4_runtime_roles.py

test-p4-runtime-schema:
	python3 scripts/test_p4_runtime_schema.py

provision-p4-runtime-schema:
	python3 scripts/p4_runtime_schema.py

probe-p4-runtime-stage-table:
	python3 scripts/probe_p4_runtime_stage_table.py --manifest "$(MANIFEST)"

probe-p4-runtime-final:
	python3 scripts/probe_p4_runtime_final.py --manifest "$(MANIFEST)"

test-p4-runtime-api-run-vertica:
	python3 scripts/test_p4_runtime_api_run_vertica.py --manifest "$(MANIFEST)"

test-p4-runtime-api-absent-vertica:
	python3 scripts/test_p4_runtime_api_run_vertica.py --case absent --manifest "$(MANIFEST)"

test-p4-runtime-api-lost-ack-vertica:
	python3 scripts/test_p4_runtime_api_run_vertica.py --case lost_ack --manifest "$(MANIFEST)"

test-p4-customer-stage-vertica:
	python3 scripts/test_p4_customer_stage_vertica.py --format "$(FORMAT)" --manifest "$(MANIFEST)"

test-p4-customer-final-vertica:
	python3 scripts/test_p4_customer_stage_vertica.py --format "$(FORMAT)" --publish --manifest "$(MANIFEST)"

test-p4-customer-false-oracle-vertica:
	python3 scripts/test_p4_customer_stage_vertica.py --format "$(FORMAT)" --false-oracle --manifest "$(MANIFEST)"

test-p4-decimal-stage-vertica:
	python3 scripts/test_p4_customer_stage_vertica.py --format "$(FORMAT)" --profile decimal --manifest "$(MANIFEST)"

test-p4-decimal-zero-vertica:
	python3 scripts/test_p4_customer_stage_vertica.py --format CSV --profile decimal --zero --manifest "$(MANIFEST)"

test-p4-decimal-final-vertica:
	python3 scripts/test_p4_customer_stage_vertica.py --format "$(FORMAT)" --profile decimal --publish --manifest "$(MANIFEST)"

test-p4-vertica-backup:
	python3 scripts/test_p4_vertica_backup.py

backup-p4-vertica:
	python3 scripts/p4_vertica_backup.py

test-p4-vertica-restore-check:
	python3 scripts/test_p4_vertica_restore_check.py

restore-check-p4-vertica:
	python3 scripts/p4_vertica_restore_check.py --manifest "$(MANIFEST)"

test-hop-sandbox:
	python3 scripts/test_p4_hop_sandbox.py

test-hop-real:
	python3 scripts/test_p4_real_hop.py

test-hop-tempdb:
	python3 scripts/test_p4_tempdb_isolation.py

test-hop-aggregate:
	sh scripts/test_p3_hop_aggregate.sh

test-hop-dedup:
	sh scripts/test_p3_hop_dedup.sh

test-hop-join:
	sh scripts/test_p3_hop_join.sh

test-model-boundary:
	python3 scripts/test_model_socket_mount.py etl-ai-model:$(or $(ETL_AI_IMAGE_TAG),local) etl-ai-api:$(or $(ETL_AI_IMAGE_TAG),local)

deploy-trial:
	python3 scripts/trial_ops.py deploy --release "$(RELEASE)"

smoke-p1:
	python3 scripts/trial_ops.py smoke

smoke-p3-model:
	python3 scripts/smoke_p3_model.py

smoke-p3-queue:
	sh scripts/test_p3_live_queue.sh

backup-verify:
	python3 scripts/trial_ops.py backup

rollback-trial:
	python3 scripts/trial_ops.py rollback $(if $(BACKUP),--backup "$(BACKUP)",)
