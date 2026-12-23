"""Tests for Slice 1 repository skeleton, installed kit pins, workflows, and canonical JSON."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

import pytest

from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    canonical_json_line,
    canonical_sha256,
    parse_strict_json,
)
from shadow_replay.kit_pin import (
    FIELD_KIT_COMMIT,
    INSTALLED_KIT_SHA256,
    verify_installed_kit_files,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_installed_kit_files_match_pinned_digests() -> None:
    assert FIELD_KIT_COMMIT == "4c93048830f04846f525746f1b6e765e60431bca"
    checked = verify_installed_kit_files(REPO_ROOT)
    assert checked == INSTALLED_KIT_SHA256


def test_field_kit_dependency_locked_to_pinned_commit() -> None:
    lock_text = (REPO_ROOT / "uv.lock").read_text(encoding="utf-8")
    assert FIELD_KIT_COMMIT in lock_text
    policy_bytes = (
        resources.files("fieldkit").joinpath("policies/support-policy.v1.json").read_bytes()
    )
    policy = parse_strict_json(policy_bytes)
    assert canonical_sha256(policy) == (
        "26c4399f7ccf2b47cc7e509ffcc37d9e20f37888f7af7b194c0b23a68373f195"
    )


def test_installed_kit_verifier_fails_closed_on_edit_or_removal(tmp_path: Path) -> None:
    sample_rel = "scripts/guardrails.py"
    target = tmp_path / sample_rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / sample_rel, target)

    subset = {sample_rel: INSTALLED_KIT_SHA256[sample_rel]}
    assert verify_installed_kit_files(tmp_path, expected_digests=subset) == subset

    target.write_bytes(target.read_bytes() + b"\n")
    with pytest.raises(ArtifactError, match="digest mismatch"):
        verify_installed_kit_files(tmp_path, expected_digests=subset)

    target.unlink()
    with pytest.raises(ArtifactError, match="missing or non-ordinary"):
        verify_installed_kit_files(tmp_path, expected_digests=subset)


def test_workflow_policy_and_clean_clone_job() -> None:
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/check_workflows.py")],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "PASS"

    ci_doc = json.loads((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    required_jobs = {
        "policy",
        "attribution-identity",
        "secret-scan",
        "security",
        "lint",
        "types",
        "tests",
        "build",
        "clean-clone",
    }
    assert required_jobs.issubset(set(ci_doc["jobs"]))
    assert "clean-clone" in ci_doc["jobs"]["tests"]["needs"]


def test_canonical_json_sorts_keys_and_rejects_invalid_inputs() -> None:
    payload_a = {"b": [1, 2], "a": {"z": True, "m": "Cotter & Key"}}
    payload_b = {"a": {"m": "Cotter & Key", "z": True}, "b": [1, 2]}
    assert canonical_bytes(payload_a) == canonical_bytes(payload_b)
    assert canonical_sha256(payload_a) == canonical_sha256(payload_b)
    assert canonical_json_line(payload_a).endswith(b"\n")
    assert parse_strict_json(canonical_bytes(payload_a)) == payload_a

    with pytest.raises(ArtifactError, match="duplicate JSON key"):
        parse_strict_json('{"a": 1, "a": 2}')

    with pytest.raises(ArtifactError, match="non-finite JSON constant"):
        parse_strict_json('{"x": NaN}')

    with pytest.raises(ArtifactError, match="non-finite float"):
        canonical_bytes({"x": float("inf")})
