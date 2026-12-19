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


def check(root: Path) -> bool:
    root = root.resolve()
    paths = sorted((root / ".github/workflows").glob("*.y*ml"))
    if not paths:
        return False
    visited: set[Path] = set()
    active: set[Path] = set()

    def inspect(path: Path, workflow: bool = True) -> None:
        absolute = path.absolute()
        if any(
            part.is_symlink() for part in [absolute, *absolute.parents] if part.is_relative_to(root)
        ):
            raise ValueError("symlink in workflow path")
        path = path.resolve()
        if not path.is_relative_to(root.resolve()) or path in active:
            raise ValueError("invalid or recursive workflow reference")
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
                    raise ValueError("duplicate key")
                result[key] = value
            return result

        document = json.loads(text, object_pairs_hook=pairs)
        if not isinstance(document, dict):
            raise ValueError("invalid workflow")
        if "secrets" in text.casefold() or "pull_request_target" in text:
            raise ValueError("unsafe credential or trigger")
        if workflow:
            if document.get("permissions") != {"contents": "read"}:
                raise ValueError("missing minimal permissions")
            triggers = document.get("on")
            if not isinstance(triggers, (dict, list)) or not triggers:
                raise ValueError("missing explicit events")
            if set(triggers) - {"push", "pull_request", "workflow_dispatch", "workflow_call"}:
                raise ValueError("unreviewed event")
            jobs = document.get("jobs")
            if not isinstance(jobs, dict) or not jobs:
                raise ValueError("missing jobs")
            for job in jobs.values():
                if "uses" not in job and job.get("runs-on") not in HOSTED:
                    raise ValueError("runner is not an allowed hosted label")
                if "permissions" in job and job["permissions"] != {"contents": "read"}:
                    raise ValueError("unreviewed permission escalation")

        def walk(value: object) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    if key == "uses":
                        if not isinstance(child, str):
                            raise ValueError("invalid action")
                        if child.startswith("./"):
                            target = root / child[2:]
                            if target.is_dir():
                                candidates = [target / "action.yml", target / "action.yaml"]
                                target = next((p for p in candidates if p.exists()), candidates[0])
                                inspect(target, False)
                            else:
                                inspect(target)
                        elif not PIN.fullmatch(child):
                            raise ValueError("unpinned action")
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(document)
        active.remove(path)

    try:
        for path in paths:
            inspect(path)
        return True
    except (OSError, ValueError, TypeError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", nargs="?", type=Path, default=Path("."))
    args = parser.parse_args()
    ok = check(args.root)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
