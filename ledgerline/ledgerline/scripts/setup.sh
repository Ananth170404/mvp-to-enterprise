#!/usr/bin/env bash
# From a fresh clone to a running Ledgerline (guide Chapter 14). ./scripts/setup.sh [project-name]
set -euo pipefail
cd "$(dirname "$0")/.."
[ -n "${1:-}" ] && export COMPOSE_PROJECT_NAME="$1"
start=$(date +%s)
wait_for() { for _ in $(seq 1 $(( $2 / 3 ))); do curl -fsS "$1" >/dev/null 2>&1 && return 0; sleep 3; done; echo "$1 did not answer within $2 s; last log lines:"; docker compose logs --tail 40 "$3"; exit 1; }
docker info >/dev/null || { echo "Docker isn't running."; exit 1; }
[ -f .env ] || { cp .env.example .env; echo "created .env from .env.example"; }
docker compose up -d --build
wait_for http://localhost:8007/readyz 300 api
wait_for http://localhost:8180/realms/ledgerline/.well-known/openid-configuration 420 keycloak
curl -fsS http://localhost:8007/login | grep -q "Work email" || { echo "The sign-in page doesn't look right."; exit 1; }
[ -d data/generated ] || docker compose run --rm --no-deps api python -m scripts.generate_invoices --count 10
echo "Ledgerline is running after $(( $(date +%s) - start )) s: http://localhost:8007/login"
