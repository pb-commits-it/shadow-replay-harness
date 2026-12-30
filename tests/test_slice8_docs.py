"""Slice 8 & post-replay docs tests: README, architecture, case-study, and bundle rate parity."""

from __future__ import annotations

import json
import math
import re
import statistics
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


def test_docs_runtime_and_ttft_recompute_from_bundles_with_no_unbacked_vram() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    case_study = (REPO_ROOT / "docs/case-study-draft.md").read_text(encoding="utf-8")

    unbacked_patterns = (
        (r"\b\d[\d,]*\s*MiB\b", "unbacked MiB VRAM figure"),
        (r"\|\s*Peak VRAM\s*\|", "Peak VRAM table column"),
        (r"Fit\s*&\s*peak\s*VRAM", "Fit & peak VRAM column"),
        (r"\*\*Peak VRAM", "Peak VRAM bullet"),
        (r"fits\s*·", "'Fits ·' claim"),
        (r"fit(?:s)?\s+(?:100%\s+)?in\s+VRAM", "unbacked VRAM fit claim"),
        (r"zero\s+CPU\s+layer\s+offload", "unbacked CPU offload claim"),
        (r"(?:6,220,152,832|8,795,455,488|10,284,433,408)", "unbacked VRAM byte count"),
    )
    for doc_name, text in (("README.md", readme), ("docs/case-study-draft.md", case_study)):
        for pat, desc in unbacked_patterns:
            assert not re.search(pat, text, flags=re.IGNORECASE), (
                f"{doc_name} contains {desc} ({pat})"
            )

    latest = parse_strict_json((REPO_ROOT / "bundles/latest.json").read_text(encoding="utf-8"))
    readme_lines = readme.splitlines()
    case_lines = case_study.splitlines()

    step1_bullet = next(
        (line for line in case_lines if "Step 1 time to first token" in line),
        "",
    )
    assert step1_bullet, "docs/case-study-draft.md missing Step 1 time to first token bullet"
    trace_wall_bullet = next(
        (line for line in case_lines if "Ticket trace wall" in line),
        "",
    )
    assert trace_wall_bullet, "docs/case-study-draft.md missing Ticket trace wall bullet"

    all_request_counts: list[int] = []
    for entry in latest["subject_models"]:
        model_id = str(entry["model_id"])
        bdir = REPO_ROOT / str(entry["bundle_dir"])
        manifest = parse_strict_json((bdir / "manifest.json").read_text(encoding="utf-8"))
        raw_idx = parse_strict_json(
            (bdir / str(manifest["evaluation"]["raw"]["file"])).read_text(encoding="utf-8")
        )
        traces = parse_strict_json((bdir / str(raw_idx["traces"]["file"])).read_text("utf-8"))

        attempt = manifest["payload"]["timing"]["attempt"]
        wall_s = float(attempt["wall_seconds"]["value"])
        model_s = float(attempt["model_seconds"]["value"])
        engine_tokens = int(manifest["payload"]["tokens"]["engine"]["value"])
        weights_sha = str(manifest["payload"]["model_card"]["weights"][0]["sha256"])

        agg = manifest["evaluation"]["aggregates"]
        assert int(agg["denominator"]) == 300
        assert int(agg["not_run"]) == 0

        all_ttfts = sorted(
            float(req["ttft_ms"]["value"]) for req in manifest["payload"]["timing"]["requests"]
        )
        all_request_counts.append(len(all_ttfts))
        all_med = statistics.median(all_ttfts)
        all_p95 = all_ttfts[math.ceil(0.95 * len(all_ttfts)) - 1]

        step1_ttfts: list[float] = []
        trace_walls: list[float] = []
        completion_tokens = 0
        for item in traces["items"]:
            assert item.get("pause_events", []) == []
            steps = item["steps"]
            assert steps, f"missing steps for {model_id} {item['ticket_id']}"
            s0 = steps[0]
            step1_ttfts.append((int(s0["first_chunk_ns"]) - int(s0["received_ns"])) / 1e6)
            trace_walls.append((int(steps[-1]["delivered_ns"]) - int(s0["received_ns"])) / 1e9)
            for st in steps:
                sse_text = (bdir / str(st["response_body"]["file"])).read_text(encoding="utf-8")
                step_comp = 0
                for raw_line in sse_text.splitlines():
                    if raw_line.startswith("data: ") and raw_line != "data: [DONE]":
                        chunk = json.loads(raw_line[6:])
                        if isinstance(chunk, dict) and isinstance(chunk.get("usage"), dict):
                            comp = chunk["usage"].get("completion_tokens")
                            if comp is not None:
                                step_comp = int(comp)
                completion_tokens += step_comp

        step1_ttfts.sort()
        trace_walls.sort()
        n = len(step1_ttfts)
        assert n == 300
        p95_idx = math.ceil(0.95 * n) - 1
        s1_med = statistics.median(step1_ttfts)
        s1_p95 = step1_ttfts[p95_idx]
        tw_med = statistics.median(trace_walls)
        tw_p95 = trace_walls[p95_idx]
        tw_max = trace_walls[-1]
        tok_s = completion_tokens / model_s

        # Verify README runtime table row matches every bundle-recomputed tuple
        runtime_row = next(
            (line for line in readme_lines if f"| `{model_id}` | `{weights_sha}` |" in line),
            "",
        )
        assert runtime_row, f"README.md missing runtime row for {model_id}"
        expected_wall = f"`{wall_s:,.1f}` / `{model_s:,.1f}`"
        expected_tw = f"`{tw_med:.2f}` / `{tw_p95:.2f}` / `{tw_max:.2f}`"
        expected_s1 = f"`{s1_med:.1f}` / `{s1_p95:.1f}`"
        expected_all = f"`{all_med:.1f}` / `{all_p95:.1f}`"
        expected_tok_s = f"`{tok_s:.1f}`"
        expected_eng_toks = f"`{engine_tokens:,}`"
        assert expected_wall in runtime_row, f"README wall/model mismatch for {model_id}"
        assert expected_tw in runtime_row, f"README trace wall mismatch for {model_id}"
        assert expected_s1 in runtime_row, f"README Step 1 TTFT mismatch for {model_id}"
        assert expected_all not in runtime_row, (
            f"README runtime row still labels all-request TTFT as Step 1 TTFT for {model_id}"
        )
        assert expected_tok_s in runtime_row, f"README throughput mismatch for {model_id}"
        assert expected_eng_toks in runtime_row, f"README engine tokens mismatch for {model_id}"

        # Verify case study runtime bullets match recomputed trace wall and Step 1 TTFT
        cs_tw = (
            f"`{model_id}` `{tw_med:.2f} s` / `{tw_p95:.2f} s` / `{tw_max:.2f} s` "
            f"(`{wall_s:,.1f} s` total wall, `{tok_s:.1f} tok/s`)"
        )
        assert cs_tw in trace_wall_bullet, f"case study trace wall mismatch for {model_id}"

        cs_s1 = f"`{model_id}` `{s1_med:.1f} ms` / `{s1_p95:.1f} ms`"
        step1_primary = step1_bullet.split("All-request TTFT", 1)[0]
        assert cs_s1 in step1_primary, f"case study Step 1 TTFT mismatch for {model_id}"
        assert f"`{all_med:.1f} ms` / `{all_p95:.1f} ms`" not in step1_primary, (
            f"case study Step 1 TTFT bullet cites all-request TTFT for {model_id}"
        )
        # Also verify the transparent all-request TTFT footnote numbers recompute from manifest
        assert f"`{all_med:.1f}` / `{all_p95:.1f} ms` (`{model_id}`)" in readme
        assert f"`{model_id}` `{all_med:.1f} ms` / `{all_p95:.1f} ms`" in step1_bullet

    expected_counts = (
        f"`n = {all_request_counts[0]:,}` / `{all_request_counts[1]:,}` / "
        f"`{all_request_counts[2]:,}`"
    )
    assert expected_counts in readme
    assert expected_counts in step1_bullet
