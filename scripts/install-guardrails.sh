#!/bin/sh
set -eu
kit=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec python3 "$kit/scripts/install_guardrails.py" "$kit" "$@"
