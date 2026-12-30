"""Slice 8 & post-replay docs tests: README, architecture, case-study, and bundle rate parity."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from shadow_replay.canonical import parse_strict_json, sha256_hex

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_docs_exist_and_carry_demo_honesty_and_recorded_bundle_parity() -> None:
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
        assert "One 12 GB RTX 5070" not in text, f"{name} has non-canonical hardware casing"
        for match in re.finditer(r"rtx\s+\d+", text, flags=re.IGNORECASE):
            start = max(0, match.start() - 15)
            context = text[start : match.end()]
            assert "one 12 GB RTX 5070" in context, f"{name} names unexpected GPU: {context!r}"

    assert "one 12 GB RTX 5070" in svg
    assert "One 12 GB RTX 5070" not in svg

    latest = parse_strict_json((REPO_ROOT / "bundles/latest.json").read_text(encoding="utf-8"))
    assert latest["recorded_runs_present"] is True
    assert latest["comparison"]["recorded"] is True

    comp_bytes = (REPO_ROOT / latest["comparison"]["path"]).read_bytes()
    assert sha256_hex(comp_bytes) == latest["comparison"]["sha256"]
    assert latest["comparison"]["sha256"] in readme

    walkthrough_sha = str(latest["walkthrough"]["manifest_sha256"])
    assert walkthrough_sha in readme
    assert walkthrough_sha in case_study

    # Post-replay docs must have zero stale "to be measured" or "not run yet" placeholders
    for name, text in (("README.md", readme), ("docs/case-study-draft.md", case_study)):
        assert "to be measured" not in text.lower(), f"{name} still contains 'to be measured'"
        assert "not run yet" not in text.lower(), f"{name} still contains 'not run yet'"

    # Verify all 3 recorded subject bundle SHA-256 digests and headline percentages appear in docs
    assert len(latest["subject_models"]) == 3
    for entry in latest["subject_models"]:
        assert entry["recorded"] is True
        assert entry["schema"] == "field.recorded-run.v1"
        m_sha = str(entry["manifest_sha256"])
        model_id = str(entry["model_id"])
        assert m_sha in readme, f"README.md missing recorded bundle SHA-256 for {model_id}"
        assert m_sha in case_study, (
            f"docs/case-study-draft.md missing recorded bundle SHA-256 for {model_id}"
        )

        bdir = REPO_ROOT / str(entry["bundle_dir"])
        manifest = parse_strict_json((bdir / "manifest.json").read_text(encoding="utf-8"))
        raw_idx = parse_strict_json(
            (bdir / str(manifest["evaluation"]["raw"]["file"])).read_text(encoding="utf-8")
        )
        report = parse_strict_json(
            (bdir / str(raw_idx["report"]["file"])).read_text(encoding="utf-8")
        )
        for rate_key in ("resolved_correctly", "handed_to_person", "wrong_action"):
            r_obj = report["rates"][rate_key]
            pct = f"{r_obj['rate'] * 100:.1f}%"
            frac = f"{r_obj['numerator']}/300"
            assert pct in readme, f"README.md missing {model_id} {rate_key} {pct}"
            assert frac in readme, f"README.md missing {model_id} {rate_key} {frac}"
            assert pct in case_study, (
                f"docs/case-study-draft.md missing {model_id} {rate_key} {pct}"
            )
            assert frac in case_study, (
                f"docs/case-study-draft.md missing {model_id} {rate_key} {frac}"
            )


def test_docs_and_svg_contain_zero_hosted_ci_claims() -> None:
    hosted_ci_re = re.compile(
        r"(?:\bin CI\b|/\s*CI\b|\bhosted CI\b|\bCI and anyone\b"
        r"|\brebuilt in CI\b|\bclean-clone\b.{0,12}\bCI\b|\bfail CI\b)",
        re.IGNORECASE,
    )
    targets = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "docs/architecture.md",
        REPO_ROOT / "docs/architecture.svg",
        REPO_ROOT / "docs/case-study-draft.md",
        *sorted((REPO_ROOT / "docs/adr").glob("*.md")),
    ]
    for path in targets:
        text = path.read_text(encoding="utf-8")
        matches = [m.group(0) for m in hosted_ci_re.finditer(text)]
        rel = path.relative_to(REPO_ROOT)
        assert not matches, f"{rel} contains hosted-CI phrasing: {matches!r}"

    svg_path = REPO_ROOT / "docs/architecture.svg"
    root = ET.parse(svg_path).getroot()
    assert root.attrib["viewBox"] == "0 0 1200 790"
    svg_text = svg_path.read_text(encoding="utf-8")
    assert "Replay pending" not in svg_text
    assert "Replay complete" in svg_text
