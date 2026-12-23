#!/usr/bin/env python3
"""Fail-closed workflow policy for JSON-formatted YAML and local composite actions."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

HOSTED = {
    "ubuntu-22.04",
    "ubuntu-24.04",
    "ubuntu-latest",
    "windows-2022",
    "windows-2025",
    "windows-latest",
    "macos-14",
    "macos-15",
    "macos-latest",
}
PIN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")


def check_with_reason(root: Path) -> tuple[bool, str]:
    root = root.resolve()
    paths = sorted((root / ".github/workflows").glob("*.y*ml"))
    if not paths:
        return (
            False,
            "no workflow files found under .github/workflows. "
            "Fix: run 'python3 scripts/scaffold_ci.py <profile> .' to install workflow templates.",
        )
    visited: set[Path] = set()
    active: set[Path] = set()

    def inspect(path: Path, workflow: bool = True) -> None:
        absolute = path.absolute()
        if any(
            part.is_symlink() for part in [absolute, *absolute.parents] if part.is_relative_to(root)
        ):
            raise ValueError(
                f"{path}: symlink in workflow path. Fix: replace workflow symlinks with ordinary files."
            )
        path = path.resolve()
        if not path.is_relative_to(root.resolve()) or path in active:
            raise ValueError(
                f"{path}: invalid or recursive workflow reference. "
                "Fix: reference only non-recursive paths inside the repository."
            )
        if path in visited:
            return
        active.add(path)
        visited.add(path)
        text = path.read_text()

        # JSON is a YAML subset. Refuse ambiguous YAML tags/merges and unknown parser behavior.
        def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
            result: dict[str, object] = {}
            for key, value in items:
                if key in result:
                    raise ValueError(f"{path}: duplicate key {key!r}")
                result[key] = value
            return result

        document = json.loads(text, object_pairs_hook=pairs)
        if not isinstance(document, dict):
            raise ValueError(f"{path}: workflow root must be a JSON object")
        if "secrets" in text.casefold() or "pull_request_target" in text:
            raise ValueError(
                f"{path}: unsafe credential or pull_request_target trigger. "
                "Fix: remove secrets references and use pull_request with read-only permissions."
            )
        if workflow:
            if document.get("permissions") != {"contents": "read"}:
                raise ValueError(
                    f"{path}: missing minimal permissions. "
                    'Fix: set top-level permissions to {"contents": "read"}.'
                )
            triggers = document.get("on")
            if not isinstance(triggers, (dict, list)) or not triggers:
                raise ValueError(f"{path}: missing explicit workflow trigger events")
            if set(triggers) - {"push", "pull_request", "workflow_dispatch", "workflow_call"}:
                raise ValueError(f"{path}: unreviewed workflow trigger event")
            jobs = document.get("jobs")
            if not isinstance(jobs, dict) or not jobs:
                raise ValueError(f"{path}: workflow defines no jobs")
            for job_name, job in jobs.items():
                if not isinstance(job, dict):
                    raise ValueError(f"{path}: job {job_name!r} must be an object")
                if "uses" not in job and job.get("runs-on") not in HOSTED:
                    raise ValueError(
                        f"{path}: job {job_name!r} runner is not an allowed GitHub-hosted label. "
                        f"Fix: use one of {sorted(HOSTED)}."
                    )
                if "permissions" in job and job["permissions"] != {"contents": "read"}:
                    raise ValueError(f"{path}: job {job_name!r} escalates permissions")

        def walk(value: object) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    if key == "uses":
                        if not isinstance(child, str):
                            raise ValueError(f"{path}: 'uses' must be a string")
                        if child.startswith("./"):
                            target = root / child[2:]
                            if target.is_dir():
                                candidates = [target / "action.yml", target / "action.yaml"]
                                target = next((p for p in candidates if p.exists()), candidates[0])
                                inspect(target, False)
                            else:
                                inspect(target)
                        elif not PIN.fullmatch(child):
                            raise ValueError(
                                f"{path}: unpinned action {child!r}. "
                                "Fix: pin every external action to a full 40-character commit SHA."
                            )
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(document)
        active.remove(path)

    try:
        for path in paths:
            inspect(path)
        return True, ""
    except (OSError, ValueError, TypeError) as error:
        msg = str(error)
        if "Fix:" not in msg:
            msg = (
                f"{msg}. Fix: format workflow files as strict JSON-subset YAML "
                "matching templates/ci/."
            )
        return False, msg


def check(root: Path) -> bool:
    ok, _ = check_with_reason(root)
    return ok


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", nargs="?", type=Path, default=Path("."))
    args = parser.parse_args()
    ok, reason = check_with_reason(args.root)
    print("PASS" if ok else f"FAIL: {reason}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
