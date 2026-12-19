#!/bin/sh
set -eu
export PATH="/Library/Frameworks/Python.framework/Versions/3.13/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$(dirname -- "$0")/.."
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
python3 scripts/check_workflows.py
uv run --locked pytest
uv run --locked shadow-replay tickets --check
uv run --locked shadow-replay label --check
uv run --locked shadow-replay controls --check
uv run --locked shadow-replay verify
uv run --locked shadow-replay compare --check
uv build --no-sources
rm -rf dist
