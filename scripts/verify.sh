#!/bin/sh
set -eu
cd "$(dirname -- "$0")/.."
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
python3 scripts/check_workflows.py
uv run --locked pytest
uv build --no-sources
rm -rf dist
