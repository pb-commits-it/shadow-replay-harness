"""Check every commit in the event range, never only the pull request tip."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path


def main() -> int:
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        if "pull_request" in event:
            base, head = event["pull_request"]["base"]["sha"], event["pull_request"]["head"]["sha"]
        else:
            base, head = (
                event.get("before", "0" * 40),
                event.get("after", os.environ.get("GITHUB_SHA", "")),
            )
        if (
            not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in [base, head])
            or head == "0" * 40
        ):
            raise ValueError("invalid event range")
        if base != "0" * 40:
            merge_base = subprocess.run(
                ["git", "merge-base", base, head], check=True, capture_output=True, text=True
            ).stdout.strip()
            revision = f"{merge_base}..{head}"
        else:
            revision = head
        args = [sys.executable, str(Path(__file__).with_name("guardrails.py")), "history", revision]
        ref = os.environ.get("GITHUB_REF", event.get("ref", ""))
        if ref:
            if not re.fullmatch(r"refs/(heads|tags|pull)/[^\s]+", ref):
                raise ValueError("invalid event reference")
            args += ["--ref", ref]
            if ref.startswith("refs/tags/"):
                tag = subprocess.run(
                    ["git", "rev-parse", "--verify", ref],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                peeled = subprocess.run(
                    ["git", "rev-parse", "--verify", ref + "^{commit}"],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                event_commit = subprocess.run(
                    ["git", "rev-parse", "--verify", head + "^{commit}"],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                if peeled != event_commit:
                    raise ValueError("tag differs from event")
                args[3] = tag
        return subprocess.run(args).returncode
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        print("FAIL")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
