.PHONY: run dev lint format migrate migrate-status migrate-sql migrate-rollback genkey worker docker-up docker-down docker-logs monitoring deploy rollback

LIQUIBASE = docker compose run --rm liquibase
count ?= 1

run:
	uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --reload

dev:
	docker compose up -d postgres redis minio
	$(LIQUIBASE) update
	uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --reload

lint:
	ruff check app/
	mypy app/

format:
	ruff format app/
	ruff check --fix app/

migrate:
	$(LIQUIBASE) update

migrate-status:
	$(LIQUIBASE) status --verbose

migrate-sql:
	$(LIQUIBASE) update-sql

migrate-rollback:
	$(LIQUIBASE) rollback-count --count=$(count)

genkey:
	python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

worker:
	arq app.background_jobs.worker_settings.WorkerSettings

docker-up:
	docker compose up -d --build

docker-down:
	docker compose down

docker-logs:
	docker compose logs -f app

monitoring:
	docker compose --profile monitoring up -d prometheus

# make deploy IMAGE=registry/gateway:<tag>
# Migrates first, then rolls out. A rollout that never becomes ready is undone.
deploy:
	@test -n "$(IMAGE)" || (echo "Usage: make deploy IMAGE=registry/gateway:tag" && exit 1)
	kubectl delete job gateway-migration --ignore-not-found
	kubectl kustomize deploy/kubernetes/migration | sed 's|image: gateway-image$$|image: $(IMAGE)|' | kubectl apply -f -
	kubectl wait --for=condition=complete --timeout=600s job/gateway-migration
	kubectl kustomize deploy/kubernetes/app | sed 's|image: gateway-image$$|image: $(IMAGE)|' | kubectl apply -f -
	kubectl rollout status deployment/gateway-api --timeout=300s && kubectl rollout status deployment/gateway-worker --timeout=300s || ($(MAKE) rollback && exit 1)

rollback:
	kubectl rollout undo deployment/gateway-api
	kubectl rollout undo deployment/gateway-worker
