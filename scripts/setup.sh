#!/bin/sh
set -eu
cd "$(dirname -- "$0")/.."
profile=${1:-fullstack}
case "$profile" in python|web-static|fullstack) ;; *) echo FAIL; exit 1 ;; esac
if [ "$profile" != web-static ]; then
  [ "$(uv --version | cut -d ' ' -f 2)" = 0.9.26 ] || { echo FAIL; exit 1; }
  version=${FIELD_PYTHON:-3.12.12}
  case "$version" in 3.12.12) runtime_pin=toolchain/runtime.json ;; 3.13.11) runtime_pin=toolchain/runtime-3.13.json ;; *) echo FAIL; exit 1 ;; esac
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) runtime=cpython-$version-darwin-aarch64-none ;;
    Linux-x86_64) runtime=cpython-$version-linux-x86_64-gnu ;;
    *) echo FAIL; exit 1 ;;
  esac
  uv python install --no-bin --install-dir .toolchain/python --python-downloads-json-url toolchain/python-downloads.json "$runtime"
  interpreter=$(pwd)/.toolchain/python/$(printf '%s' "$runtime" | sed 's/-darwin-/-macos-/')/bin/python3
  uv sync --locked --python "$interpreter"
  uv run --locked --python "$interpreter" python scripts/check_runtime.py --pin "$runtime_pin"
fi
if [ "$profile" != python ]; then
  [ "$(node --version)" = "v$(cat .node-version)" ] || { echo FAIL; exit 1; }
  [ "$(npm --version)" = 11.6.0 ] || { echo FAIL; exit 1; }
  npm ci --ignore-scripts --no-audit --no-fund
fi
scripts/setup-guardrail-tools.sh
python3 scripts/install_gitleaks.py
scripts/install-guardrails.sh .
