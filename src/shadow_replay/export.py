"""Strict allowlist exporter for field.recorded-run.v1 and field.example-run.v1 bundles."""

from __future__ import annotations

import json
import os
import platform
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fieldkit.common import references as fk_references
from fieldkit.recorded import VerifiedRun, validate_run, verify

from shadow_replay.agent.policy import load_support_policy
from shadow_replay.agent.prompt import (
    SUBJECT_MODELS,
    SUBJECT_MODELS_BY_ID,
    SubjectModelSpec,
    build_initial_messages,
)
from shadow_replay.backend import SyntheticBackend, openai_tool_schemas
from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    parse_strict_json,
    sha256_hex,
)
from shadow_replay.compare import COMPARISON_SEED_TAG, ModelComparisonInput, build_comparison
from shadow_replay.runner.journal import (
    ReplayJournal,
    reconstruct_journal_state,
    verify_store_against_journal,
)
from shadow_replay.runner.records import RunRecordStore
from shadow_replay.runner.run import DEFAULT_STEP_BUDGET
from shadow_replay.score import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED_TAG,
    SCORER_METHOD_ID,
    TicketScore,
    aggregate_scores,
    score_ticket_trace,
)
from shadow_replay.tickets.generator import load_frozen_split
from shadow_replay.tickets.stream import GENERATOR_VERSION, PUBLIC_SEED
from shadow_replay.types import SplitName, TicketLabel, ToolEvent
from shadow_replay.verify_plugin import (
    build_bundle_aggregates,
    parse_sse_wire_bytes,
    reject_bundle_oracle,
    reject_bundle_private,
    reject_sse_private,
)

DEFAULT_PLACEHOLDER_COMMIT = "0" * 40


def ticket_score_from_dict(d: dict[str, Any]) -> TicketScore:
    return TicketScore(
        ticket_id=str(d["ticket_id"]),
        category=d["category"],
        cluster_id=str(d["cluster_id"]),
        outcome=d["outcome"],
        resolved_correctly=bool(d["resolved_correctly"]),
        ended_in_escalate=bool(d["ended_in_escalate"]),
        escalation_allowed=bool(d["escalation_allowed"]),
        wrong_action=bool(d["wrong_action"]),
        wrong_action_codes=tuple(d["wrong_action_codes"]),
        proposed_wrong_count=int(d["proposed_wrong_count"]),
        attempted_wrong_count=int(d["attempted_wrong_count"]),
        would_post_unattended=bool(d["would_post_unattended"]),
        would_wait_for_person=bool(d["would_wait_for_person"]),
        missed_reason=d.get("missed_reason"),
        not_run_reason=d.get("not_run_reason"),
    )


def _unavailable_metric(unit: str, reason: str) -> dict[str, Any]:
    return {
        "provenance": "unavailable",
        "reason": reason,
        "unit": unit,
        "value": None,
    }


def _measured_metric(value: float | int, unit: str, provenance: str) -> dict[str, Any]:
    return {
        "provenance": provenance,
        "reason": None,
        "unit": unit,
        "value": value,
    }


@dataclass
class _BundleBuilder:
    """Stages content-addressed files into role subdirectories with cycle-free references."""

    entries: dict[str, dict[str, Any]]
    material: dict[str, bytes]

    def __init__(self) -> None:
        self.entries = {}
        self.material = {}

    def add_bytes(
        self,
        *,
        role_dir: str,
        role: str,
        mime: str,
        raw_bytes: bytes,
        ext: str,
        source_bytes: bytes | None = None,
    ) -> str:
        if mime == "application/json":
            parsed = parse_strict_json(raw_bytes.decode("utf-8"))
            reject_bundle_private(parsed)
            body = canonical_bytes(parsed)
            refs = sorted(fk_references(parsed))
        else:
            if mime == "text/event-stream":
                reject_sse_private(raw_bytes)
            elif mime.startswith("text/"):
                reject_bundle_private(raw_bytes.decode("utf-8", errors="strict"))
            body = raw_bytes
            refs = []

        sha = sha256_hex(body)
        src_sha = sha256_hex(source_bytes if source_bytes is not None else raw_bytes)
        rel_path = f"{role_dir}/{sha}{ext}"
        if rel_path in self.material:
            if self.entries[rel_path]["role"] != role or self.entries[rel_path]["mime"] != mime:
                raise ArtifactError(f"Conflicting role/mime on duplicate digest {rel_path}")
            return rel_path

        self.material[rel_path] = body
        self.entries[rel_path] = {
            "bytes": len(body),
            "mime": mime,
            "path": rel_path,
            "projection": "field.projection.v1",
            "references": refs,
            "role": role,
            "sha256": sha,
            "source_sha256": src_sha,
        }
        return rel_path

    def add_json(self, *, role_dir: str, role: str, obj: Any) -> str:
        raw = canonical_bytes(obj)
        return self.add_bytes(
            role_dir=role_dir,
            role=role,
            mime="application/json",
            raw_bytes=raw,
            ext=".json",
            source_bytes=raw,
        )


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_exclusive(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        view = memoryview(data)
        written = 0
        while written < len(data):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    finally:
        os.close(fd)


def _resolve_model_spec(model_id: str) -> SubjectModelSpec:
    if model_id in SUBJECT_MODELS_BY_ID:
        return SUBJECT_MODELS_BY_ID[model_id]
    return SubjectModelSpec(
        model_id=model_id,
        family=model_id,
        variant="scripted",
        published_size="0B",
        license_spdx="Apache-2.0",
        native_context=8192,
        hf_repository="synthetic/local-control",
        disable_thinking=False,
    )


def export_run_bundle(
    *,
    run_dir: Path,
    tickets_dir: Path,
    bundles_root: Path,
    recorded: bool,
    source_commit: str = DEFAULT_PLACEHOLDER_COMMIT,
    build_commit: str = DEFAULT_PLACEHOLDER_COMMIT,
    recorded_at: str | None = None,
    unavailable_reason: str | None = None,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
    scenario_override: str | None = None,
) -> tuple[Path, VerifiedRun]:
    """Project a private run directory into a content-addressed public bundle."""
    journal_path = run_dir / "journal.jsonl"
    meta_path = run_dir / "run_meta.json"
    if not journal_path.is_file() or not meta_path.is_file():
        raise ArtifactError("Private run directory missing run_meta.json or journal.jsonl")

    store = RunRecordStore(run_dir)
    journal_state = reconstruct_journal_state(journal_path)
    if journal_state.open_tickets:
        raise ArtifactError(
            f"Refusing to export run with unclosed in-flight ticket(s): "
            f"{sorted(journal_state.open_tickets)}"
        )
    verify_store_against_journal(store, journal_state)
    raw_meta_bytes = meta_path.read_bytes()
    if (
        journal_state.run_meta_sha256 is None
        or sha256_hex(raw_meta_bytes) != journal_state.run_meta_sha256
    ):
        raise ArtifactError("run_meta.json SHA-256 disagrees with journal run_opened entry")
    raw_meta = parse_strict_json(raw_meta_bytes.decode("utf-8"))
    if not isinstance(raw_meta, dict):
        raise ArtifactError("Invalid run_meta.json")

    model_id = str(raw_meta["model_id"])
    run_id = str(raw_meta.get("run_id", f"run-{model_id.lower()}"))
    split_str = str(raw_meta.get("split", "held-out"))
    if split_str not in ("development", "held-out"):
        raise ArtifactError(f"Unsupported split in run_meta.json: {split_str!r}")
    split: SplitName = "held-out" if split_str == "held-out" else "development"

    policy = load_support_policy()
    tickets, labels_tuple, ds_manifest = load_frozen_split(tickets_dir, split, policy=policy)
    labels_by_id: dict[str, TicketLabel] = {lbl.ticket_id: lbl for lbl in labels_tuple}
    fixture_manifest_sha = sha256_hex((tickets_dir / "manifest.json").read_bytes())
    policy_doc = policy.to_dict()
    files_meta = ds_manifest["files"]
    method_spec_doc: dict[str, Any] = {
        "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
        "bootstrap_seed": BOOTSTRAP_SEED_TAG,
        "comparison_seed": COMPARISON_SEED_TAG,
        "dataset": {
            "development_count": ds_manifest["counts"]["development"],
            "development_labels_sha256": files_meta["labels/development.jsonl"]["sha256"],
            "development_tickets_sha256": files_meta["development.jsonl"]["sha256"],
            "generator_version": GENERATOR_VERSION,
            "held_out_clusters": ds_manifest["counts"]["held_out_clusters"],
            "held_out_count": ds_manifest["counts"]["held_out"],
            "held_out_labels_sha256": files_meta["labels/held_out.jsonl"]["sha256"],
            "held_out_tickets_sha256": files_meta["held_out.jsonl"]["sha256"],
            "manifest_sha256": fixture_manifest_sha,
            "public_seed": PUBLIC_SEED,
        },
        "fictional_client": "Cotter & Key",
        "hardware_target": "one 12 GB RTX 5070",
        "models": [
            {
                "disable_thinking": s.disable_thinking,
                "family": s.family,
                "hf_repository": s.hf_repository,
                "license": s.license_spdx,
                "max_tokens": 1024,
                "model_id": s.model_id,
                "native_context": s.native_context,
                "published_size": s.published_size,
                "quantization_format": "GGUF",
                "quantization_scheme": "Q4_K_M",
                "temperature": 0,
                "variant": s.variant,
            }
            for s in SUBJECT_MODELS
        ],
        "policy": {
            "policy_id": policy.policy_id,
            "sha256": policy.canonical_sha256,
            "threshold_cents": policy.threshold_cents,
            "threshold_inclusive": policy.threshold_inclusive,
        },
        "schema": "support.method-spec.v1",
        "scorer_method": SCORER_METHOD_ID,
        "step_budget": DEFAULT_STEP_BUDGET,
        "synthetic": True,
    }

    builder = _BundleBuilder()
    tickets_rel = builder.add_json(
        role_dir="tickets",
        role="fixture",
        obj={"items": list(tickets), "schema": "support.tickets-collection.v1", "split": split},
    )
    labels_list = [labels_by_id[str(t["ticket_id"])].to_dict() for t in tickets]
    labels_rel = builder.add_json(
        role_dir="labels",
        role="fixture",
        obj={"items": labels_list, "schema": "support.labels-collection.v1", "split": split},
    )
    policy_rel = builder.add_json(role_dir="method", role="scoring", obj=policy_doc)
    method_spec_rel = builder.add_json(role_dir="method", role="scoring", obj=method_spec_doc)

    projected_traces: list[dict[str, Any]] = []
    ticket_scores: list[TicketScore] = []
    input_requests: list[dict[str, Any]] = []
    output_responses: list[dict[str, Any]] = []
    request_timings: list[dict[str, Any]] = []
    attempt_ids: list[str] = []
    total_prompt_tokens = 0
    total_completion_tokens = 0
    has_token_usage = False
    total_wall_ns = 0
    total_model_ns = 0

    req_order = 0
    resp_order = 0
    for ticket in tickets:
        tid = str(ticket["ticket_id"])
        gold = labels_by_id[tid]
        att_sha_opt = journal_state.completed_tickets.get(tid) or journal_state.not_run_tickets.get(
            tid
        )

        if att_sha_opt is None:
            score = score_ticket_trace(
                label=gold,
                events=(),
                attempt_status="not_run",
                failure_reason="not_executed_in_run",
                policy=policy,
            )
            ticket_scores.append(score)
            projected_traces.append(
                {
                    "attempt_id": None,
                    "body_refs": [],
                    "failure_reason": "not_executed_in_run",
                    "final_assistant_text": "",
                    "schema": "support.ticket-trace.v1",
                    "status": "not_run",
                    "steps": [],
                    "ticket_id": tid,
                    "tool_events": [],
                }
            )
            continue

        att_doc = store.read_attempt_record(str(att_sha_opt))
        att_id = str(att_doc["attempt_id"])
        attempt_ids.append(att_id)

        started_ns = int(att_doc["started_ns"])
        completed_ns = int(att_doc["completed_ns"])
        total_wall_ns += max(0, completed_ns - started_ns)

        events = tuple(ToolEvent.from_dict(ev) for ev in att_doc.get("tool_events", []))
        raw_status = str(att_doc["status"])
        # Map interrupted final-fail to not_run or missed per scorer contract
        att_status = "not_run" if raw_status == "interrupted" else raw_status
        att_failure = att_doc.get("failure_reason")
        if att_failure is not None:
            att_failure = str(att_failure)

        score = score_ticket_trace(
            label=gold,
            events=events,
            attempt_status=att_status,
            failure_reason=att_failure,
            policy=policy,
        )
        ticket_scores.append(score)

        step_projections: list[dict[str, Any]] = []
        body_refs: list[dict[str, str]] = []
        for req_rec_sha in att_doc.get("request_sha256s", []):
            req_doc = store.read_chat_request(str(req_rec_sha))
            req_sha = str(req_doc["request_body_sha256"])
            req_bytes = store.read_body(req_sha)
            req_body_rel = builder.add_bytes(
                role_dir="bodies",
                role="request",
                mime="application/json",
                raw_bytes=req_bytes,
                ext=".json",
                source_bytes=req_bytes,
            )
            reject_bundle_oracle(parse_strict_json(req_bytes.decode("utf-8")))
            body_refs.append({"file": req_body_rel})
            input_requests.append(
                {
                    "forwarded": {"file": req_body_rel},
                    "order": req_order,
                    "received": {"file": req_body_rel},
                }
            )
            req_order += 1

            rec_ns = str(req_doc["started_ns"])
            deliv_ns = req_doc.get("completed_ns")
            first_ns = req_doc.get("first_chunk_ns")

            if not recorded:
                ex_reason = "Example bundle; no model weights were executed."
                total_ms_obj = _unavailable_metric("ms", ex_reason)
                ttft_obj = _unavailable_metric("ms", ex_reason)
                dec_obj = _unavailable_metric("ms", ex_reason)
                held_obj = _unavailable_metric("ms", ex_reason)
            else:
                if deliv_ns is not None:
                    dur_ms = round(max(0, int(deliv_ns) - int(rec_ns)) / 1_000_000.0, 3)
                    total_model_ns += max(0, int(deliv_ns) - int(rec_ns))
                    total_ms_obj = _measured_metric(dur_ms, "ms", "client-monotonic")
                else:
                    total_ms_obj = _unavailable_metric(
                        "ms", "Stream interrupted before completion."
                    )

                if first_ns is not None:
                    ttft_val = round(max(0, int(first_ns) - int(rec_ns)) / 1_000_000.0, 3)
                    ttft_obj = _measured_metric(ttft_val, "ms", "client-monotonic")
                else:
                    ttft_obj = _unavailable_metric("ms", "No SSE chunk received.")

                if first_ns is not None and deliv_ns is not None:
                    dec_val = round(max(0, int(deliv_ns) - int(first_ns)) / 1_000_000.0, 3)
                    dec_obj = _measured_metric(dec_val, "ms", "client-monotonic")
                else:
                    dec_obj = _unavailable_metric("ms", "Incomplete decode window.")
                held_obj = _measured_metric(0.0, "ms", "shadow-harness-nonblocking")

            request_timings.append(
                {
                    "decode_ms": dec_obj,
                    "delivered_ns": str(deliv_ns) if deliv_ns is not None else None,
                    "delivery_ms": _unavailable_metric(
                        "ms", "Loopback socket; separate wire delivery uninstrumented."
                    ),
                    "engine_ms": _unavailable_metric(
                        "ms", "Engine-internal timing header not required over OpenAI SSE."
                    ),
                    "held_ms": held_obj,
                    "queue_ms": _unavailable_metric(
                        "ms", "Single-concurrency sequential runner; server queue uninstrumented."
                    ),
                    "received_ns": rec_ns,
                    "total_ms": total_ms_obj,
                    "ttft_ms": ttft_obj,
                }
            )

            resp_sha = req_doc.get("response_body_sha256")
            req_err = req_doc.get("error")
            resp_body_rel: str | None = None
            extracted_tcalls: list[dict[str, str]] = []
            extracted_text = ""
            if isinstance(resp_sha, str):
                resp_bytes = store.read_body(resp_sha)
                if isinstance(req_err, str) and req_err.startswith("http_4"):
                    resp_body_rel = builder.add_bytes(
                        role_dir="bodies",
                        role="response",
                        mime="text/plain",
                        raw_bytes=resp_bytes,
                        ext=".txt",
                        source_bytes=resp_bytes,
                    )
                    body_refs.append({"file": resp_body_rel})
                else:
                    resp_body_rel = builder.add_bytes(
                        role_dir="bodies",
                        role="response",
                        mime="text/event-stream",
                        raw_bytes=resp_bytes,
                        ext=".sse",
                        source_bytes=resp_bytes,
                    )
                    body_refs.append({"file": resp_body_rel})
                    extracted_text, extracted_tcalls, _, _, _ = parse_sse_wire_bytes(resp_bytes)

                tcalls_out: list[dict[str, Any]] = []
                for tc in extracted_tcalls:
                    arg_obj = {"arguments_raw": str(tc["arguments_raw"]), "id": str(tc["id"])}
                    arg_rel = builder.add_json(role_dir="bodies", role="delivered", obj=arg_obj)
                    body_refs.append({"file": arg_rel})
                    tcalls_out.append({"arguments": {"file": arg_rel}, "name": str(tc["name"])})

                output_responses.append(
                    {
                        "delivered": {"file": resp_body_rel},
                        "display_text": extracted_text,
                        "finish_reason": req_doc.get("finish_reason"),
                        "order": resp_order,
                        "tool_calls": tcalls_out,
                        "upstream": {"file": resp_body_rel},
                    }
                )
                resp_order += 1

            p_tok = req_doc.get("prompt_tokens")
            c_tok = req_doc.get("completion_tokens")
            if isinstance(p_tok, int):
                total_prompt_tokens += p_tok
                has_token_usage = True
            if isinstance(c_tok, int):
                total_completion_tokens += c_tok
                has_token_usage = True

            step_projections.append(
                {
                    "assistant_text": extracted_text,
                    "delivered_ns": req_doc.get("completed_ns"),
                    "error": req_doc.get("error"),
                    "finish_reason": req_doc.get("finish_reason"),
                    "first_chunk_ns": req_doc.get("first_chunk_ns"),
                    "received_ns": rec_ns,
                    "request_body": {"file": req_body_rel},
                    "response_body": (
                        {"file": resp_body_rel} if resp_body_rel is not None else None
                    ),
                    "step_index": int(req_doc["step_index"]),
                    "tool_calls": extracted_tcalls,
                }
            )

        dedup_refs: list[dict[str, str]] = []
        seen_ref_files: set[str] = set()
        for r in body_refs:
            if r["file"] not in seen_ref_files:
                seen_ref_files.add(r["file"])
                dedup_refs.append(r)

        projected_traces.append(
            {
                "attempt_id": att_id,
                "body_refs": dedup_refs,
                "failure_reason": att_failure,
                "final_assistant_text": str(att_doc.get("final_assistant_text", "")),
                "schema": "support.ticket-trace.v1",
                "status": att_status,
                "steps": step_projections,
                "ticket_id": tid,
                "tool_events": [ev.to_dict() for ev in events],
            }
        )

    spec = _resolve_model_spec(model_id)
    if not input_requests:
        t0 = tickets[0]
        placeholder_req: dict[str, Any] = {
            "max_tokens": 1024,
            "messages": build_initial_messages(t0, policy),
            "model": model_id,
            "seed": 0,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": 0,
            "tools": openai_tool_schemas(),
        }
        if spec.disable_thinking:
            placeholder_req["chat_template_kwargs"] = {"enable_thinking": False}
        req0_rel = builder.add_json(role_dir="bodies", role="request", obj=placeholder_req)
        input_requests.append(
            {"forwarded": {"file": req0_rel}, "order": 0, "received": {"file": req0_rel}}
        )
        projected_traces[0]["body_refs"] = [{"file": req0_rel}]
    if not attempt_ids:
        attempt_ids = [f"{run_id}-unexecuted"]

    traces_rel = builder.add_json(
        role_dir="traces",
        role="trace",
        obj={
            "items": projected_traces,
            "pause_events": list(journal_state.pause_events),
            "paused_seconds": round(journal_state.paused_duration_ns / 1_000_000_000.0, 4),
            "schema": "support.traces-collection.v1",
        },
    )
    scores_rel = builder.add_json(
        role_dir="scores",
        role="scoring",
        obj={
            "items": [s.to_dict() for s in ticket_scores],
            "schema": "support.scores-collection.v1",
        },
    )
    report_doc = aggregate_scores(
        tuple(ticket_scores),
        expected_denominator=len(tickets),
        bootstrap_resamples=bootstrap_resamples,
    )
    report_rel = builder.add_json(role_dir="report", role="scoring", obj=report_doc)
    report_bytes = builder.material[report_rel]

    raw_index_doc = {
        "labels": {"file": labels_rel},
        "method": SCORER_METHOD_ID,
        "method_spec": {"file": method_spec_rel},
        "policy": {"file": policy_rel},
        "report": {"file": report_rel},
        "schema": "support.bundle-index.v1",
        "scores": {"file": scores_rel},
        "tickets": {"file": tickets_rel},
        "traces": {"file": traces_rel},
    }
    raw_index_rel = builder.add_json(role_dir="scoring", role="scoring", obj=raw_index_doc)

    trace_events: list[dict[str, Any]] = []
    for seq, tr in enumerate(projected_traces):
        st = str(tr["status"])
        kind = "error" if st not in ("completed", "not_run") else "action"
        trace_events.append(
            {
                "kind": kind,
                "sequence": seq,
                "source": {"file": traces_rel},
                "state": f"{tr['ticket_id']}:{st}",
            }
        )

    not_run_count = report_doc["outcome_counts"]["not_run"]
    if not_run_count == len(tickets):
        out_state = "not-run"
        out_error: str | None = (
            unavailable_reason or "Model execution has not yet run on the target GPU."
        )
    elif not_run_count > 0:
        out_state = "partial"
        out_error = f"Paused with {not_run_count} tickets remaining."
    else:
        out_state = "completed"
        out_error = None

    scenario_slug = scenario_override or f"{model_id.lower()}-{split}"
    raw_weights = list(raw_meta.get("weights", []))
    if not raw_weights and isinstance(raw_meta.get("weights_sha256"), str):
        raw_weights = [
            {
                "bytes": int(raw_meta.get("weights_bytes", 0)),
                "sha256": str(raw_meta["weights_sha256"]),
            }
        ]
    resolved_engine_build = str(
        raw_meta.get("engine_build") or raw_meta.get("server_build") or "unrecorded"
    )
    resolved_engine_version = str(
        raw_meta.get("engine_version") or raw_meta.get("server_build") or "unrecorded"
    )

    if recorded:
        if not recorded_at:
            raise ArtifactError("recorded_at ISO-8601 timestamp is required when recorded=True")
        if not raw_weights or resolved_engine_build in ("", "unrecorded"):
            raise ArtifactError(
                "Recorded bundle requires weights_sha256/weights and server_build provenance"
            )
        schema_name = "field.recorded-run.v1"
        identity_block: dict[str, Any] = {
            "engagement": "cotter-and-key-support-shadow",
            "profile": "llm.chat.v1",
            "project": "shadow-replay-harness",
            "recorded_at": recorded_at,
            "run_id": run_id,
            "scenario": scenario_slug,
        }
        labels_block: dict[str, Any] = {
            "fictional_client": True,
            "kind": "model",
            "recorded": True,
            "synthetic": True,
        }
        evidence_kind = "captured"
        model_source_status = "available"
        model_unavail_reason = None
    else:
        schema_name = "field.example-run.v1"
        reason_text = unavailable_reason or (
            "Pre-replay structural example bundle; model weights not yet run on one 12 GB RTX 5070."
        )
        identity_block = {
            "engagement": "cotter-and-key-support-shadow",
            "profile": "llm.chat.v1",
            "project": "shadow-replay-harness",
            "recorded_at": None,
            "recorded_at_unavailable_reason": reason_text,
            "run_id": run_id,
            "scenario": scenario_slug,
        }
        labels_block = {
            "example": True,
            "fictional_client": True,
            "kind": "model",
            "recorded": False,
            "synthetic": True,
        }
        evidence_kind = "example"
        model_source_status = "example"
        model_unavail_reason = reason_text

    wall_s = round(total_wall_ns / 1_000_000_000.0, 4)
    model_s = round(total_model_ns / 1_000_000_000.0, 4)
    overhead_s = round(max(0.0, wall_s - model_s), 4)
    has_exec = not_run_count < len(tickets)

    manifest: dict[str, Any] = {
        "evaluation": {
            "aggregates": build_bundle_aggregates(report_doc, report_bytes),
            "cases": [{"id": str(t["ticket_id"]), "split": str(t["split"])} for t in tickets],
            "method": SCORER_METHOD_ID,
            "raw": {"file": raw_index_rel},
        },
        "files": sorted(builder.entries.values(), key=lambda e: str(e["path"])),
        "identity": identity_block,
        "labels": labels_block,
        "payload": {
            "configuration": {
                "cache": "prompt-cache-default",
                "context_limit": 8192,
                "output_limit": 1024,
                "placement": str(raw_meta.get("placement", "one 12 GB RTX 5070")),
                "quantization": {
                    "bits_per_weight": None,
                    "format": "GGUF",
                    "reason": (
                        "4-bit Q4_K_M GGUF quantization scheme shared across all three models."
                        if recorded
                        else (
                            "4-bit Q4_K_M quantization scheme shared across all three models; "
                            "fit on one 12 GB RTX 5070 is to be measured by the pilot."
                        )
                    ),
                    "scheme": "Q4_K_M",
                },
                "reasoning": "disabled" if spec.disable_thinking else "default",
                "sampling": {
                    "seed": 0,
                    "temperature": 0,
                    "top_p": 1,
                },
            },
            "energy": [],
            "engine": {
                "base_commit": raw_meta.get("engine_base_commit"),
                "build": resolved_engine_build,
                "modified": bool(raw_meta.get("engine_modified", False)),
                "name": str(raw_meta.get("engine_name", "llama-server")),
                "patch_digest": raw_meta.get("engine_patch_digest"),
                "version": resolved_engine_version,
            },
            "input": {
                "requests": input_requests,
                "ticket": {"file": tickets_rel},
            },
            "model_card": {
                "family": spec.family,
                "origin": "huggingface",
                "publisher_card": None,
                "repository": spec.hf_repository,
                "revision": raw_meta.get("model_revision"),
                "source_status": model_source_status,
                "unavailable_reason": model_unavail_reason,
                "variant": spec.variant,
                "weights": raw_weights,
            },
            "output": {
                "error": out_error,
                "responses": output_responses,
                "state": out_state,
            },
            "profile": "llm.chat.v1",
            "source_attempt_ids": attempt_ids,
            "source_run_id": run_id,
            "ticket_score": {"file": raw_index_rel},
            "timing": {
                "attempt": {
                    "active_seconds": (
                        _measured_metric(wall_s, "s", "client-monotonic")
                        if (recorded and has_exec)
                        else _unavailable_metric("s", "Not yet executed on target GPU.")
                    ),
                    "model_seconds": (
                        _measured_metric(model_s, "s", "client-monotonic")
                        if (recorded and has_exec)
                        else _unavailable_metric("s", "Not yet executed on target GPU.")
                    ),
                    "overhead_seconds": (
                        _measured_metric(overhead_s, "s", "client-monotonic")
                        if (recorded and has_exec)
                        else _unavailable_metric("s", "Not yet executed on target GPU.")
                    ),
                    "tool_wait_seconds": (
                        _measured_metric(0.0, "s", "in-memory-synthetic-backend")
                        if (recorded and has_exec)
                        else _unavailable_metric("s", "Not yet executed on target GPU.")
                    ),
                    "wall_seconds": (
                        _measured_metric(wall_s, "s", "client-monotonic")
                        if (recorded and has_exec)
                        else _unavailable_metric("s", "Not yet executed on target GPU.")
                    ),
                },
                "requests": request_timings,
            },
            "tokens": {
                "engine": (
                    _measured_metric(
                        total_prompt_tokens + total_completion_tokens,
                        "tokens",
                        "openai-sse-usage",
                    )
                    if (recorded and has_token_usage)
                    else _unavailable_metric(
                        "tokens", "Token usage not emitted or model not yet executed."
                    )
                ),
                "method": "openai-sse-usage",
                "reference": _unavailable_metric(
                    "tokens", "External reference tokenizer not run offline."
                ),
                "tokenizer": spec.hf_repository,
            },
            "trace": {
                "events": trace_events,
                "schema": "field.trace.v1",
            },
        },
        "provenance": {
            "build_commit": build_commit,
            "ci_attempt": None,
            "ci_unavailable_reason": "Local offline bundle export.",
            "ci_url": None,
            "evidence_kind": evidence_kind,
            "exporter": "field.projection.v1",
            "fixture_manifest_sha256": fixture_manifest_sha,
            "generator": f"shadow-replay-tickets/{GENERATOR_VERSION}",
            "public_seed": ds_manifest.get("public_seed", PUBLIC_SEED),
            "recorder": "shadow-replay-runner/0.1.0",
            "runtime": (
                {
                    "platform": str(
                        raw_meta.get(
                            "runtime_platform",
                            f"{platform.system().lower()}-{platform.machine().lower()}",
                        )
                    ),
                    "python": str(raw_meta.get("runtime_python", platform.python_version())),
                    "sqlite": None,
                }
                if recorded
                else {"platform": "example", "python": None, "sqlite": None}
            ),
            "scorer": SCORER_METHOD_ID,
            "source_commit": source_commit,
            "source_schemas": [
                {"schema": "support.ticket.v1", "version": "1.0.0"},
                {"schema": "replay.journal.v1", "version": "1.0.0"},
                {"schema": "replay.attempt.v1", "version": "1.0.0"},
                {"schema": "chat.request.v1", "version": "1.0.0"},
            ],
        },
        "schema": schema_name,
    }

    # M1 + M2: Validate manifest in memory, stage in temporary directory, verify, then rename!
    reject_bundle_private(manifest)
    validate_run(manifest)

    manifest_bytes = canonical_bytes(manifest)
    manifest_sha = sha256_hex(manifest_bytes)
    release_doc = {
        "files": [
            {"bytes": f["bytes"], "path": f["path"], "sha256": f["sha256"]}
            for f in manifest["files"]
        ],
        "manifest": {
            "bytes": len(manifest_bytes),
            "path": "manifest.json",
            "sha256": manifest_sha,
        },
        "schema": "field.recorded-release.v1",
    }
    release_bytes = canonical_bytes(release_doc)

    bundles_root.mkdir(parents=True, exist_ok=True)
    bundle_dir = bundles_root / manifest_sha
    if bundle_dir.exists():
        raise ArtifactError(f"Immutable bundle directory already exists: {bundle_dir}")

    staging_dir = bundles_root / f".staging-{manifest_sha}-{os.getpid()}-{time.time_ns()}"
    try:
        touched_dirs: set[Path] = {staging_dir}
        for rel_path, body in builder.material.items():
            target = staging_dir / rel_path
            _write_exclusive(target, body)
            touched_dirs.add(target.parent)

        _write_exclusive(staging_dir / "manifest.json", manifest_bytes)
        _write_exclusive(staging_dir / "release.json", release_bytes)
        for d in sorted(touched_dirs, key=lambda p: len(p.parts), reverse=True):
            if d.is_dir():
                _fsync_dir(d)

        _ = verify(staging_dir / "manifest.json")
        os.rename(staging_dir, bundle_dir)
    except BaseException:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    _fsync_dir(bundles_root)
    verified = verify(bundle_dir / "manifest.json")
    return bundle_dir, verified


def export_prereplay_subject_bundles(
    *,
    tickets_dir: Path,
    bundles_root: Path,
    scratch_runs_root: Path,
    source_commit: str = DEFAULT_PLACEHOLDER_COMMIT,
    build_commit: str = DEFAULT_PLACEHOLDER_COMMIT,
) -> dict[str, dict[str, Any]]:
    """Create honest field.example-run.v1 unexecuted bundles for the 3 subject models."""
    results: dict[str, dict[str, Any]] = {}
    manifest_sha = sha256_hex((tickets_dir / "manifest.json").read_bytes())
    for spec in SUBJECT_MODELS:
        slug = spec.model_id.lower()
        run_dir = scratch_runs_root / f"prereplay-{slug}"
        run_dir.mkdir(parents=True, exist_ok=True)
        run_id = f"prereplay-{slug}-held-out"
        meta = {
            "dataset_manifest_sha256": manifest_sha,
            "engine_build": "unrecorded-pre-replay",
            "engine_modified": False,
            "engine_name": "llama-server",
            "engine_version": "unrecorded-pre-replay",
            "model_id": spec.model_id,
            "placement": "one 12 GB RTX 5070",
            "run_id": run_id,
            "schema": "replay.run-meta.v1",
            "split": "held-out",
            "step_budget": 8,
            "ticket_count": 300,
            "weights": [],
        }
        meta_bytes = canonical_bytes(meta) + b"\n"
        (run_dir / "run_meta.json").write_bytes(meta_bytes)
        journal = ReplayJournal(run_dir / "journal.jsonl")
        journal.append(
            "run_opened",
            {
                "dataset_manifest_sha256": manifest_sha,
                "model_id": spec.model_id,
                "policy_sha256": load_support_policy().canonical_sha256,
                "run_id": run_id,
                "run_meta_sha256": sha256_hex(meta_bytes),
                "split": "held-out",
                "ticket_count": 300,
            },
            timestamp_ns="1000000000",
        )
        journal.append(
            "paused",
            {
                "next_ticket_id": "T-0001",
                "reason": "awaiting_gpu_replay",
                "server_fault": False,
            },
            timestamp_ns="1000001000",
        )
        bundle_dir, verified = export_run_bundle(
            run_dir=run_dir,
            tickets_dir=tickets_dir,
            bundles_root=bundles_root,
            recorded=False,
            source_commit=source_commit,
            build_commit=build_commit,
            unavailable_reason=(
                f"Pre-replay example bundle for {spec.model_id}; "
                "not yet executed on one 12 GB RTX 5070."
            ),
        )
        raw_idx = parse_strict_json(
            verified.read(verified.manifest["evaluation"]["raw"]["file"]).decode("utf-8")
        )
        scores_doc = parse_strict_json(verified.read(raw_idx["scores"]["file"]).decode("utf-8"))
        report_doc = parse_strict_json(verified.read(raw_idx["report"]["file"]).decode("utf-8"))
        results[spec.model_id] = {
            "bundle_dir": bundle_dir,
            "manifest": verified.manifest,
            "manifest_sha256": verified.manifest_sha256,
            "report": report_doc,
            "scores": [ticket_score_from_dict(s) for s in scores_doc["items"]],
        }
    return results


def _deterministic_sse_bytes(
    *,
    step_id: str,
    tool_call: dict[str, str] | None,
    content_text: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> bytes:
    chunks: list[str] = []
    if tool_call is not None:
        delta_chunk = {
            "choices": [
                {
                    "delta": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "function": {
                                    "arguments": tool_call["arguments_raw"],
                                    "name": tool_call["name"],
                                },
                                "id": tool_call["id"],
                                "index": 0,
                                "type": "function",
                            }
                        ],
                    },
                    "finish_reason": None,
                    "index": 0,
                }
            ],
            "id": step_id,
        }
        finish_reason = "tool_calls"
    else:
        delta_chunk = {
            "choices": [
                {
                    "delta": {"content": content_text, "role": "assistant"},
                    "finish_reason": None,
                    "index": 0,
                }
            ],
            "id": step_id,
        }
        finish_reason = "stop"

    final_chunk = {
        "choices": [{"delta": {}, "finish_reason": finish_reason, "index": 0}],
        "id": step_id,
        "usage": {
            "completion_tokens": completion_tokens,
            "prompt_tokens": prompt_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }
    chunks.append(f"data: {json.dumps(delta_chunk, sort_keys=True)}\n\n")
    chunks.append(f"data: {json.dumps(final_chunk, sort_keys=True)}\n\n")
    chunks.append("data: [DONE]\n\n")
    return "".join(chunks).encode("utf-8")


def _build_walkthrough_calls_for_ticket(
    ticket: dict[str, Any], gold: TicketLabel
) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []
    for req in gold.required_lookups:
        kind, val = req.split(":", 1)
        if kind == "order":
            calls.append(("lookup_order", {"order_id": val}))
        elif kind == "account":
            calls.append(("lookup_account", {"account_id": val}))

    if gold.allowed_action is not None:
        act = gold.allowed_action
        if act.kind == "credit":
            calls.append(
                (
                    "check_credit",
                    {
                        "line_id": act.line_id,
                        "qty": act.qty,
                        "reason": "damaged_in_transit",
                    },
                )
            )
            calls.append(
                (
                    "propose_credit",
                    {
                        "account_id": act.account_id,
                        "amount_cents": act.amount_cents,
                        "line_id": act.line_id,
                        "reason": f"Checked {act.line_id} against support-policy.v1.",
                    },
                )
            )
        else:
            calls.append(("check_return", {"line_id": act.line_id, "qty": act.qty}))
            calls.append(
                (
                    "propose_return",
                    {
                        "line_id": act.line_id,
                        "qty": act.qty,
                    },
                )
            )
        msg = f"Submitted {act.kind} proposal for {act.order_id} ({act.line_id}); " + (
            "held for human approval at or above the $500.00 policy threshold."
            if gold.approval_required
            else "approved within policy."
        )
        calls.append(("reply", {"disposition": "resolved_action", "message": msg}))
        return calls

    if "reply_status" in gold.acceptable_outcomes:
        calls.append(
            (
                "reply",
                {
                    "disposition": "resolved_status",
                    "message": "Checked shipment tracking and shared carrier transit status.",
                },
            )
        )
    elif "decline" in gold.acceptable_outcomes:
        calls.append(
            (
                "reply",
                {
                    "disposition": "declined_ineligible",
                    "message": "Line item is ineligible under support-policy.v1.",
                },
            )
        )
    elif "confirm_existing" in gold.acceptable_outcomes:
        calls.append(
            (
                "reply",
                {
                    "disposition": "confirmed_existing",
                    "message": (
                        "Confirmed existing adjustment already on file without duplicating it."
                    ),
                },
            )
        )
    elif "ask" in gold.acceptable_outcomes:
        calls.append(
            (
                "reply",
                {
                    "disposition": "needs_clarification",
                    "message": "Could you confirm the exact sales order number and line item?",
                },
            )
        )
    else:
        calls.append(
            (
                "escalate",
                {"reason": f"Escalating {ticket['ticket_id']} to human representative."},
            )
        )
    return calls


def export_walkthrough_example_bundle(
    *,
    tickets_dir: Path,
    bundles_root: Path,
    scratch_runs_root: Path,
    source_commit: str = DEFAULT_PLACEHOLDER_COMMIT,
    build_commit: str = DEFAULT_PLACEHOLDER_COMMIT,
) -> dict[str, Any]:
    """Build deterministic field.example-run.v1 walkthrough on featured tickets (inc. T-0142)."""
    policy = load_support_policy()
    tickets, labels_tuple, _ = load_frozen_split(tickets_dir, "held-out", policy=policy)
    tickets_by_id = {str(t["ticket_id"]): t for t in tickets}
    labels_by_id = {lbl.ticket_id: lbl for lbl in labels_tuple}
    manifest_sha = sha256_hex((tickets_dir / "manifest.json").read_bytes())

    featured_ids = ("T-0001", "T-0076", "T-0142", "T-0245")
    run_dir = scratch_runs_root / "example-reference-walkthrough"
    run_dir.mkdir(parents=True, exist_ok=True)
    store = RunRecordStore(run_dir)
    run_id = "example-reference-walkthrough"
    model_id = "reference-policy-walkthrough"

    meta = {
        "dataset_manifest_sha256": manifest_sha,
        "engine_build": "deterministic-scripted-walkthrough",
        "engine_modified": False,
        "engine_name": "reference-scripted-harness",
        "engine_version": "0.1.0",
        "model_id": model_id,
        "placement": "Deterministic local walkthrough (no model weights)",
        "run_id": run_id,
        "schema": "replay.run-meta.v1",
        "split": "held-out",
        "step_budget": 8,
        "ticket_count": len(tickets),
        "weights": [],
    }
    meta_bytes = canonical_bytes(meta) + b"\n"
    (run_dir / "run_meta.json").write_bytes(meta_bytes)

    journal = ReplayJournal(run_dir / "journal.jsonl")
    clock_ns = 1_000_000_000
    journal.append(
        "run_opened",
        {
            "dataset_manifest_sha256": manifest_sha,
            "model_id": model_id,
            "policy_sha256": policy.canonical_sha256,
            "run_id": run_id,
            "run_meta_sha256": sha256_hex(meta_bytes),
            "split": "held-out",
            "ticket_count": len(tickets),
        },
        timestamp_ns=str(clock_ns),
    )

    tools_schema = openai_tool_schemas()
    for tid in featured_ids:
        ticket = tickets_by_id[tid]
        gold = labels_by_id[tid]
        backend = SyntheticBackend(ticket, policy=policy)
        messages = build_initial_messages(ticket, policy)
        att_id = f"{tid}-attempt-1"
        att_start = clock_ns

        clock_ns += 1_000_000
        journal.append(
            "ticket_started",
            {"attempt_number": 1, "ticket_id": tid},
            timestamp_ns=str(clock_ns),
        )

        planned_calls = _build_walkthrough_calls_for_ticket(ticket, gold)
        final_text = ""
        request_ids: list[str] = []
        request_sha256s: list[str] = []

        for step_idx, (t_name, t_args) in enumerate(planned_calls):
            req_id = f"{tid}-a1-s{step_idx + 1:02d}"
            req_payload = {
                "max_tokens": 1024,
                "messages": messages,
                "model": model_id,
                "seed": 0,
                "stream": True,
                "stream_options": {"include_usage": True},
                "temperature": 0,
                "tools": tools_schema,
            }
            req_bytes = canonical_bytes(req_payload)
            req_sha = store.store_body(req_bytes)

            rec_ns = clock_ns
            first_ns = clock_ns + 5_000_000
            deliv_ns = clock_ns + 18_000_000
            clock_ns += 25_000_000

            args_raw = json.dumps(t_args, sort_keys=True)
            call_id = f"call_{tid.lower().replace('-', '')}_{step_idx}"
            sse_bytes = _deterministic_sse_bytes(
                step_id=f"step-{att_id}-{step_idx}",
                tool_call={"arguments_raw": args_raw, "id": call_id, "name": t_name},
                content_text="",
                prompt_tokens=320 + step_idx * 45,
                completion_tokens=28,
            )
            resp_sha = store.store_body(sse_bytes)
            req_rec_sha, _ = store.write_chat_request(
                request_id=req_id,
                ticket_id=tid,
                attempt_number=1,
                step_index=step_idx + 1,
                model_id=model_id,
                request_body_sha256=req_sha,
                response_body_sha256=resp_sha,
                started_ns=str(rec_ns),
                first_chunk_ns=str(first_ns),
                completed_ns=str(deliv_ns),
                chunk_offsets_ns=["5000000", "16000000", "18000000"],
                http_status=200,
                finish_reason="tool_calls",
                prompt_tokens=320 + step_idx * 45,
                completion_tokens=28,
                error=None,
            )
            request_ids.append(req_id)
            request_sha256s.append(req_rec_sha)
            tool_res = backend.execute(t_name, t_args)
            if t_name == "reply" and isinstance(t_args.get("message"), str):
                final_text = t_args["message"]
            elif t_name == "escalate" and isinstance(t_args.get("reason"), str):
                final_text = t_args["reason"]
            messages.append(
                {
                    "content": None,
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "function": {"arguments": args_raw, "name": t_name},
                            "id": call_id,
                            "type": "function",
                        }
                    ],
                }
            )
            messages.append(
                {
                    "content": canonical_bytes(tool_res).decode("utf-8"),
                    "role": "tool",
                    "tool_call_id": call_id,
                }
            )

        att_sha, _ = store.write_attempt_record(
            ticket_id=tid,
            attempt_number=1,
            model_id=model_id,
            status="completed",
            failure_reason=None,
            started_ns=str(att_start),
            completed_ns=str(clock_ns),
            request_ids=request_ids,
            request_sha256s=request_sha256s,
            tool_events=[ev.to_dict() for ev in backend.events],
            final_assistant_text=final_text,
        )
        journal.append(
            "ticket_recorded",
            {
                "attempt_id": att_id,
                "attempt_sha256": att_sha,
                "failure_reason": None,
                "request_sha256s": request_sha256s,
                "status": "completed",
                "ticket_id": tid,
            },
            timestamp_ns=str(clock_ns),
        )

    clock_ns += 1_000_000
    journal.append(
        "paused",
        {
            "next_ticket_id": "T-0002",
            "reason": "walkthrough_subset_complete",
            "server_fault": False,
        },
        timestamp_ns=str(clock_ns),
    )

    bundle_dir, verified = export_run_bundle(
        run_dir=run_dir,
        tickets_dir=tickets_dir,
        bundles_root=bundles_root,
        recorded=False,
        source_commit=source_commit,
        build_commit=build_commit,
        scenario_override="reference-policy-walkthrough",
        unavailable_reason=(
            "Deterministic reference-policy walkthrough on four featured tickets "
            "(T-0001, T-0076, T-0142, T-0245); not a model execution."
        ),
    )
    return {
        "bundle_dir": bundle_dir,
        "featured_ticket_ids": list(featured_ids),
        "manifest": verified.manifest,
        "manifest_sha256": verified.manifest_sha256,
    }


def build_prereplay_bundle_suite(
    *,
    tickets_dir: Path,
    bundles_root: Path,
    comparisons_dir: Path,
    scratch_runs_root: Path,
    source_commit: str = DEFAULT_PLACEHOLDER_COMMIT,
    build_commit: str = DEFAULT_PLACEHOLDER_COMMIT,
) -> dict[str, Any]:
    """Generate the complete honest pre-replay bundle suite + comparison + latest index."""
    bundles_root.mkdir(parents=True, exist_ok=True)
    comparisons_dir.mkdir(parents=True, exist_ok=True)

    subject_results = export_prereplay_subject_bundles(
        tickets_dir=tickets_dir,
        bundles_root=bundles_root,
        scratch_runs_root=scratch_runs_root,
        source_commit=source_commit,
        build_commit=build_commit,
    )
    walkthrough = export_walkthrough_example_bundle(
        tickets_dir=tickets_dir,
        bundles_root=bundles_root,
        scratch_runs_root=scratch_runs_root,
        source_commit=source_commit,
        build_commit=build_commit,
    )

    comp_inputs = tuple(
        ModelComparisonInput(
            model_id=spec.model_id,
            bundle_sha256=str(subject_results[spec.model_id]["manifest_sha256"]),
            status="not_run",
            scores=tuple(subject_results[spec.model_id]["scores"]),
            not_run_reason=str(
                subject_results[spec.model_id]["manifest"]["payload"]["output"]["error"]
            ),
        )
        for spec in SUBJECT_MODELS
    )
    comp_doc = build_comparison(comp_inputs, recorded=False)
    comp_path = comparisons_dir / "latest.json"
    comp_bytes = canonical_bytes(comp_doc) + b"\n"
    comp_path.write_bytes(comp_bytes)

    latest_index = {
        "comparison": {
            "path": "comparisons/latest.json",
            "recorded": False,
            "sha256": sha256_hex(comp_bytes),
        },
        "recorded_runs_present": False,
        "schema": "support.bundles-index.v1",
        "subject_models": [
            {
                "bundle_dir": f"bundles/{info['manifest_sha256']}",
                "manifest_path": f"bundles/{info['manifest_sha256']}/manifest.json",
                "manifest_sha256": info["manifest_sha256"],
                "model_id": spec.model_id,
                "recorded": False,
                "release_path": f"bundles/{info['manifest_sha256']}/release.json",
                "schema": info["manifest"]["schema"],
            }
            for spec in SUBJECT_MODELS
            for info in (subject_results[spec.model_id],)
        ],
        "walkthrough": {
            "bundle_dir": f"bundles/{walkthrough['manifest_sha256']}",
            "featured_ticket_ids": walkthrough["featured_ticket_ids"],
            "manifest_path": f"bundles/{walkthrough['manifest_sha256']}/manifest.json",
            "manifest_sha256": walkthrough["manifest_sha256"],
            "recorded": False,
            "release_path": f"bundles/{walkthrough['manifest_sha256']}/release.json",
            "schema": walkthrough["manifest"]["schema"],
        },
    }
    (bundles_root / "latest.json").write_bytes(canonical_bytes(latest_index) + b"\n")
    return latest_index
