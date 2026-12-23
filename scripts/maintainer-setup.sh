#!/bin/sh
# Explicit opt-in maintainer setup: configures repo-local Git identity, SSH commit signing,
# and .githooks activation. Normal users running scripts/setup.sh never invoke this script.
set -eu

target="."
signing_key="${HOME}/.ssh/id_ed25519_personal_signing.pub"
allowed_signers="${HOME}/.config/git/allowed_signers"
enable_sign=1

while [ $# -gt 0 ]; do
  case "$1" in
    --signing-key)
      [ $# -ge 2 ] || {
        printf '%s\n' "FAIL: --signing-key requires a file path. Fix: pass '--signing-key /path/to/key.pub'."
        exit 1
      }
      signing_key=$2
      shift 2
      ;;
    --allowed-signers)
      [ $# -ge 2 ] || {
        printf '%s\n' "FAIL: --allowed-signers requires a file path. Fix: pass '--allowed-signers /path/to/allowed_signers'."
        exit 1
      }
      allowed_signers=$2
      shift 2
      ;;
    --no-sign)
      enable_sign=0
      shift
      ;;
    -h|--help)
      printf '%s\n' "Usage: scripts/maintainer-setup.sh [target-repo] [--signing-key PATH] [--allowed-signers PATH] [--no-sign]"
      exit 0
      ;;
    -*)
      printf '%s\n' "FAIL: unknown option '$1'. Fix: run 'scripts/maintainer-setup.sh --help' for supported flags."
      exit 1
      ;;
    *)
      target=$1
      shift
      ;;
  esac
done

if ! root=$(git -C "$target" rev-parse --show-toplevel 2>/dev/null); then
  printf '%s\n' "FAIL: '$target' is not inside a Git repository. Fix: pass the path to an initialized Git checkout."
  exit 1
fi

if [ ! -d "$root/.githooks" ]; then
  printf '%s\n' "FAIL: '$root/.githooks' is missing. Fix: run 'scripts/install-guardrails.sh $root' before 'scripts/maintainer-setup.sh'."
  exit 1
fi

current_hooks=$(git -C "$root" config --local --get core.hooksPath 2>/dev/null || true)
inherited_hooks=$(git -C "$root" config --global --get core.hooksPath 2>/dev/null || true)
chained_hooks=$(git -C "$root" config --local --get fieldkit.chainedHooksPath 2>/dev/null || true)

if [ -n "$current_hooks" ] && [ "$current_hooks" != ".githooks" ] && [ "$current_hooks" != "$inherited_hooks" ]; then
  printf '%s\n' "FAIL: existing local core.hooksPath '$current_hooks' would be overwritten. Fix: integrate or unset local core.hooksPath first."
  exit 1
fi

if [ -z "$current_hooks" ]; then
  default_hooks=$(git -C "$root" rev-parse --git-path hooks)
  case "$default_hooks" in
    /*) ;;
    *) default_hooks="$root/$default_hooks" ;;
  esac
  for hook_name in pre-commit commit-msg pre-push; do
    if [ -e "$default_hooks/$hook_name" ]; then
      printf '%s\n' "FAIL: legacy hook '$default_hooks/$hook_name' exists. Fix: move it into a chained hook directory before enabling .githooks."
      exit 1
    fi
  done
fi

if [ "$enable_sign" -eq 1 ]; then
  if [ ! -f "$signing_key" ]; then
    printf '%s\n' "FAIL: SSH signing public key '$signing_key' was not found. Fix: pass '--signing-key PATH', provision the key, or pass '--no-sign' for unsigned local test sandboxes."
    exit 1
  fi
  if [ ! -f "$allowed_signers" ]; then
    printf '%s\n' "FAIL: allowed signers file '$allowed_signers' was not found. Fix: create '$allowed_signers' or pass '--allowed-signers PATH'."
    exit 1
  fi
fi

if [ -z "$chained_hooks" ] && [ -n "$inherited_hooks" ] && [ "$inherited_hooks" != ".githooks" ]; then
  resolved_chain=$(python3 -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).expanduser().resolve())' "$inherited_hooks")
  resolved_githooks=$(python3 -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).resolve())' "$root/.githooks")
  if [ "$resolved_chain" = "$resolved_githooks" ]; then
    printf '%s\n' "FAIL: global core.hooksPath already points to '$root/.githooks'. Fix: point global core.hooksPath to your fleet hooks directory instead."
    exit 1
  fi
  git -C "$root" config --local fieldkit.chainedHooksPath "$resolved_chain"
fi

git -C "$root" config --local user.name "pb-commits-it"
git -C "$root" config --local user.email "288492227+pb-commits-it@users.noreply.github.com"
git -C "$root" config --local core.hooksPath ".githooks"

if [ "$enable_sign" -eq 1 ]; then
  git -C "$root" config --local gpg.format "ssh"
  git -C "$root" config --local user.signingkey "$signing_key"
  git -C "$root" config --local gpg.ssh.allowedSignersFile "$allowed_signers"
  git -C "$root" config --local commit.gpgsign "true"
fi

printf '%s\n' PASS
