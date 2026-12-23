#!/bin/sh
set -eu
cd "$(dirname -- "$0")/.."

fail_setup() {
  printf 'FAIL: %s Fix: %s\n' "$1" "$2"
  exit 1
}

check_uv_range() {
  if ! command -v uv >/dev/null 2>&1; then
    fail_setup "uv was not found on PATH." "install uv (>=0.9.26,<0.11.0), e.g. 'curl -LsSf https://astral.sh/uv/install.sh | sh' or 'pipx install \"uv>=0.9.26,<0.11.0\"'."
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
    fail_setup "uv $uv_ver is outside the tested range >=0.9.26,<0.11.0." "install a supported uv version, e.g. 'pipx install \"uv>=0.9.26,<0.11.0\"' or 'uv self update 0.10.10'."
  fi
}

profile=${1:-fullstack}
case "$profile" in
  python|web-static|fullstack) ;;
  *) fail_setup "unknown setup profile '$profile' (expected python, web-static, or fullstack)." "run 'scripts/setup.sh fullstack' (or pass 'python' or 'web-static')." ;;
esac

if [ "$profile" != web-static ]; then
  check_uv_range
  version=${FIELD_PYTHON:-3.12.12}
  case "$version" in
    3.12.12) runtime_pin=toolchain/runtime.json ;;
    3.13.11) runtime_pin=toolchain/runtime-3.13.json ;;
    *) fail_setup "unsupported FIELD_PYTHON='$version' (supported: 3.12.12, 3.13.11)." "unset FIELD_PYTHON to use 3.12.12, or set FIELD_PYTHON=3.13.11." ;;
  esac
  host_platform="$(uname -s)-$(uname -m)"
  case "$host_platform" in
    Darwin-arm64) runtime=cpython-$version-darwin-aarch64-none ;;
    Linux-x86_64) runtime=cpython-$version-linux-x86_64-gnu ;;
    *) fail_setup "unsupported host platform '$host_platform' (supported: Darwin-arm64, Linux-x86_64)." "run setup on macOS arm64 or Linux x86_64 (or inside a Linux x86_64 container)." ;;
  esac
  uv python install --no-bin --install-dir .toolchain/python --python-downloads-json-url toolchain/python-downloads.json "$runtime"
  interpreter=$(pwd)/.toolchain/python/$(printf '%s' "$runtime" | sed 's/-darwin-/-macos-/')/bin/python3
  uv sync --locked --python "$interpreter"
  uv run --locked --python "$interpreter" python scripts/check_runtime.py --pin "$runtime_pin"
fi

if [ "$profile" != python ]; then
  expected_node="v$(tr -d ' \t\r\n' < .node-version)"
  if ! command -v node >/dev/null 2>&1; then
    fail_setup "node was not found on PATH (required: $expected_node from .node-version)." "install Node.js $expected_node (e.g. 'nvm install ${expected_node#v} && nvm use ${expected_node#v}' or 'fnm use ${expected_node#v}')."
  fi
  actual_node=$(node --version)
  if [ "$actual_node" != "$expected_node" ]; then
    fail_setup "node $actual_node does not match required $expected_node (.node-version)." "switch to Node.js ${expected_node#v} (e.g. 'nvm install ${expected_node#v} && nvm use ${expected_node#v}')."
  fi
  if ! command -v npm >/dev/null 2>&1; then
    fail_setup "npm was not found on PATH (required: 11.6.0)." "install Node.js ${expected_node#v} with npm 11.6.0 or run 'npm install -g npm@11.6.0'."
  fi
  actual_npm=$(npm --version)
  if [ "$actual_npm" != 11.6.0 ]; then
    fail_setup "npm $actual_npm does not match required 11.6.0." "run 'npm install -g npm@11.6.0' or switch to Node.js ${expected_node#v}."
  fi
  npm ci --include=dev --ignore-scripts --no-audit --no-fund
fi

if [ "$profile" != web-static ] || command -v uv >/dev/null 2>&1; then
  scripts/setup-guardrail-tools.sh
fi
python3 scripts/install_gitleaks.py
