#!/usr/bin/env bash
set -euo pipefail
base=${1:-}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
versions=backend/migrations/versions

if [[ -n "$base" && ! "$base" =~ ^0+$ ]]; then
  if ! git diff --exit-code --name-status --no-renames --diff-filter=DMT "$base" HEAD -- "$versions"; then
    echo "::error::Existing migrations must stay unchanged. Restore the listed files and add a new revision."
    exit 1
  fi
  git archive "$base" "$versions" | tar -x -C "$tmp"
fi

cd backend
export DATABASE_URL="sqlite:///$tmp/upgrade.db"
export SQLITE_ENCRYPTION=false
python ../.github/scripts/check_migrations.py "$tmp"
