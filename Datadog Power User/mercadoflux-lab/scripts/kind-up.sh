#!/usr/bin/env bash
# Build locally, import images into kind, apply manifests, wait for the SQL migration.
set -euo pipefail
cd "$(dirname "$0")/.."
NAME="${KIND_CLUSTER:-mercadoflux-lab}"
for bin in docker kind kubectl; do
  if ! command -v "$bin" >/dev/null; then echo "Ferramenta ausente: $bin" >&2; exit 2; fi
done
if ! kind get clusters | grep -Fxq "$NAME"; then
  kind create cluster --name "$NAME"
fi
CTX="kind-${NAME}"
docker compose build web catalog orders payment shipping worker
for svc in web catalog orders payment shipping worker; do
  kind load docker-image "mercadoflux/$svc:2.0" --name "$NAME"
done
kubectl --context "$CTX" delete job db-migrate -n mercadoflux --ignore-not-found >/dev/null 2>&1 || true
kubectl --context "$CTX" apply -k k8s/base
kubectl --context "$CTX" wait -n mercadoflux --for=condition=complete job/db-migrate --timeout=240s
for svc in web catalog orders payment shipping worker; do
  kubectl --context "$CTX" rollout status -n mercadoflux "deployment/$svc" --timeout=180s
done
echo "Loja: kubectl --context $CTX port-forward -n mercadoflux svc/web 8080:8000"
echo "Painel: http://localhost:8080/laboratorio"
