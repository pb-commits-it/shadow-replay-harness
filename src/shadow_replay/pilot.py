"""10-ticket development-split pilot runner and no-GPU dry-run suite (never touches held-out)."""

from __future__ import annotations

import json
import statistics
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.agent.prompt import SUBJECT_MODELS, SUBJECT_MODELS_BY_ID, build_initial_messages
from shadow_replay.backend import openai_tool_schemas
from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    parse_strict_json,
    sha256_hex,
)
from shadow_replay.commitments import PILOT_TICKET_COUNT, verify_commitments
from shadow_replay.runner.guard import HostSafetyGuard, ServerLifecycleHooks
from shadow_replay.runner.journal import reconstruct_journal_state
from shadow_replay.runner.records import RunRecordStore
from shadow_replay.runner.run import DEFAULT_STEP_BUDGET, run_model_replay
from shadow_replay.tickets.generator import load_frozen_split


def select_longest_development_tickets(
    tickets_dir: Path,
    *,
    count: int = PILOT_TICKET_COUNT,
    policy: SupportPolicyV1 | None = None,
) -> list[dict[str, Any]]:
    """Return the `count` development-split tickets with the longest customer messages."""
    if count <= 0:
        raise ValueError("Pilot ticket count must be positive")
    active_policy = policy or load_support_policy()
    dev_tickets, _, _ = load_frozen_split(tickets_dir, "development", policy=active_policy)
    for t in dev_tickets:
        if t.get("split") != "development":
            raise ArtifactError("Refusing to select non-development ticket for pilot")
    ranked = sorted(
        dev_tickets,
        key=lambda t: (-len(str(t["agent_input"]["message"])), str(t["ticket_id"])),
    )
    return ranked[:count]


def _summarize_pilot_attempts(pilot_dir: Path) -> dict[str, Any]:
    store = RunRecordStore(pilot_dir)
    state = reconstruct_journal_state(pilot_dir / "journal.jsonl")
    ticket_durations_s: list[float] = []
    max_steps = 0
    total_completion_tokens = 0
    total_decode_ns = 0
    fit_failures: list[str] = []

    final_attempt_shas = list(state.completed_tickets.values()) + list(
        state.not_run_tickets.values()
    )
    consumed_req_shas: list[str] = []
    for att_sha in final_attempt_shas:
        att = store.read_attempt_record(att_sha)
        dur_ns = max(0, int(att["completed_ns"]) - int(att["started_ns"]))
        ticket_durations_s.append(round(dur_ns / 1_000_000_000.0, 6))
        req_shas = [str(s) for s in att.get("request_sha256s", [])]
        max_steps = max(max_steps, len(req_shas))
        consumed_req_shas.extend(req_shas)
        reason = att.get("failure_reason")
        if isinstance(reason, str) and (
            "http_400" in reason
            or "http_413" in reason
            or "http_507" in reason
            or "out of memory" in reason.lower()
            or "context" in reason.lower()
        ):
            fit_failures.append(reason)

    # Also check any interrupted attempt records (e.g. HTTP 507 OOM server_fault during pilot).
    attempts_dir = pilot_dir / "attempts"
    if attempts_dir.is_dir():
        for att_file in sorted(attempts_dir.glob("*.json")):
            att_doc = parse_strict_json(att_file.read_text(encoding="utf-8"))
            if isinstance(att_doc, dict) and att_doc.get("status") == "interrupted":
                reason = att_doc.get("failure_reason")
                if isinstance(reason, str) and (
                    "http_400" in reason
                    or "http_413" in reason
                    or "http_507" in reason
                    or "507" in reason
                    or "out of memory" in reason.lower()
                    or "context" in reason.lower()
                ):
                    fit_failures.append(reason)

    for req_sha in consumed_req_shas:
        req = store.read_chat_request(req_sha)
        c_tok = req.get("completion_tokens")
        if isinstance(c_tok, int) and c_tok > 0 and req.get("completed_ns") is not None:
            total_completion_tokens += c_tok
            s_ns = int(req["started_ns"])
            e_ns = int(req["completed_ns"])
            total_decode_ns += max(1, e_ns - s_ns)

    tps = (
        round(total_completion_tokens / (total_decode_ns / 1_000_000_000.0), 3)
        if total_completion_tokens > 0 and total_decode_ns > 0
        else None
    )
    return {
        "fit_failures": fit_failures,
        "max_steps_observed": max_steps,
        "max_ticket_seconds": max(ticket_durations_s) if ticket_durations_s else 0.0,
        "median_ticket_seconds": (
            round(statistics.median(ticket_durations_s), 6) if ticket_durations_s else 0.0
        ),
        "tokens_per_second": tps,
    }


def run_development_pilot(
    *,
    pilot_dir: Path,
    tickets_dir: Path,
    model_id: str,
    endpoint_url: str,
    commitments_path: Path | None = None,
    guard: HostSafetyGuard | None = None,
    hooks: ServerLifecycleHooks | None = None,
    step_budget: int = DEFAULT_STEP_BUDGET,
    count: int = PILOT_TICKET_COUNT,
) -> dict[str, Any]:
    """Execute the 10-ticket development-split fit/throughput pilot."""
    policy = load_support_policy()
    commitments_sha256: str | None = None
    if commitments_path is not None:
        verified = verify_commitments(commitments_path, tickets_dir)
        commitments_sha256 = sha256_hex(commitments_path.read_bytes())
        committed_models = {str(m["model_id"]) for m in verified["models"]}
        if model_id not in committed_models:
            raise ArtifactError(f"Pilot model {model_id!r} not in commitments")

    selected = select_longest_development_tickets(tickets_dir, count=count, policy=policy)
    manifest_sha = sha256_hex((tickets_dir / "manifest.json").read_bytes())
    tools = openai_tool_schemas()
    spec = SUBJECT_MODELS_BY_ID.get(model_id)
    disable_thinking = spec.disable_thinking if spec is not None else False
    rendered_request_sizes = []
    for t in selected:
        wire_req: dict[str, Any] = {
            "max_tokens": 1024,
            "messages": build_initial_messages(t, policy),
            "model": model_id,
            "seed": 0,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": 0,
            "tools": tools,
        }
        if disable_thinking:
            wire_req["chat_template_kwargs"] = {"enable_thinking": False}
        rendered_request_sizes.append(len(canonical_bytes(wire_req)))

    if hooks is not None:
        hooks.run_start()
        ok, detail = hooks.check_ready()
        if not ok:
            hooks.run_stop()
            not_run_receipt = {
                "commitments_sha256": commitments_sha256,
                "completed_count": 0,
                "failed_final_count": 0,
                "finished": False,
                "fit_status": "not_run",
                "journal_head_sha256": None,
                "max_prompt_chars": max(len(str(t["agent_input"]["message"])) for t in selected),
                "max_rendered_request_bytes": max(rendered_request_sizes),
                "max_steps_observed": 0,
                "max_ticket_seconds": None,
                "median_ticket_seconds": None,
                "min_prompt_chars": min(len(str(t["agent_input"]["message"])) for t in selected),
                "min_rendered_request_bytes": min(rendered_request_sizes),
                "model_id": model_id,
                "not_run_reason": f"server_readiness_failed:{detail}",
                "paused_reason": None,
                "schema": "support.pilot-receipt.v1",
                "selected_ticket_ids": [str(t["ticket_id"]) for t in selected],
                "split": "development",
                "status": "not_run",
                "tokens_per_second": None,
            }
            pilot_dir.mkdir(parents=True, exist_ok=True)
            (pilot_dir / "pilot_receipt.json").write_bytes(canonical_bytes(not_run_receipt) + b"\n")
            return not_run_receipt

    try:
        summary = run_model_replay(
            run_dir=pilot_dir,
            model_id=model_id,
            endpoint_url=endpoint_url,
            tickets=tuple(selected),
            dataset_manifest_sha256=manifest_sha,
            policy=policy,
            step_budget=step_budget,
            pause_check=guard.check_boundary if guard is not None else None,
            commitments_path=commitments_path,
            tickets_dir=tickets_dir if commitments_path is not None else None,
        )
    finally:
        if hooks is not None:
            hooks.run_stop()

    metrics = _summarize_pilot_attempts(pilot_dir)
    unfit = summary.status == "server_fault" or bool(metrics["fit_failures"])
    if unfit:
        fit_status = "not_run"
        not_run_reason: str | None = (
            metrics["fit_failures"][0]
            if metrics["fit_failures"]
            else (summary.paused_reason or "server_fault_during_pilot")
        )
    else:
        fit_status = "fits"
        not_run_reason = None

    receipt = {
        "commitments_sha256": commitments_sha256,
        "completed_count": summary.completed_count,
        "failed_final_count": summary.failed_final_count,
        "finished": summary.status == "finished" and not unfit,
        "fit_status": fit_status,
        "journal_head_sha256": summary.journal_head_sha256,
        "max_prompt_chars": max(len(str(t["agent_input"]["message"])) for t in selected),
        "max_rendered_request_bytes": max(rendered_request_sizes),
        "max_steps_observed": metrics["max_steps_observed"],
        "max_ticket_seconds": metrics["max_ticket_seconds"],
        "median_ticket_seconds": metrics["median_ticket_seconds"],
        "min_prompt_chars": min(len(str(t["agent_input"]["message"])) for t in selected),
        "min_rendered_request_bytes": min(rendered_request_sizes),
        "model_id": model_id,
        "not_run_reason": not_run_reason,
        "paused_reason": summary.paused_reason,
        "schema": "support.pilot-receipt.v1",
        "selected_ticket_ids": [str(t["ticket_id"]) for t in selected],
        "split": "development",
        "status": "not_run" if unfit else summary.status,
        "tokens_per_second": metrics["tokens_per_second"],
    }
    (pilot_dir / "pilot_receipt.json").write_bytes(canonical_bytes(receipt) + b"\n")
    return receipt


def run_dryrun_pilot_suite(
    *,
    pilot_root: Path,
    tickets_dir: Path,
    commitments_path: Path,
    simulate_unfit_reasons: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run the 10-longest-dev-tickets × 3-models pilot as a dry run against loopback (no GPU)."""
    verified = verify_commitments(commitments_path, tickets_dir)
    unfit_map = dict(simulate_unfit_reasons or {})

    class _DryRunHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            req_model = str(body.get("model", ""))
            if req_model in unfit_map:
                self.send_response(507)
                self.end_headers()
                self.wfile.write(unfit_map[req_model].encode("utf-8"))
                return

            has_tool_reply = any(m.get("role") == "tool" for m in body.get("messages", []))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if not has_tool_reply:
                c1 = {
                    "choices": [
                        {
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "function": {
                                            "arguments": '{"reason":"dryrun_pilot_escalate"}',
                                            "name": "escalate",
                                        },
                                        "id": "call_dry0",
                                        "index": 0,
                                        "type": "function",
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
                    "usage": {"completion_tokens": 16, "prompt_tokens": 310},
                }
            else:
                c1 = {
                    "choices": [
                        {
                            "delta": {"content": "Dry-run pilot complete.", "role": "assistant"},
                            "finish_reason": None,
                            "index": 0,
                        }
                    ]
                }
                c2 = {
                    "choices": [{"delta": {}, "finish_reason": "stop", "index": 0}],
                    "usage": {"completion_tokens": 12, "prompt_tokens": 340},
                }
            self.wfile.write(f"data: {json.dumps(c1)}\n\n".encode())
            self.wfile.write(f"data: {json.dumps(c2)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, format: str, *args: object) -> None:
            return

    guard = HostSafetyGuard(enforce_backup_window=False, require_meminfo=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _DryRunHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    model_receipts: list[dict[str, Any]] = []
    try:
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        for spec in SUBJECT_MODELS:
            sub_dir = pilot_root / spec.model_id.lower()
            rec = run_development_pilot(
                pilot_dir=sub_dir,
                tickets_dir=tickets_dir,
                model_id=spec.model_id,
                endpoint_url=base_url,
                commitments_path=commitments_path,
                guard=guard,
            )
            model_receipts.append(rec)
    finally:
        server.shutdown()
        server.server_close()

    suite_doc = {
        "commitments_sha256": sha256_hex(commitments_path.read_bytes()),
        "dry_run": True,
        "gpu_used": False,
        "hardware_target": verified["hardware_target"],
        "models": model_receipts,
        "pilot_rule_sha256": verified["pilot_rule_sha256"],
        "schema": "support.pilot-suite-receipt.v1",
        "selected_ticket_ids": verified["pilot_rule"]["selected_ticket_ids"],
        "split": "development",
        "ticket_count": PILOT_TICKET_COUNT,
    }
    pilot_root.mkdir(parents=True, exist_ok=True)
    (pilot_root / "pilot_suite_receipt.json").write_bytes(canonical_bytes(suite_doc) + b"\n")
    return suite_doc
