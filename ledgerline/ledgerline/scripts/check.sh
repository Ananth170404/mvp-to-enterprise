#!/usr/bin/env bash
# The checks CI runs, before you push (guide Chapter 14). ./scripts/check.sh [--quick]
set -uo pipefail
cd "$(dirname "$0")/.."
repo="$(cd .. && pwd)"
failed=()
echo "== build the dev image (the tests are baked into it)"; docker compose build -q api || { echo "FAILED: build"; exit 1; }
echo "== lint (ruff)";  docker compose run --rm --no-deps api ruff check . || failed+=(lint)
if [ "${1:-}" != "--quick" ]; then
  echo "== tests (pytest)"; docker compose run --rm --no-deps api python -m pytest -q || failed+=(tests)
fi
echo "== secrets (gitleaks)"
docker run --rm -v "$repo:/repo" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --redact || failed+=(secrets)
if [ ${#failed[@]} -gt 0 ]; then echo "FAILED: ${failed[*]}"; exit 1; fi
echo "All checks passed."
