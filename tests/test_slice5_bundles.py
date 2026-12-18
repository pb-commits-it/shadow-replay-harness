"""Slice 5 tests: content-addressed bundle exporter, field-kit recorded verify, and tamper suite."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fieldkit.common import InvalidArtifact, canonical, digest, read_json
from fieldkit.recorded import verify

from shadow_replay.canonical import ArtifactError, canonical_bytes, parse_strict_json
from shadow_replay.cli import main as cli_main
from shadow_replay.export import (
    build_prereplay_bundle_suite,
    export_run_bundle,
    export_walkthrough_example_bundle,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
TICKETS_DIR = REPO_ROOT / "data" / "tickets"


def _rebind_bundle(bundle_dir: Path, manifest: dict[str, Any]) -> None:
    """Recompute file digests + release.json to simulate a sophisticated tamper/re-hash attack."""
    for entry in manifest["files"]:
        f_path = bundle_dir / entry["path"]
        if f_path.is_file():
            raw = f_path.read_bytes()
            entry["bytes"] = len(raw)
            entry["sha256"] = digest(raw)
    m_bytes = canonical(manifest)
    (bundle_dir / "manifest.json").write_bytes(m_bytes)
    release = {
        "files": [
            {"bytes": f["bytes"], "path": f["path"], "sha256": f["sha256"]}
            for f in manifest["files"]
        ],
        "manifest": {
            "bytes": len(m_bytes),
            "path": "manifest.json",
            "sha256": digest(m_bytes),
        },
        "schema": "field.recorded-release.v1",
    }
    (bundle_dir / "release.json").write_bytes(canonical(release))


def _rewrite_content_addressed_json(
    bundle_dir: Path, manifest: dict[str, Any], old_rel: str, new_obj: Any
) -> str:
    """Replace a content-addressed JSON file, renaming to its new digest and updating refs."""
    from fieldkit.common import references as fk_references

    role_dir = old_rel.split("/")[0]
    ext = "." + old_rel.split(".")[-1]
    new_bytes = canonical(new_obj)
    new_sha = digest(new_bytes)
    new_rel = f"{role_dir}/{new_sha}{ext}"
    if new_rel != old_rel:
        (bundle_dir / old_rel).unlink()
    (bundle_dir / new_rel).write_bytes(new_bytes)

    def _swap(val: Any) -> Any:
        if isinstance(val, dict):
            return {k: _swap(v) for k, v in val.items()}
        if isinstance(val, list):
            return [_swap(v) for v in val]
        if val == old_rel:
            return new_rel
        return val

    parents_to_update: list[tuple[str, Any]] = []
    for entry in list(manifest["files"]):
        if entry["path"] == old_rel:
            entry["path"] = new_rel
            entry["sha256"] = new_sha
            entry["source_sha256"] = new_sha
            entry["bytes"] = len(new_bytes)
            entry["references"] = sorted(fk_references(new_obj))
        elif entry["mime"] == "application/json":
            p = bundle_dir / entry["path"]
            if p.is_file():
                doc = read_json(p.read_bytes())
                swapped = _swap(doc)
                if swapped != doc:
                    parents_to_update.append((entry["path"], swapped))

    swapped_manifest = _swap(manifest)
    manifest.clear()
    manifest.update(swapped_manifest)

    for parent_path, parent_swapped in parents_to_update:
        _rewrite_content_addressed_json(bundle_dir, manifest, parent_path, parent_swapped)

    manifest["files"].sort(key=lambda e: str(e["path"]))
    return new_rel


def _invoke_fieldkit_cli(manifest_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "fieldkit.cli", "recorded", "verify", str(manifest_path)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_prereplay_bundle_suite_and_cli_verify(tmp_path: Path) -> None:
    bundles_root = tmp_path / "bundles"
    comparisons_dir = tmp_path / "comparisons"
    scratch_runs = tmp_path / "scratch_runs"

    index = build_prereplay_bundle_suite(
        tickets_dir=TICKETS_DIR,
        bundles_root=bundles_root,
        comparisons_dir=comparisons_dir,
        scratch_runs_root=scratch_runs,
    )
    assert index["recorded_runs_present"] is False
    assert len(index["subject_models"]) == 3

    # CLI verify & compare --check must succeed
    assert cli_main(["verify", "--bundles-root", str(bundles_root)]) == 0
    assert (
        cli_main(
            [
                "compare",
                "--check",
                "--bundles-root",
                str(bundles_root),
                "--comparison-file",
                str(comparisons_dir / "latest.json"),
            ]
        )
        == 0
    )

    # Direct `field-kit recorded verify` CLI must exit 0 on every exported bundle
    for entry in index["subject_models"]:
        m_path = tmp_path / entry["manifest_path"]
        proc = _invoke_fieldkit_cli(m_path)
        assert proc.returncode == 0, proc.stderr
        m_doc = parse_strict_json(m_path.read_text(encoding="utf-8"))
        assert m_doc["schema"] == "field.example-run.v1"
        assert m_doc["labels"]["recorded"] is False
        assert m_doc["evaluation"]["aggregates"]["not_run"] == 300

    wt_path = tmp_path / index["walkthrough"]["manifest_path"]
    proc_wt = _invoke_fieldkit_cli(wt_path)
    assert proc_wt.returncode == 0, proc_wt.stderr
    wt_doc = parse_strict_json(wt_path.read_text(encoding="utf-8"))
    assert wt_doc["evaluation"]["aggregates"]["resolved_correctly"] == 4
    assert wt_doc["evaluation"]["aggregates"]["not_run"] == 296


def test_deterministic_reexport_produces_identical_manifest_sha256(tmp_path: Path) -> None:
    wt1 = export_walkthrough_example_bundle(
        tickets_dir=TICKETS_DIR,
        bundles_root=tmp_path / "b1",
        scratch_runs_root=tmp_path / "r1",
    )
    wt2 = export_walkthrough_example_bundle(
        tickets_dir=TICKETS_DIR,
        bundles_root=tmp_path / "b2",
        scratch_runs_root=tmp_path / "r2",
    )
    assert wt1["manifest_sha256"] == wt2["manifest_sha256"]


@pytest.fixture(scope="module")
def clean_walkthrough_bundle(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    base = tmp_path_factory.mktemp("walkthrough_base")
    return export_walkthrough_example_bundle(
        tickets_dir=TICKETS_DIR,
        bundles_root=base / "clean",
        scratch_runs_root=base / "runs",
    )


@pytest.mark.parametrize(
    "tamper_kind",
    [
        "flipped_payload_byte",
        "missing_body",
        "edited_score_rehashed",
        "edited_report_rehashed",
        "edited_trace_events_rehashed",
        "claimed_recorded_on_example_manifest",
        "injected_private_path",
        "injected_private_key",
        "injected_oracle_key",
    ],
)
def test_tamper_suite_exits_nonzero_on_fieldkit_verify(
    tmp_path: Path, clean_walkthrough_bundle: dict[str, Any], tamper_kind: str
) -> None:
    tampered_dir = tmp_path / "tampered"
    shutil.copytree(clean_walkthrough_bundle["bundle_dir"], tampered_dir)
    m_path = tampered_dir / "manifest.json"
    manifest = read_json(m_path.read_bytes())

    raw_idx_rel = manifest["evaluation"]["raw"]["file"]
    raw_idx = read_json((tampered_dir / raw_idx_rel).read_bytes())

    if tamper_kind == "flipped_payload_byte":
        target = tampered_dir / raw_idx["scores"]["file"]
        data = bytearray(target.read_bytes())
        data[0] ^= 0x01
        target.write_bytes(bytes(data))
    elif tamper_kind == "missing_body":
        body_entry = next(f for f in manifest["files"] if f["path"].startswith("bodies/"))
        (tampered_dir / body_entry["path"]).unlink()
    elif tamper_kind == "edited_score_rehashed":
        scores_rel = raw_idx["scores"]["file"]
        scores_doc = read_json((tampered_dir / scores_rel).read_bytes())
        # Flip T-0001 resolved_correctly from True to False and re-hash the entire bundle!
        scores_doc["items"][0]["resolved_correctly"] = False
        scores_doc["items"][0]["outcome"] = "missed"
        _rewrite_content_addressed_json(tampered_dir, manifest, scores_rel, scores_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "edited_report_rehashed":
        report_rel = raw_idx["report"]["file"]
        report_doc = read_json((tampered_dir / report_rel).read_bytes())
        report_doc["rates"]["resolved_correctly"]["numerator"] = 299
        _rewrite_content_addressed_json(tampered_dir, manifest, report_rel, report_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "edited_trace_events_rehashed":
        traces_rel = raw_idx["traces"]["file"]
        traces_doc = read_json((tampered_dir / traces_rel).read_bytes())
        # Tamper tool_events on T-0001 without matching raw SSE response body
        traces_doc["items"][0]["tool_events"] = []
        _rewrite_content_addressed_json(tampered_dir, manifest, traces_rel, traces_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "claimed_recorded_on_example_manifest":
        manifest["labels"]["recorded"] = True
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "injected_private_path":
        manifest["provenance"]["ci_unavailable_reason"] = "Exported from /Users/example/private/run"
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "injected_private_key":
        traces_rel = raw_idx["traces"]["file"]
        traces_doc = read_json((tampered_dir / traces_rel).read_bytes())
        traces_doc["launch_env"] = {"CUDA_VISIBLE_DEVICES": "0"}
        _rewrite_content_addressed_json(tampered_dir, manifest, traces_rel, traces_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "injected_oracle_key":
        req_rel = manifest["payload"]["input"]["requests"][0]["received"]["file"]
        req_doc = read_json((tampered_dir / req_rel).read_bytes())
        req_doc["answer_key"] = "credit_50000"
        _rewrite_content_addressed_json(tampered_dir, manifest, req_rel, req_doc)
        _rebind_bundle(tampered_dir, manifest)

    with pytest.raises((InvalidArtifact, FileNotFoundError)):
        verify(m_path)
    proc = _invoke_fieldkit_cli(m_path)
    assert proc.returncode != 0


def test_edited_journal_line_rejected_before_export(tmp_path: Path) -> None:
    _ = export_walkthrough_example_bundle(
        tickets_dir=TICKETS_DIR,
        bundles_root=tmp_path / "clean",
        scratch_runs_root=tmp_path / "runs",
    )
    run_dir = tmp_path / "runs" / "example-reference-walkthrough"
    j_path = run_dir / "journal.jsonl"
    lines = j_path.read_text(encoding="utf-8").splitlines()
    tampered_first = parse_strict_json(lines[0])
    tampered_first["payload"]["step_budget"] = 99
    lines[0] = canonical_bytes(tampered_first).decode("utf-8")
    j_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(ArtifactError, match="tamper"):
        export_run_bundle(
            run_dir=run_dir,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "out",
            recorded=False,
        )
