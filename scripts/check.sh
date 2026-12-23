#!/usr/bin/env bash
# Runs every check required before a push (same as CI).
#
#   scripts/check.sh              # backend + frontend
#   scripts/check.sh backend      # only one side
#
# Backend tools are taken from the active Python environment; if they are missing the
# checks run inside the backend Docker image with the working tree mounted.
# Set TEST_DATABASE_URL to also run the PostgreSQL integration tests (-m db).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

backend() {
  local cmd="ruff check . && ruff format --check . && mypy app && pytest -q"
  if command -v ruff >/dev/null && command -v mypy >/dev/null && command -v pytest >/dev/null; then
    step "backend (local environment)"
    (cd "$ROOT/backend" && bash -c "$cmd")
  elif command -v docker >/dev/null; then
    step "backend (docker)"
    # Mount the working tree over the image sources (pwd -W gives a Windows path in Git Bash).
    local src
    src="$(cd "$ROOT/backend" && (pwd -W 2>/dev/null || pwd))"
    (cd "$ROOT" && MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps -v "$src:/srv" backend sh -c "$cmd")
  else
    echo "backend: install the dev dependencies (pip install -e 'backend[dev]') or Docker" >&2
    return 1
  fi
}

frontend() {
  step "frontend"
  cd "$ROOT/frontend"
  [ -d node_modules ] || npm ci
  npm run lint
  npm run typecheck
  npm test
  npm run build
}

[ "$#" -gt 0 ] || set -- backend frontend
for target in "$@"; do
  case "$target" in
    backend) backend ;;
    frontend) (frontend) ;;
    *) echo "unknown target: $target (use backend or frontend)" >&2; exit 2 ;;
  esac
done
step "all checks passed"
