"""Install or explicitly upgrade byte-identified kit files; preserve all unrelated hooks."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
from pathlib import Path

PATHS = [
    ".githooks/pre-commit",
    ".githooks/commit-msg",
    ".githooks/pre-push",
    "scripts/guardrails.py",
    "python/fieldkit/name_check.py",
    "python/fieldkit/local_checks.py",
    "python/fieldkit/binaries.py",
    "scripts/setup-guardrail-tools.sh",
    "toolchain/font-requirements.txt",
    "python/fieldkit/schemas/binaries.v1.json",
]


def git(root: Path, *args: str, optional: bool = False) -> bytes | None:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    if result.returncode:
        if optional:
            return None
        raise ValueError("kit commit or repository is unavailable")
    return result.stdout


def install(source: Path, target: Path, previous: str | None) -> None:
    root_output = git(target, "rev-parse", "--show-toplevel")
    assert root_output is not None
    target = Path(root_output.decode().strip()).resolve()
    current = git(target, "config", "--get", "core.hooksPath", optional=True)
    hook_path = current.decode().strip() if current else None
    inherited = git(target, "config", "--global", "--get", "core.hooksPath", optional=True)
    inherited_path = inherited.decode().strip() if inherited else None
    chained = git(target, "config", "--local", "--get", "fieldkit.chainedHooksPath", optional=True)
    if hook_path not in (None, ".githooks", inherited_path):
        raise ValueError("core.hooksPath: existing hook path needs explicit integration")
    if inherited_path == ".githooks":
        inherited_path = None
    if hook_path is None:
        default_output = git(target, "rev-parse", "--git-path", "hooks")
        assert default_output is not None
        default = Path(default_output.decode().strip())
        if not default.is_absolute():
            default = target / default
        for name in ["pre-commit", "commit-msg", "pre-push"]:
            if (default / name).exists():
                raise ValueError(f".git/hooks/{name}: legacy hook needs explicit integration")
    prior = None
    previous_owned: set[str] = set()
    current_sha = None
    if previous is not None:
        if not re.fullmatch(r"[0-9a-f]{7,40}", previous):
            raise ValueError("--upgrade-from: require a locally available kit commit SHA")
        prior_bytes = git(source, "rev-parse", "--verify", previous + "^{commit}")
        current_bytes = git(source, "rev-parse", "--verify", "HEAD^{commit}")
        assert prior_bytes is not None and current_bytes is not None
        prior, current_sha = prior_bytes.decode().strip(), current_bytes.decode().strip()
        installer_source = git(source, "show", f"{prior}:scripts/install_guardrails.py")
        assert installer_source is not None
        declarations = []
        for node in ast.walk(ast.parse(installer_source)):
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in {"paths", "PATHS"}
                for target in node.targets
            ):
                declarations.append(ast.literal_eval(node.value))
        if (
            len(declarations) != 1
            or not isinstance(declarations[0], list)
            or any(not isinstance(path, str) for path in declarations[0])
        ):
            raise ValueError("previous installer ownership cannot be established")
        previous_owned = set(declarations[0])
    replacements: list[tuple[str, bytes, bytes | None]] = []
    for relative in PATHS:
        old, new = source / relative, target / relative
        if any(part.is_symlink() for part in [new, *new.parents] if part.is_relative_to(target)):
            raise ValueError(f"{relative}: symlink requires explicit integration")
        content = old.read_bytes()
        before = new.read_bytes() if new.exists() else None
        if prior is not None:
            if git(source, "show", f"{current_sha}:{relative}", optional=True) != content:
                raise ValueError(f"{relative}: source must match the current committed kit")
            previous_content = git(source, "show", f"{prior}:{relative}", optional=True)
            if before is not None and (
                relative not in previous_owned
                or previous_content is None
                or before != previous_content
            ):
                raise ValueError(
                    f"{relative}: installed bytes do not match the previous kit commit"
                )
            if before is None and relative in previous_owned:
                raise ValueError(f"{relative}: previous installed file is missing")
        elif before is not None and before != content:
            raise ValueError(
                f"{relative}: existing file differs; explicit upgrade or integration required"
            )
        replacements.append((relative, content, before))
    baseline_path = target / ".field/setup-baseline.json"
    if baseline_path.is_symlink() or baseline_path.parent.is_symlink():
        raise ValueError("setup baseline cannot use a symlink")
    baseline_bytes = baseline_path.read_bytes() if baseline_path.exists() else None
    if baseline_bytes is not None:
        baseline_value = json.loads(baseline_bytes)
        if (
            not isinstance(baseline_value, dict)
            or set(baseline_value) != {"schema", "commit"}
            or baseline_value["schema"] != "field.setup-baseline.v1"
            or not isinstance(baseline_value["commit"], str)
            or not re.fullmatch(r"[0-9a-f]{40}", baseline_value["commit"])
        ):
            raise ValueError("invalid existing setup baseline")
    else:
        target_head = git(target, "rev-parse", "--verify", "HEAD", optional=True)
        baseline_bytes = (
            json.dumps(
                {
                    "schema": "field.setup-baseline.v1",
                    "commit": target_head.decode().strip() if target_head else "0" * 40,
                },
                indent=2,
            )
            + "\n"
        ).encode()
    resolved_chain = None
    if chained is None and inherited_path is not None:
        resolved_chain = str(Path(inherited_path).expanduser().resolve())
        if Path(resolved_chain) == (target / ".githooks").resolve():
            raise ValueError("chained hook path cannot point to installed hooks")
    # Preflight every file before writing any of them.
    for relative, content, before in replacements:
        path = target / relative
        if before != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            if prior is not None:
                print(
                    json.dumps(
                        {
                            "file": relative,
                            "from_commit": prior,
                            "to_commit": current_sha,
                            "before_sha256": hashlib.sha256(before).hexdigest()
                            if before is not None
                            else None,
                            "after_sha256": hashlib.sha256(content).hexdigest(),
                            "operation": "replace" if before is not None else "install",
                        }
                    )
                )
        if relative.startswith(".githooks/") or relative.endswith(".sh"):
            path.chmod(path.stat().st_mode | 0o111)
    if not baseline_path.exists():
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_bytes(baseline_bytes)
    if resolved_chain is not None:
        git(target, "config", "--local", "fieldkit.chainedHooksPath", resolved_chain)
    for key, value in [
        ("user.name", "pb-commits-it"),
        ("user.email", "288492227+pb-commits-it@users.noreply.github.com"),
        ("core.hooksPath", ".githooks"),
    ]:
        git(target, "config", "--local", key, value)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("target", nargs="?", type=Path, default=Path("."))
    parser.add_argument("--upgrade-from")
    args = parser.parse_args()
    try:
        install(args.source.resolve(), args.target.resolve(), args.upgrade_from)
        print("PASS")
        return 0
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError) as error:
        print(f"FAIL: {error}" if isinstance(error, ValueError) else "FAIL")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
