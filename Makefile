.PHONY: help install-analytics lint format architecture-check architecture-build up observability-up observability-down down dev-analytics-api dev-analytics-web dev-products analytics-reference-smoke analytics-reference-up analytics-triage-eval analytics-proposals-eval analytics-dbt-eval analytics-prompts-eval analytics-review-eval analytics-evaluation-eval analytics-rollout-eval analytics-drift-eval analytics-poisoning-eval analytics-security-eval analytics-resilience-drill analytics-operations-drill analytics-m7-correctness analytics-m7-retrieval analytics-m7-abstention analytics-m7-isolation analytics-m7-reliability analytics-m7-performance analytics-m7-provider analytics-m7-onboarding analytics-m7-manifest analytics-cost-calibration analytics-golden test-analytics seed-olist seed-dataset bootstrap-github-repo deploy-analytics-azure

help:
	@echo "KoraIQ Analytics commands"
	@echo
	@printf "  %-34s %s\n" "install-analytics" "Install the API's Python dependencies"
	@printf "  %-34s %s\n" "lint" "Check with ruff"
	@printf "  %-34s %s\n" "format" "Fix and format with ruff"
	@printf "  %-34s %s\n" "architecture-check" "Validate the diagram sources"
	@printf "  %-34s %s\n" "architecture-build" "Validate and rebuild the diagram pages"
	@printf "  %-34s %s\n" "up" "Start PostgreSQL in Docker"
	@printf "  %-34s %s\n" "observability-up" "Start Docker with the observability profile"
	@printf "  %-34s %s\n" "observability-down" "Stop the observability profile"
	@printf "  %-34s %s\n" "down" "Stop the Docker services"
	@printf "  %-34s %s\n" "dev-analytics-api" "Run the API on port 8090"
	@printf "  %-34s %s\n" "dev-analytics-web" "Run the web app on port 5174"
	@printf "  %-34s %s\n" "dev-products" "Run the API and web app in Docker"
	@printf "  %-34s %s\n" "test-analytics" "Run the API tests"
	@printf "  %-34s %s\n" "seed-olist" "Load the Olist dataset into PostgreSQL"
	@printf "  %-34s %s\n" "seed-dataset" "Load any CSV dataset into PostgreSQL"
	@printf "  %-34s %s\n" "bootstrap-github-repo" "Plan the GitHub repository settings (APPLY=1 applies)"
	@printf "  %-34s %s\n" "deploy-analytics-azure" "Build and deploy the API and web app to AKS"
	@echo
	@echo "Local evaluations and drills (no network)"
	@echo
	@printf "  %-34s %s\n" "analytics-reference-smoke" "Run both governed smoke journeys (fakes only)"
	@printf "  %-34s %s\n" "analytics-reference-up" "Serve the governed v2 API locally with fakes (port 8095)"
	@printf "  %-34s %s\n" "analytics-triage-eval" "Run the ADS-051 triage corpus (fakes only)"
	@printf "  %-34s %s\n" "analytics-proposals-eval" "Run the ADS-052 proposal corpus (fakes only)"
	@printf "  %-34s %s\n" "analytics-dbt-eval" "Run the ADS-053 dbt proposal corpus (fakes only)"
	@printf "  %-34s %s\n" "analytics-prompts-eval" "Run the ADS-054 prompt registry corpus (fakes only)"
	@printf "  %-34s %s\n" "analytics-review-eval" "Run the ADS-055 review workflow corpus (fakes only)"
	@printf "  %-34s %s\n" "analytics-evaluation-eval" "Run the ADS-056 candidate evaluation corpus (fakes only)"
	@printf "  %-34s %s\n" "analytics-rollout-eval" "Run the ADS-057 rollout corpus (fakes only)"
	@printf "  %-34s %s\n" "analytics-drift-eval" "Run the ADS-058 drift corpus (synthetic windows)"
	@printf "  %-34s %s\n" "analytics-poisoning-eval" "Run the ADS-059 poisoning corpus (fakes only)"
	@printf "  %-34s %s\n" "analytics-security-eval" "Run the ADS-067 security corpus and findings register (fakes only)"
	@printf "  %-34s %s\n" "analytics-resilience-drill" "Run the ADS-068 restore and failover drills (local, fakes only)"
	@printf "  %-34s %s\n" "analytics-operations-drill" "Run the ADS-069 operations drill"
	@printf "  %-34s %s\n" "analytics-m7-correctness" "Run the ADS-071 evaluation: correctness and engine equivalence"
	@printf "  %-34s %s\n" "analytics-m7-retrieval" "Run the ADS-072 evaluation: context retrieval"
	@printf "  %-34s %s\n" "analytics-m7-abstention" "Run the ADS-073 evaluation: ambiguity and abstention"
	@printf "  %-34s %s\n" "analytics-m7-isolation" "Run the ADS-074 evaluation: security and tenant isolation"
	@printf "  %-34s %s\n" "analytics-m7-reliability" "Run the ADS-075 evaluation: reliability and failures"
	@printf "  %-34s %s\n" "analytics-m7-performance" "Run the ADS-076 evaluation: latency and cost"
	@printf "  %-34s %s\n" "analytics-m7-provider" "Run the ADS-077 evaluation: provider variance and rollback"
	@printf "  %-34s %s\n" "analytics-m7-onboarding" "Run the ADS-078 evaluation: second-tenant onboarding"
	@printf "  %-34s %s\n" "analytics-m7-manifest" "Build the ADS-079 final evidence manifest"
	@printf "  %-34s %s\n" "analytics-cost-calibration" "Check the cost-unit calibration mechanism"
	@printf "  %-34s %s\n" "analytics-golden" "Run the M4 golden suite (fakes only)"

install-analytics:
	pip install -r services/analytics-api/requirements.txt

lint:
	ruff check

format:
	ruff check --fix && ruff format

architecture-check:
	./scripts/architecture/archify.sh validate architecture docs/diagrams/agentic-data-stack.architecture.json --quality showcase --json
	./scripts/architecture/archify.sh validate workflow docs/diagrams/agentic-data-stack-request.workflow.json --quality showcase --json
	./scripts/architecture/archify.sh validate workflow docs/diagrams/question-to-certified-answer.workflow.json --quality showcase --json

architecture-build: architecture-check
	./scripts/architecture/archify.sh deliver architecture docs/diagrams/agentic-data-stack.architecture.json docs/diagrams/agentic-data-stack-system.html --quality showcase --json
	./scripts/architecture/archify.sh deliver workflow docs/diagrams/agentic-data-stack-request.workflow.json docs/diagrams/agentic-data-stack-request.html --quality showcase --json
	./scripts/architecture/archify.sh deliver workflow docs/diagrams/question-to-certified-answer.workflow.json docs/diagrams/question-to-certified-answer.html --quality showcase --json

up:
	docker compose up -d

observability-up:
	docker compose --profile observability up -d

observability-down:
	docker compose --profile observability down

down:
	docker compose down

dev-analytics-api:
	cd services/analytics-api && PYTHONPATH=.:../.. uvicorn app.main:app --reload --host 0.0.0.0 --port 8090

dev-analytics-web:
	cd apps/analytics-web && npm run dev -- --host 0.0.0.0

dev-products:
	docker compose --profile products up --build

# Local reference stack (fakes only, no network): both smoke journeys, or serve the v2 API locally.
analytics-reference-smoke:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack smoke

analytics-reference-up:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack up

# ADS-051 triage corpus (fakes only), reported against the user-approved triage thresholds.
analytics-triage-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack triage --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-052 change-proposal corpus (fakes only), reported against the user-approved thresholds.
analytics-proposals-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack proposals --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-053 dbt proposal corpus (fakes only; dbt is never run), reported against the user-approved thresholds.
analytics-dbt-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack dbt --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-054 prompt/example registry corpus (fakes only); thresholds are proposed until the user approves them.
analytics-prompts-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack prompts --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-055 review workflow corpus (fakes only); thresholds are proposed until the user approves them.
analytics-review-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack review --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-056 candidate evaluation corpus (fakes only); thresholds are proposed until the user approves them.
analytics-evaluation-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack evaluation --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-057 rollout corpus (fakes only; simulated observers); thresholds are proposed until the user approves them.
analytics-rollout-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack rollout --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-058 drift corpus (synthetic windows); alert rules and thresholds are proposed until the user approves them.
analytics-drift-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack drift --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-059 closed-loop safety and poisoning corpus (fakes only); thresholds are proposed until the user approves them.
analytics-poisoning-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack poisoning --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-067 security corpus and findings register (fakes only); thresholds are proposed until the user approves them.
analytics-security-eval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack security --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-068 restore and failover drills (local SQLite/DuckDB, fakes); objectives are proposed until the user approves them.
analytics-resilience-drill:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack resilience --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-069 seeded-failure operations drill (fakes only): alerts, runbooks, diagnosis, and replay.
analytics-operations-drill:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack operations --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-071 end-to-end correctness and PostgreSQL/DuckDB equivalence on the ADS-070 corpus (fakes only); thresholds and corpus are proposed.
analytics-m7-correctness:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack m7 071 --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-072 context/ontology retrieval, provenance, freshness, and token-efficiency evaluation (fakes only); thresholds are proposed.
analytics-m7-retrieval:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack m7 072 --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-073 ambiguity, abstention, unsupported-question, and calibration evaluation (fakes only); thresholds are proposed.
analytics-m7-abstention:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack m7 073 --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-074 security, tenant-isolation, and policy adversarial evaluation (fakes only); thresholds are proposed. Not a security review.
analytics-m7-isolation:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack m7 074 --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-075 reliability, crash/replay, dependency-failure, and chaos evaluation (fakes only); thresholds are proposed.
analytics-m7-reliability:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack m7 075 --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-076 latency, concurrency, token, warehouse, and cost evaluation (fakes only); thresholds and prices are proposed placeholders.
analytics-m7-performance:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack m7 076 --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-077 provider variance, degraded-mode, and rollback evaluation (fakes only); thresholds are proposed.
analytics-m7-provider:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack m7 077 --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-078 second-tenant and Apache Ossie onboarding drill (fakes only; sandbox registry, no certification); thresholds are proposed.
analytics-m7-onboarding:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack m7 078 --write-report ../../docs/execution/enterprise-analytics/reports

# ADS-079 final evidence manifest: links artifacts by digest and lists what blocks a release. It never decides or signs; regenerate after any change.
analytics-m7-manifest:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack m7 079 --write-report ../../docs/execution/enterprise-analytics/reports

# M7-H4 cost-unit calibration mechanism checks (fakes only; not a warehouse calibration; nothing is applied by default).
analytics-cost-calibration:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack calibration --write-report ../../docs/execution/enterprise-analytics/reports

# M4 golden suite (fakes only); regenerates the report against the user-approved M4 thresholds.
analytics-golden:
	cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack golden --write-report ../../docs/execution/enterprise-analytics/reports

test-analytics:
	cd services/analytics-api && PYTHONPATH=.:../.. pytest

seed-olist:
	python3 scripts/seed_olist.py

# Generic dataset loader — works with any CSV dataset
# Usage:
#   make seed-dataset NAME=olist PATH=data/olist/
#   make seed-dataset NAME=sales KAGGLE=username/sales-data
#   make seed-dataset NAME=hr PATH=data/hr/ PREFIX=hr_
seed-dataset:
	@if [ -z "$(NAME)" ]; then \
		echo "Usage:"; \
		echo "  make seed-dataset NAME=olist PATH=data/olist/"; \
		echo "  make seed-dataset NAME=sales KAGGLE=user/dataset"; \
		echo "  make seed-dataset NAME=hr PATH=data/hr/ PREFIX=hr_"; \
		exit 1; \
	fi
	@ARGS="--name $(NAME)"; \
	if [ -n "$(KAGGLE)" ]; then ARGS="$$ARGS --kaggle $(KAGGLE)"; fi; \
	if [ -n "$(PREFIX)" ]; then ARGS="$$ARGS --prefix $(PREFIX)"; fi; \
	if [ -n "$(FORCE)" ]; then ARGS="$$ARGS --force"; fi; \
	if [ -n "$(PATH)" ]; then python3 scripts/seed_dataset.py $(PATH) $$ARGS; \
	else python3 scripts/seed_dataset.py $$ARGS; fi

# Plan the repository settings stack (auto-merge, branch cleanup, CI gate ruleset). APPLY=1 applies it.
bootstrap-github-repo:
	@APPLY=$(APPLY) ./scripts/bootstrap_github_repo.sh

# Build and deploy the standalone analytics product to an existing Azure AKS cluster.
deploy-analytics-azure:
	./scripts/deploy_azure_analytics.sh
