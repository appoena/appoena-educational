.PHONY: up down logs smoke load check datadog-build kind-build kind-load kind-apply kind-test kind-up

KIND_CLUSTER ?= mercadoflux-lab
APPS = web catalog orders payment shipping worker

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f web catalog orders payment shipping worker

smoke:
	python3 scripts/smoke_test.py

load:
	python3 scripts/load_test.py --total 20 --parallel 5

check:
	python3 scripts/validate_project.py

datadog-build:
	docker compose -f compose.yaml -f compose.datadog.yaml up -d --build

kind-build:
	docker compose build $(APPS)

kind-load:
	@for service in $(APPS); do kind load docker-image mercadoflux/$$service:2.0 --name $(KIND_CLUSTER); done

kind-apply:
	kubectl --context kind-$(KIND_CLUSTER) apply -k k8s/base
	kubectl --context kind-$(KIND_CLUSTER) -n mercadoflux wait --for=condition=complete job/db-migrate --timeout=240s

kind-test:
	kubectl --context kind-$(KIND_CLUSTER) -n mercadoflux get pods

kind-up:
	KIND_CLUSTER=$(KIND_CLUSTER) ./scripts/kind-up.sh
