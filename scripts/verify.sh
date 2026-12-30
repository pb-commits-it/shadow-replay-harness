#!/bin/sh
set -eu
cd "$(dirname -- "$0")/.."
export UV_PYTHON_INSTALL_DIR="$(pwd)/.toolchain/python"
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
if [ -e .github ]; then
  printf '%s\n' "FAIL: .github/ directory is forbidden by no-Actions policy." >&2
  exit 1
fi
uv run --locked pytest
uv run --locked shadow-replay tickets --check
uv run --locked shadow-replay label --check
uv run --locked shadow-replay controls --check
uv run --locked shadow-replay commitments --check
uv run --locked shadow-replay verify
uv run --locked shadow-replay compare --check
if [ ! -d node_modules ]; then
  npm ci --include=dev --ignore-scripts --no-audit --no-fund
fi
npm run check
rm -rf dist web/public .build
uv build --no-sources
rm -rf dist
