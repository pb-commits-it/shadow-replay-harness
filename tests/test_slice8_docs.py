"""Slice 8 tests: README, architecture, and case-study honesty and hardware naming rules."""

from __future__ import annotations

import re
from pathlib import Path

from shadow_replay.canonical import parse_strict_json

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_docs_exist_and_carry_demo_honesty_and_exact_hardware_phrase() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    case_study = (REPO_ROOT / "docs/case-study-draft.md").read_text(encoding="utf-8")
    arch = (REPO_ROOT / "docs/architecture.md").read_text(encoding="utf-8")
    svg = (REPO_ROOT / "docs/architecture.svg").read_text(encoding="utf-8")

    for name, text in (
        ("README.md", readme),
        ("docs/case-study-draft.md", case_study),
        ("docs/architecture.md", arch),
    ):
        assert "Demo · fictional client" in text, f"{name} missing demo label"
        assert "Cotter & Key" in text, f"{name} missing fictional client name"
        assert "one 12 GB RTX 5070" in text, f"{name} missing exact hardware phrase"
        # Disallow capitalized "One 12 GB RTX 5070" or any other GPU model string
        assert "One 12 GB RTX 5070" not in text, f"{name} has non-canonical hardware casing"
        for match in re.finditer(r"rtx\s+\d+", text, flags=re.IGNORECASE):
            start = max(0, match.start() - 15)
            context = text[start : match.end()]
            assert "one 12 GB RTX 5070" in context, f"{name} names unexpected GPU: {context!r}"

    assert "one 12 GB RTX 5070" in svg
    assert "One 12 GB RTX 5070" not in svg

    latest = parse_strict_json((REPO_ROOT / "bundles/latest.json").read_text(encoding="utf-8"))
    assert latest["recorded_runs_present"] is False
    walkthrough_sha = latest["walkthrough"]["manifest_sha256"]
    assert walkthrough_sha in readme

    # Pre-replay honesty check on README and case-study draft:
    # "measured" may only appear inside "to be measured"
    for name, text in (("README.md", readme), ("docs/case-study-draft.md", case_study)):
        assert "to be measured" in text
        stripped_measured = text.lower().replace("to be measured", "")
        assert re.search(r"\bmeasured\b", stripped_measured) is None, (
            f"{name} uses 'measured' outside 'to be measured' before GPU replay"
        )
        stripped_recorded = (
            text.lower()
            .replace("field-kit recorded verify", "")
            .replace("field.recorded-run.v1", "")
            .replace("--recorded-at", "")
            .replace("--recorded", "")
        )
        assert re.search(r"\brecorded\b", stripped_recorded) is None, (
            f"{name} uses 'recorded' prematurely before GPU replay"
        )
