#!/usr/bin/env bash
set -euo pipefail
URL="${LAB_URL:-http://127.0.0.1:8080}"
TOKEN="${LAB_TOKEN:-local-lab-token}"
COMMAND="${1:-help}"
CASE="${2:-}"
case "$COMMAND" in
  list) curl --fail-with-body -sS "$URL/api/labs"; echo ;;
  on|off)
    if [[ -z "$CASE" ]];then echo 'Uso: scripts/lab.sh on|off nome_cenario' >&2; exit 2;fi
    curl --fail-with-body -sS -X POST -H "X-Lab-Token: $TOKEN" "$URL/api/labs/$CASE/$COMMAND";echo ;;
  *)
    echo 'Uso: scripts/lab.sh list | scripts/lab.sh on cenario | scripts/lab.sh off cenario'
    echo 'LAB_TOKEN=... LAB_URL=http://127.0.0.1:8080 scripts/lab.sh on payment_latency'
    ;;
esac
