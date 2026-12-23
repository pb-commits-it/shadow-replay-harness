#!/bin/sh
set -eu
cd "$(dirname -- "$0")/.."

if ! command -v uv >/dev/null 2>&1; then
  printf '%s\n' "FAIL: uv was not found on PATH. Fix: install uv (>=0.9.26,<0.11.0), e.g. 'curl -LsSf https://astral.sh/uv/install.sh | sh'."
  exit 1
fi

uv_ver=$(uv --version | cut -d ' ' -f 2)
if ! python3 -c '
import sys
raw = sys.argv[1].split("-", 1)[0].split("+", 1)[0]
parts = [int(p) for p in raw.split(".")[:3]]
while len(parts) < 3:
    parts.append(0)
t = tuple(parts[:3])
sys.exit(0 if (0, 9, 26) <= t < (0, 11, 0) else 1)
' "$uv_ver" 2>/dev/null; then
  printf '%s\n' "FAIL: uv $uv_ver is outside the tested range >=0.9.26,<0.11.0. Fix: install a supported uv version, e.g. 'pipx install \"uv>=0.9.26,<0.11.0\"'."
  exit 1
fi

interpreter=python3
if [ -x .venv/bin/python ]; then interpreter=.venv/bin/python; fi
if [ ! -x .toolchain/guardrails/bin/python ]; then
  uv venv --python "$interpreter" .toolchain/guardrails
fi
uv pip sync --python .toolchain/guardrails/bin/python --require-hashes toolchain/font-requirements.txt
printf '%s\n' PASS
