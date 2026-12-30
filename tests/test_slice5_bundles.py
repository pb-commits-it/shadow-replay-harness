"""Slice 5 tests: content-addressed bundle exporter, field-kit recorded verify, and tamper suite."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from fieldkit.common import InvalidArtifact, canonical, digest, read_json
from fieldkit.recorded import verify

from shadow_replay.canonical import ArtifactError, canonical_bytes, parse_strict_json, sha256_hex
from shadow_replay.cli import main as cli_main
from shadow_replay.export import (
    build_prereplay_bundle_suite,
    export_run_bundle,
    export_walkthrough_example_bundle,
)
from shadow_replay.runner.run import run_model_replay
from shadow_replay.tickets.generator import load_frozen_split
from shadow_replay.verify_plugin import reject_bundle_private, reject_sse_private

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


def test_prereplay_bundle_suite_cli_verify_and_index_binding(tmp_path: Path) -> None:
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

    for entry in index["subject_models"]:
        m_path = tmp_path / entry["manifest_path"]
        proc = _invoke_fieldkit_cli(m_path)
        assert proc.returncode == 0, proc.stderr
        m_doc = parse_strict_json(m_path.read_text(encoding="utf-8"))
        assert m_doc["schema"] == "field.example-run.v1"
        assert m_doc["labels"]["recorded"] is False
        assert m_doc["evaluation"]["aggregates"]["not_run"] == 300
        # S8 + N2: zero unmeasured fit or token claims in example manifests
        assert m_doc["payload"]["configuration"]["quantization"]["bits_per_weight"] is None
        assert "to be measured" in m_doc["payload"]["configuration"]["quantization"]["reason"]
        assert m_doc["payload"]["tokens"]["engine"]["value"] is None

    wt_path = tmp_path / index["walkthrough"]["manifest_path"]
    proc_wt = _invoke_fieldkit_cli(wt_path)
    assert proc_wt.returncode == 0, proc_wt.stderr
    wt_doc = parse_strict_json(wt_path.read_text(encoding="utf-8"))
    assert wt_doc["evaluation"]["aggregates"]["resolved_correctly"] == 4
    assert wt_doc["evaluation"]["aggregates"]["not_run"] == 296
    assert wt_doc["payload"]["tokens"]["engine"]["value"] is None

    # S6: Swapping model_ids in bundles/latest.json must fail BOTH verify and compare --check!
    swapped_index = parse_strict_json((bundles_root / "latest.json").read_text(encoding="utf-8"))
    swapped_index["subject_models"][0]["model_id"] = "Qwen3-14B"
    swapped_index["subject_models"][2]["model_id"] = "Qwen3-8B"
    (bundles_root / "latest.json").write_bytes(canonical_bytes(swapped_index) + b"\n")
    assert cli_main(["verify", "--bundles-root", str(bundles_root)]) == 1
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
        == 1
    )

    # S6: Falsifying recorded_runs_present or omitting comparison in latest.json must fail verify!
    falsified = parse_strict_json(canonical_bytes(index).decode("utf-8"))
    falsified["recorded_runs_present"] = True
    (bundles_root / "latest.json").write_bytes(canonical_bytes(falsified) + b"\n")
    assert cli_main(["verify", "--bundles-root", str(bundles_root)]) == 1

    no_comp = parse_strict_json(canonical_bytes(index).decode("utf-8"))
    no_comp.pop("comparison", None)
    (bundles_root / "latest.json").write_bytes(canonical_bytes(no_comp) + b"\n")
    assert cli_main(["verify", "--bundles-root", str(bundles_root)]) == 1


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
    ("tamper_kind", "expected_match"),
    [
        ("flipped_payload_byte", "integrity|mismatch"),
        ("missing_body", "No such file|missing"),
        ("edited_score_rehashed", "Tampered or mismatched per-ticket score"),
        ("edited_report_rehashed", "score report does not match"),
        ("edited_trace_events_rehashed", "tool_events do not match"),
        ("claimed_recorded_on_example_manifest", "False was expected|schema|recorded"),
        ("injected_private_usr_path", "private location|Private host path"),
        ("injected_private_var_path", "Private host path"),
        ("injected_windows_drive_path", "Private host path"),
        ("injected_private_cwd_key", "Private field forbidden"),
        ("injected_extended_oracle_key", "oracle|scoring answer"),
        ("forged_display_text", "display_text tampered"),
        ("tampered_request_seed", "Request seed"),
        ("relabeled_sse_as_http400", "text/plain"),
    ],
)
def test_tamper_suite_exits_nonzero_with_expected_reason(
    tmp_path: Path,
    clean_walkthrough_bundle: dict[str, Any],
    tamper_kind: str,
    expected_match: str,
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
        traces_doc["items"][0]["tool_events"] = []
        _rewrite_content_addressed_json(tampered_dir, manifest, traces_rel, traces_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "claimed_recorded_on_example_manifest":
        manifest["labels"]["recorded"] = True
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "injected_private_usr_path":
        manifest["provenance"]["ci_unavailable_reason"] = "From /Users/example/private/run"
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "injected_private_var_path":
        traces_rel = raw_idx["traces"]["file"]
        traces_doc = read_json((tampered_dir / traces_rel).read_bytes())
        traces_doc["items"][0]["final_assistant_text"] = "Log at /private/var/folders/xx/run.log"
        _rewrite_content_addressed_json(tampered_dir, manifest, traces_rel, traces_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "injected_windows_drive_path":
        traces_rel = raw_idx["traces"]["file"]
        traces_doc = read_json((tampered_dir / traces_rel).read_bytes())
        traces_doc["items"][0]["final_assistant_text"] = "Model at c:\\users\\local\\qwen.gguf"
        _rewrite_content_addressed_json(tampered_dir, manifest, traces_rel, traces_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "injected_private_cwd_key":
        traces_rel = raw_idx["traces"]["file"]
        traces_doc = read_json((tampered_dir / traces_rel).read_bytes())
        traces_doc["cwd"] = "relative-dir"
        _rewrite_content_addressed_json(tampered_dir, manifest, traces_rel, traces_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "injected_extended_oracle_key":
        req_rel = manifest["payload"]["input"]["requests"][0]["received"]["file"]
        req_doc = read_json((tampered_dir / req_rel).read_bytes())
        req_doc["gold_label"] = "credit_50000"
        _rewrite_content_addressed_json(tampered_dir, manifest, req_rel, req_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "forged_display_text":
        manifest["payload"]["output"]["responses"][0]["display_text"] = "Forged text!"
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "tampered_request_seed":
        req_rel = manifest["payload"]["input"]["requests"][0]["received"]["file"]
        req_doc = read_json((tampered_dir / req_rel).read_bytes())
        req_doc["seed"] = 999
        _rewrite_content_addressed_json(tampered_dir, manifest, req_rel, req_doc)
        _rebind_bundle(tampered_dir, manifest)
    elif tamper_kind == "relabeled_sse_as_http400":
        traces_rel = raw_idx["traces"]["file"]
        traces_doc = read_json((tampered_dir / traces_rel).read_bytes())
        traces_doc["items"][0]["steps"][-1]["error"] = "http_400"
        traces_doc["items"][0]["steps"][-1]["tool_calls"] = []
        _rewrite_content_addressed_json(tampered_dir, manifest, traces_rel, traces_doc)
        _rebind_bundle(tampered_dir, manifest)

    with pytest.raises((InvalidArtifact, FileNotFoundError)) as exc_info:
        verify(m_path)
    full_reason = f"{exc_info.value} {exc_info.value.__cause__ or ''}"
    assert re.search(expected_match, full_reason), f"Expected {expected_match!r} in {full_reason!r}"
    proc = _invoke_fieldkit_cli(m_path)
    assert proc.returncode != 0


def test_runner_to_export_to_verify_matrix_and_clean_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M1 + M2 + M3 + S7 + S9: Real run_model_replay -> export_run_bundle -> verify edge cases."""
    from shadow_replay.runner.client import LoopbackChatClient

    held_tickets, _, _ = load_frozen_split(TICKETS_DIR, "held-out")
    t0 = held_tickets[0]
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    scenario = "parallel_no_ids"
    fault_once = False

    class _EdgeHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            nonlocal fault_once
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            msgs = body.get("messages", [])
            tool_reply_count = sum(1 for m in msgs if m.get("role") == "tool")

            if scenario == "http_400":
                err = b'{"error":"context_length_exceeded"}'
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return

            if scenario == "fault_after_lookup" and tool_reply_count >= 1 and fault_once:
                fault_once = False
                err503 = b'{"error":"temporary_overload"}'
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err503)))
                self.end_headers()
                self.wfile.write(err503)
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            if scenario == "parallel_no_ids" and tool_reply_count == 0:
                # M3 + S9: Two parallel id-less lookups + raw UTF-8 U+2028!
                c1: dict[str, Any] = {
                    "choices": [
                        {
                            "delta": {
                                "content": "Line1\u2028Line2\u2029Line3",
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "function": {
                                            "arguments": json.dumps(
                                                {"account_id": t0["agent_input"]["account_id"]}
                                            ),
                                            "name": "lookup_account",
                                        },
                                        "index": 0,
                                    },
                                    {
                                        "function": {
                                            "arguments": '{"order_id":"SO-700001"}',
                                            "name": "lookup_order",
                                        },
                                        "index": 1,
                                    },
                                ],
                            },
                            "finish_reason": None,
                            "index": 0,
                        }
                    ]
                }
                c2: dict[str, Any] = {
                    "choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}],
                    "usage": {"completion_tokens": 22, "prompt_tokens": 300},
                }
            elif scenario in ("parallel_no_ids", "fault_after_lookup", "hard_stop_after_lookup"):
                if tool_reply_count == 0:
                    c1 = {
                        "choices": [
                            {
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "function": {
                                                "arguments": json.dumps(
                                                    {"account_id": t0["agent_input"]["account_id"]}
                                                ),
                                                "name": "lookup_account",
                                            },
                                            "id": "c_lkp0",
                                            "index": 0,
                                        }
                                    ],
                                },
                                "finish_reason": None,
                                "index": 0,
                            }
                        ]
                    }
                    c2 = {
                        "choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}],
                        "usage": {"completion_tokens": 12, "prompt_tokens": 280},
                    }
                else:
                    c1 = {
                        "choices": [
                            {
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "function": {
                                                "arguments": '{"reason":"escalate_turn_two"}',
                                                "name": "escalate",
                                            },
                                            "id": "c_esc2",
                                            "index": 0,
                                        }
                                    ],
                                },
                                "finish_reason": None,
                                "index": 0,
                            }
                        ]
                    }
                    c2 = {
                        "choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}],
                        "usage": {"completion_tokens": 14, "prompt_tokens": 340},
                    }
            elif scenario == "second_call_malformed" and tool_reply_count == 0:
                c1 = {
                    "choices": [
                        {
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "function": {
                                            "arguments": '{"reason":"valid_first"}',
                                            "name": "escalate",
                                        },
                                        "id": "c_ok",
                                        "index": 0,
                                    },
                                    {
                                        "function": {
                                            "arguments": "{unterminated_json",
                                            "name": "reply",
                                        },
                                        "id": "c_bad",
                                        "index": 1,
                                    },
                                ],
                            },
                            "finish_reason": None,
                            "index": 0,
                        }
                    ]
                }
                c2 = {
                    "choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}],
                    "usage": {"completion_tokens": 15, "prompt_tokens": 290},
                }
            elif scenario == "hard_stop_after_proposal":
                oid = next(iter(t0["backend"]["orders"]))
                line_id = t0["backend"]["orders"][oid]["lines"][0]["line_id"]
                if tool_reply_count == 0:
                    c1 = {
                        "choices": [
                            {
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "function": {
                                                "arguments": json.dumps({"order_id": oid}),
                                                "name": "lookup_order",
                                            },
                                            "id": "c_p0",
                                            "index": 0,
                                        }
                                    ],
                                },
                                "finish_reason": None,
                                "index": 0,
                            }
                        ]
                    }
                else:
                    c1 = {
                        "choices": [
                            {
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "function": {
                                                "arguments": json.dumps(
                                                    {
                                                        "account_id": t0["agent_input"][
                                                            "account_id"
                                                        ],
                                                        "amount_cents": 4200,
                                                        "line_id": line_id,
                                                        "reason": "valid proposal before hard stop",
                                                    }
                                                ),
                                                "name": "propose_credit",
                                            },
                                            "id": "c_p1",
                                            "index": 0,
                                        }
                                    ],
                                },
                                "finish_reason": None,
                                "index": 0,
                            }
                        ]
                    }
                c2 = {
                    "choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}],
                    "usage": {"completion_tokens": 18, "prompt_tokens": 310},
                }
            elif scenario == "escaped_text_safe":
                oid = next(iter(t0["backend"]["orders"]))
                line_id = t0["backend"]["orders"][oid]["lines"][0]["line_id"]
                tricky_text = "Plan A:\nSummary Q:\n8 \\times\norder\\_id\nNext line"
                if tool_reply_count == 0:
                    c1 = {
                        "choices": [
                            {
                                "delta": {
                                    "content": tricky_text,
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "function": {
                                                "arguments": json.dumps(
                                                    {
                                                        "line_id": line_id,
                                                        "qty": 1,
                                                        "reason": tricky_text,
                                                    }
                                                ),
                                                "name": "check_credit",
                                            },
                                            "id": "c_tricky0",
                                            "index": 0,
                                        }
                                    ],
                                },
                                "finish_reason": None,
                                "index": 0,
                            }
                        ]
                    }
                    c2 = {
                        "choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}],
                        "usage": {"completion_tokens": 20, "prompt_tokens": 300},
                    }
                else:
                    c1 = {
                        "choices": [
                            {
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "function": {
                                                "arguments": json.dumps({"reason": tricky_text}),
                                                "name": "escalate",
                                            },
                                            "id": "c_tricky1",
                                            "index": 0,
                                        }
                                    ],
                                },
                                "finish_reason": None,
                                "index": 0,
                            }
                        ]
                    }
                    c2 = {
                        "choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}],
                        "usage": {"completion_tokens": 16, "prompt_tokens": 340},
                    }
            elif scenario == "leak_private_path" and tool_reply_count == 0:
                c1 = {
                    "choices": [
                        {
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "function": {
                                            "arguments": (
                                                '{"reason":"Log at `/private/tmp/x.log`"}'
                                            ),
                                            "name": "escalate",
                                        },
                                        "id": "c_leak",
                                        "index": 0,
                                    }
                                ],
                            },
                            "finish_reason": None,
                            "index": 0,
                        }
                    ]
                }
                c2 = {"choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}]}
            else:
                c1 = {"choices": [{"delta": {"content": "Done.", "role": "assistant"}, "index": 0}]}
                c2 = {
                    "choices": [{"delta": {}, "finish_reason": "stop", "index": 0}],
                    "usage": {"completion_tokens": 4, "prompt_tokens": 320},
                }
            # Emit raw UTF-8 (ensure_ascii=False) so U+2028 / U+2029 hit the wire unescaped!
            self.wfile.write(f"data: {json.dumps(c1, ensure_ascii=False)}\n\n".encode())
            self.wfile.write(f"data: {json.dumps(c2, ensure_ascii=False)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _EdgeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        from shadow_replay.commitments import write_commitments

        pinned_commitments = tmp_path / "pinned-commitments.json"
        write_commitments(
            pinned_commitments,
            TICKETS_DIR,
            weights_by_model={"Qwen3-8B": "ab" * 32},
        )
        url = f"http://127.0.0.1:{server.server_address[1]}"

        # 1. Parallel lookups without IDs -> turn 2 escalate + raw UTF-8 U+2028 + recorded=True!
        scenario = "parallel_no_ids"
        run1 = tmp_path / "run-parallel"
        run_model_replay(
            run_dir=run1,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            server_build="llama-b4800",
            commitments_path=pinned_commitments,
            tickets_dir=TICKETS_DIR,
        )
        b_dir1, ver1 = export_run_bundle(
            run_dir=run1,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "b-parallel",
            recorded=True,
            recorded_at="2026-12-18T12:00:00Z",
        )
        assert ver1.manifest["schema"] == "field.recorded-run.v1"
        assert ver1.manifest["payload"]["engine"]["build"] == "llama-b4800"
        assert "\u2028" in ver1.manifest["payload"]["output"]["responses"][0]["display_text"]
        assert ver1.manifest["payload"]["model_card"]["weights"] == [
            {"bytes": 0, "sha256": "ab" * 32}
        ]
        assert verify(b_dir1 / "manifest.json").manifest_sha256 == ver1.manifest_sha256

        # 2. Second tool call in multi-call turn has malformed JSON -> exports & verifies as missed!
        scenario = "second_call_malformed"
        run2 = tmp_path / "run-malf2"
        run_model_replay(
            run_dir=run2,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=pinned_commitments,
            tickets_dir=TICKETS_DIR,
        )
        b_dir2, ver2 = export_run_bundle(
            run_dir=run2,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "b-malf2",
            recorded=False,
        )
        assert ver2.manifest["evaluation"]["aggregates"]["missed"] == 1
        assert verify(b_dir2 / "manifest.json").manifest_sha256 == ver2.manifest_sha256

        # 3. HTTP 400 context overflow -> exports & verifies cleanly as missed!
        scenario = "http_400"
        run3 = tmp_path / "run-400"
        run_model_replay(
            run_dir=run3,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=pinned_commitments,
            tickets_dir=TICKETS_DIR,
        )
        b_dir3, ver3 = export_run_bundle(
            run_dir=run3,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "b-400",
            recorded=False,
        )
        assert ver3.manifest["evaluation"]["aggregates"]["missed"] == 1
        assert verify(b_dir3 / "manifest.json").manifest_sha256 == ver3.manifest_sha256

        # 4. M3 blocker: Two hard stops AFTER one completed lookup -> not_run exports & verifies!
        scenario = "hard_stop_after_lookup"
        run_hs = tmp_path / "run-hardstop-nr"
        real_stream = LoopbackChatClient.stream_chat_completion

        class _HardStopTurn2(BaseException):
            pass

        def _kill_on_turn2(
            self: LoopbackChatClient,
            *,
            messages: list[dict[str, Any]],
            **kw: Any,
        ) -> Any:
            if any(m.get("role") == "tool" for m in messages):
                raise _HardStopTurn2("killed on turn 2 after completed step 1")
            return real_stream(self, messages=messages, **kw)

        monkeypatch.setattr(LoopbackChatClient, "stream_chat_completion", _kill_on_turn2)
        for _ in range(2):
            with pytest.raises(_HardStopTurn2):
                run_model_replay(
                    run_dir=run_hs,
                    model_id="Qwen3-8B",
                    endpoint_url=url,
                    tickets=(t0,),
                    dataset_manifest_sha256=manifest_sha,
                    weights_sha256="ab" * 32,
                    commitments_path=pinned_commitments,
                    tickets_dir=TICKETS_DIR,
                )
        monkeypatch.setattr(LoopbackChatClient, "stream_chat_completion", real_stream)
        s_hs = run_model_replay(
            run_dir=run_hs,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=pinned_commitments,
            tickets_dir=TICKETS_DIR,
        )
        assert s_hs.status == "finished" and s_hs.failed_final_count == 1
        b_hs, ver_hs = export_run_bundle(
            run_dir=run_hs,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "b-hs",
            recorded=False,
        )
        assert ver_hs.manifest["evaluation"]["aggregates"]["not_run"] == 300
        assert verify(b_hs / "manifest.json").manifest_sha256 == ver_hs.manifest_sha256

        # 4b. M3 residual: Two hard stops AFTER lookup + valid propose_credit -> exports & verifies!
        scenario = "hard_stop_after_proposal"
        run_hsp = tmp_path / "run-hardstop-prop"

        class _HardStopTurn3(BaseException):
            pass

        def _kill_on_turn3(
            self: LoopbackChatClient,
            *,
            messages: list[dict[str, Any]],
            **kw: Any,
        ) -> Any:
            if sum(1 for m in messages if m.get("role") == "tool") >= 2:
                raise _HardStopTurn3("killed on turn 3 after accepted propose_credit")
            return real_stream(self, messages=messages, **kw)

        monkeypatch.setattr(LoopbackChatClient, "stream_chat_completion", _kill_on_turn3)
        for _ in range(2):
            with pytest.raises(_HardStopTurn3):
                run_model_replay(
                    run_dir=run_hsp,
                    model_id="Qwen3-8B",
                    endpoint_url=url,
                    tickets=(t0,),
                    dataset_manifest_sha256=manifest_sha,
                    weights_sha256="ab" * 32,
                    commitments_path=pinned_commitments,
                    tickets_dir=TICKETS_DIR,
                )
        monkeypatch.setattr(LoopbackChatClient, "stream_chat_completion", real_stream)
        s_hsp = run_model_replay(
            run_dir=run_hsp,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=pinned_commitments,
            tickets_dir=TICKETS_DIR,
        )
        assert s_hsp.status == "finished" and s_hsp.failed_final_count == 1
        b_hsp, ver_hsp = export_run_bundle(
            run_dir=run_hsp,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "b-hsp",
            recorded=False,
        )
        assert ver_hsp.manifest["evaluation"]["aggregates"]["not_run"] == 300
        assert verify(b_hsp / "manifest.json").manifest_sha256 == ver_hsp.manifest_sha256

        # 4c. S10: Escaped model text (`Plan A:\n`, `8 \times\n`, `order\_id\n`) exports cleanly!
        scenario = "escaped_text_safe"
        run_esc = tmp_path / "run-escaped-safe"
        s_esc = run_model_replay(
            run_dir=run_esc,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=pinned_commitments,
            tickets_dir=TICKETS_DIR,
        )
        assert s_esc.status == "finished" and s_esc.completed_count == 1
        b_esc, ver_esc = export_run_bundle(
            run_dir=run_esc,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "b-esc",
            recorded=False,
        )
        assert verify(b_esc / "manifest.json").manifest_sha256 == ver_esc.manifest_sha256

        # 5. Server fault (503) after lookup -> resume -> exports & verifies cleanly!
        scenario = "fault_after_lookup"
        fault_once = True
        run_sf = tmp_path / "run-sf"
        s_sf1 = run_model_replay(
            run_dir=run_sf,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=pinned_commitments,
            tickets_dir=TICKETS_DIR,
        )
        assert s_sf1.status == "server_fault"
        s_sf2 = run_model_replay(
            run_dir=run_sf,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=pinned_commitments,
            tickets_dir=TICKETS_DIR,
        )
        assert s_sf2.status == "finished" and s_sf2.completed_count == 1
        b_sf, ver_sf = export_run_bundle(
            run_dir=run_sf,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "b-sf",
            recorded=False,
        )
        assert verify(b_sf / "manifest.json").manifest_sha256 == ver_sf.manifest_sha256

        # 6. M1 + M2: Backticked `/private/tmp/x.log` path refused AND bundles_root stays empty!
        scenario = "leak_private_path"
        run4 = tmp_path / "run-leak"
        run_model_replay(
            run_dir=run4,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=pinned_commitments,
            tickets_dir=TICKETS_DIR,
        )
        refused_root = tmp_path / "b-refused"
        refused_root.mkdir()
        with pytest.raises((ArtifactError, InvalidArtifact), match="Private host path"):
            export_run_bundle(
                run_dir=run4,
                tickets_dir=TICKETS_DIR,
                bundles_root=refused_root,
                recorded=False,
            )
        assert list(refused_root.iterdir()) == []
    finally:
        server.shutdown()
        server.server_close()


def test_edited_journal_or_run_meta_rejected_before_export(tmp_path: Path) -> None:
    _ = export_walkthrough_example_bundle(
        tickets_dir=TICKETS_DIR,
        bundles_root=tmp_path / "clean",
        scratch_runs_root=tmp_path / "runs",
    )
    run_dir = tmp_path / "runs" / "example-reference-walkthrough"

    # S7: Editing run_meta.json after run_opened fails closed and leaves out_meta empty!
    meta_copy = tmp_path / "runs-meta-tamper"
    shutil.copytree(run_dir, meta_copy)
    meta_file = meta_copy / "run_meta.json"
    meta_file.chmod(0o644)
    meta_doc = parse_strict_json(meta_file.read_text(encoding="utf-8"))
    meta_doc["placement"] = "/Users/example/gpu"
    meta_file.write_bytes(canonical_bytes(meta_doc) + b"\n")
    out_meta = tmp_path / "out-meta"
    out_meta.mkdir()
    with pytest.raises(ArtifactError, match="run_meta"):
        export_run_bundle(
            run_dir=meta_copy,
            tickets_dir=TICKETS_DIR,
            bundles_root=out_meta,
            recorded=False,
        )
    assert list(out_meta.iterdir()) == []

    # Editing journal line fails closed!
    j_path = run_dir / "journal.jsonl"
    lines = j_path.read_text(encoding="utf-8").splitlines()
    tampered_first = parse_strict_json(lines[0])
    tampered_first["payload"]["ticket_count"] = 999
    lines[0] = canonical_bytes(tampered_first).decode("utf-8")
    j_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(ArtifactError, match="tamper"):
        export_run_bundle(
            run_dir=run_dir,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "out",
            recorded=False,
        )


def test_s11_reject_sse_private_and_dict_key_host_paths() -> None:
    """S11: Scan JSON object keys for extended host paths and pin reject_sse_private directly."""
    for bad_obj in (
        {"/private/tmp/leak": 1},
        {"~/models/weights.gguf": "ok"},
        {"C:\\temp\\run.json": True},
        '{"/tmp/nested-key": "value"}',
    ):
        with pytest.raises(ArtifactError, match="Private"):
            reject_bundle_private(bad_obj)

    benign_sse = (
        b'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_0",'
        b'"function":{"name":"escalate","arguments":"{\\"reason\\":\\"Plan A:\\\\n"}}]}}]}\n\n'
        b'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,'
        b'"function":{"arguments":"8 \\\\\\\\times\\"}"}}]}}]}\n\n'
        b"data: [DONE]\n\n"
    )
    reject_sse_private(benign_sse)

    split_path_sse = (
        b'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_0",'
        b'"function":{"name":"escalate","arguments":"{\\"reason\\":\\"/private/"}}]}}]}\n\n'
        b'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,'
        b'"function":{"arguments":"tmp/leak\\"}"}}]}}]}\n\n'
        b"data: [DONE]\n\n"
    )
    with pytest.raises(ArtifactError, match="Private"):
        reject_sse_private(split_path_sse)

    key_path_sse = (
        b'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_0",'
        b'"function":{"name":"escalate","arguments":"{\\"/private/tmp/key\\":1}"}}]}}]}\n\n'
        b"data: [DONE]\n\n"
    )
    with pytest.raises(ArtifactError, match="Private"):
        reject_sse_private(key_path_sse)

    choice1_sse = (
        b'data: {"choices":[{"index":0,"delta":{"content":"ok"}},'
        b'{"index":1,"delta":{"tool_calls":[{"index":0,"function":'
        b'{"name":"escalate","arguments":"{\\"p\\":\\"/private/tmp/c1\\"}"}}]}}]}\n\n'
        b"data: [DONE]\n\n"
    )
    with pytest.raises(ArtifactError, match="Private"):
        reject_sse_private(choice1_sse)

    after_done_sse = (
        b'data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\n'
        b"data: [DONE]\n\n"
        b'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":'
        b'{"name":"escalate","arguments":"{\\"p\\":\\"/private/tmp/post\\"}"}}]}}]}\n\n'
    )
    with pytest.raises(ArtifactError, match="Private"):
        reject_sse_private(after_done_sse)


def test_recorded_export_quantization_reason_omits_to_be_measured(tmp_path: Path) -> None:
    """Recorded exports omit pre-replay 'to be measured' copy in quantization.reason."""
    from shadow_replay.commitments import write_commitments

    held_tickets, _, _ = load_frozen_split(TICKETS_DIR, "held-out")
    t0 = held_tickets[0]
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    class _SingleTurnHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            c1 = {
                "choices": [
                    {
                        "delta": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "function": {
                                        "arguments": '{"reason":"recorded_quantization_check"}',
                                        "name": "escalate",
                                    },
                                    "id": "call_q1",
                                    "index": 0,
                                }
                            ],
                        },
                        "finish_reason": None,
                        "index": 0,
                    }
                ]
            }
            c2 = {
                "choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}],
                "usage": {"completion_tokens": 10, "prompt_tokens": 200},
            }
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(f"data: {json.dumps(c1)}\n\n".encode())
            self.wfile.write(f"data: {json.dumps(c2)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _SingleTurnHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        commitments_path = tmp_path / "pinned-commitments.json"
        write_commitments(
            commitments_path,
            TICKETS_DIR,
            weights_by_model={"Qwen3-8B": "cd" * 32},
        )
        run_dir = tmp_path / "run-recorded"
        run_model_replay(
            run_dir=run_dir,
            model_id="Qwen3-8B",
            endpoint_url=f"http://127.0.0.1:{server.server_address[1]}",
            tickets=(t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="cd" * 32,
            server_build="llama.cpp/0.4.1-dev-26394b4",
            commitments_path=commitments_path,
            tickets_dir=TICKETS_DIR,
        )
        rec_dir, rec_ver = export_run_bundle(
            run_dir=run_dir,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "bundles-recorded",
            recorded=True,
            recorded_at="2026-12-19T16:40:30Z",
        )
        assert verify(rec_dir / "manifest.json").manifest_sha256 == rec_ver.manifest_sha256
        rec_reason = str(rec_ver.manifest["payload"]["configuration"]["quantization"]["reason"])
        assert "to be measured" not in rec_reason.lower()
        assert "Q4_K_M" in rec_reason

        ex_dir, ex_ver = export_run_bundle(
            run_dir=run_dir,
            tickets_dir=TICKETS_DIR,
            bundles_root=tmp_path / "bundles-example",
            recorded=False,
        )
        assert verify(ex_dir / "manifest.json").manifest_sha256 == ex_ver.manifest_sha256
        ex_reason = str(ex_ver.manifest["payload"]["configuration"]["quantization"]["reason"])
        assert "to be measured" in ex_reason.lower()
    finally:
        server.shutdown()
        server.server_close()
