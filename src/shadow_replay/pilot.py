"""10-ticket development-split pilot runner and no-GPU dry-run suite (never touches held-out)."""

from __future__ import annotations

import json
import statistics
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from shadow_replay.agent.policy import load_support_policy
from shadow_replay.agent.prompt import SUBJECT_MODELS, SUBJECT_MODELS_BY_ID, build_initial_messages
from shadow_replay.backend import openai_tool_schemas
from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    parse_strict_json,
    sha256_hex,
)
from shadow_replay.commitments import (
    PILOT_TICKET_COUNT,
    is_valid_sha256_hex,
    select_longest_development_tickets,
    verify_commitments,
)
from shadow_replay.runner.guard import (
    HostSafetyGuard,
    ServerLifecycleHooks,
    release_gpu_lock,
    try_acquire_gpu_lock,
)
from shadow_replay.runner.journal import reconstruct_journal_state
from shadow_replay.runner.records import RunRecordStore
from shadow_replay.runner.run import DEFAULT_STEP_BUDGET, run_model_replay

__all__ = [
    "run_development_pilot",
    "run_dryrun_pilot_suite",
    "select_longest_development_tickets",
]

_FIT_ERROR_CODES: frozenset[str] = frozenset(
    {
        "context_length_exceeded",
        "exceed_context_size_error",
        "insufficient_storage",
        "out_of_memory",
    }
)


def _classify_request_fit_failure(store: RunRecordStore, req_doc: dict[str, Any]) -> str | None:
    """Classify structured VRAM/OOM or context-overflow errors from chat.request.v1."""
    status = req_doc.get("http_status")
    if status not in (400, 413, 507):
        return None

    resp_sha = req_doc.get("response_body_sha256")
    body_text = ""
    if isinstance(resp_sha, str):
        body_text = store.read_body(resp_sha).decode("utf-8", errors="replace").strip()

    if status in (413, 507):
        detail = body_text[:200] if body_text else "oom_or_payload_too_large"
        return f"http_{status}:{detail}"

    # For HTTP 400, require structured or explicit context/KV-cache overflow evidence (S5)
    try:
        parsed = parse_strict_json(body_text) if body_text else None
    except Exception:
        parsed = None
    if isinstance(parsed, dict):
        err_obj = parsed.get("error")
        if isinstance(err_obj, dict):
            raw_type = err_obj.get("type")
            raw_code = err_obj.get("code")
            label = (
                str(raw_type)
                if isinstance(raw_type, str) and raw_type
                else (str(raw_code) if raw_code is not None else "")
            ).lower()
            msg = str(err_obj.get("message") or "")
            if label in _FIT_ERROR_CODES or any(
                kw in msg.lower() for kw in ("context length", "context size", "kv cache", "memory")
            ):
                suffix = f"{label}:{msg[:120]}" if (label and msg) else (label or msg[:160])
                return f"http_400:{suffix}"
        elif isinstance(err_obj, str) and (
            err_obj.lower() in _FIT_ERROR_CODES
            or any(
                kw in err_obj.lower()
                for kw in ("context_length", "context size", "kv cache", "out of memory")
            )
        ):
            return f"http_400:{err_obj[:160]}"
    lower_body = body_text.lower()
    if any(
        kw in lower_body
        for kw in ("context_length_exceeded", "exceed_context_size", "out of memory", "kv cache")
    ):
        return f"http_400:{body_text[:160]}"
    return None


def _summarize_pilot_attempts(pilot_dir: Path) -> dict[str, Any]:
    store = RunRecordStore(pilot_dir)
    state = reconstruct_journal_state(pilot_dir / "journal.jsonl")
    ticket_durations_s: list[float] = []
    max_steps = 0
    total_completion_tokens = 0
    total_decode_ns = 0
    fit_failures: list[str] = []
    http_or_transport_errors: list[str] = []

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
        if not req_shas:
            http_or_transport_errors.append("no_requests_executed")
        att_reason = att.get("failure_reason")
        for r_sha in req_shas:
            req_doc = store.read_chat_request(r_sha)
            fit_err = _classify_request_fit_failure(store, req_doc)
            if fit_err is not None:
                fit_failures.append(fit_err)
            elif req_doc.get("http_status") != 200:
                http_or_transport_errors.append(f"http_{req_doc.get('http_status')}")
        if (
            isinstance(att_reason, str)
            and att_reason.startswith("http_")
            and not fit_failures
            and not http_or_transport_errors
        ):
            http_or_transport_errors.append(att_reason)

    # If the run halted before finishing (e.g. HTTP 507 server_fault), inspect only the
    # last interrupted entry so superseded transient faults never poison completed runs (S5).
    if not state.finished:
        interrupted_entries = [e for e in state.entries if e.get("event") == "ticket_interrupted"]
        if interrupted_entries:
            last_int = interrupted_entries[-1]["payload"]
            int_tid = str(last_int.get("ticket_id", ""))
            if int_tid not in state.completed_tickets:
                for r_sha in last_int.get("request_sha256s", []):
                    req_doc = store.read_chat_request(str(r_sha))
                    fit_err = _classify_request_fit_failure(store, req_doc)
                    if fit_err is not None:
                        fit_failures.append(fit_err)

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
        "http_or_transport_errors": http_or_transport_errors,
        "max_steps_observed": max_steps,
        "max_ticket_seconds": max(ticket_durations_s) if ticket_durations_s else None,
        "median_ticket_seconds": (
            round(statistics.median(ticket_durations_s), 6) if ticket_durations_s else None
        ),
        "tokens_per_second": tps,
    }


def run_development_pilot(
    *,
    pilot_dir: Path,
    tickets_dir: Path,
    model_id: str,
    endpoint_url: str,
    commitments_path: Path,
    weights_sha256: str | None = None,
    dry_run: bool = False,
    guard: HostSafetyGuard | None = None,
    hooks: ServerLifecycleHooks | None = None,
    gpu_lock_path: Path | None = None,
    step_budget: int = DEFAULT_STEP_BUDGET,
    count: int = PILOT_TICKET_COUNT,
) -> dict[str, Any]:
    """Execute the 10-ticket development-split fit/throughput pilot."""
    if commitments_path is None:
        raise ArtifactError("Pilot refuses to start without commitments_path")

    policy = load_support_policy()
    verified = verify_commitments(
        commitments_path,
        tickets_dir,
        require_pinned_model=model_id if not dry_run else None,
    )
    commitments_sha256 = sha256_hex(commitments_path.read_bytes())
    committed_by_id = {str(m["model_id"]): m for m in verified["models"]}
    if model_id not in committed_by_id:
        raise ArtifactError(f"Pilot model {model_id!r} not in commitments")

    committed_w_sha = committed_by_id[model_id].get("weights_sha256")
    if not dry_run:
        if not is_valid_sha256_hex(committed_w_sha) or weights_sha256 != committed_w_sha:
            raise ArtifactError(
                f"Pilot requires weights_sha256 matching pre-registered pin for {model_id!r}"
            )
    elif committed_w_sha is not None and weights_sha256 not in (None, committed_w_sha):
        raise ArtifactError(f"Dry-run pilot weights_sha256 disagrees with pin for {model_id!r}")

    selected = select_longest_development_tickets(tickets_dir, count=count, policy=policy)
    selected_ids = [str(t["ticket_id"]) for t in selected]
    expected_ids = [str(x) for x in verified["pilot_rule"]["selected_ticket_ids"][:count]]
    if selected_ids != expected_ids:
        raise ArtifactError("Selected pilot ticket IDs disagree with pre-registered pilot_rule")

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

    if guard is not None:
        preflight_pause = guard.check_boundary()
        if preflight_pause is not None:
            paused_receipt = {
                "commitments_sha256": commitments_sha256,
                "completed_count": 0,
                "failed_final_count": 0,
                "finished": False,
                "fit_status": "incomplete",
                "journal_head_sha256": None,
                "max_prompt_chars": max(len(str(t["agent_input"]["message"])) for t in selected),
                "max_rendered_request_bytes": max(rendered_request_sizes),
                "max_steps_observed": 0,
                "max_ticket_seconds": None,
                "median_ticket_seconds": None,
                "min_prompt_chars": min(len(str(t["agent_input"]["message"])) for t in selected),
                "min_rendered_request_bytes": min(rendered_request_sizes),
                "model_id": model_id,
                "not_run_reason": None,
                "paused_reason": preflight_pause,
                "schema": "support.pilot-receipt.v1",
                "selected_ticket_ids": selected_ids,
                "split": "development",
                "status": "paused",
                "tokens_per_second": None,
            }
            pilot_dir.mkdir(parents=True, exist_ok=True)
            (pilot_dir / "pilot_receipt.json").write_bytes(canonical_bytes(paused_receipt) + b"\n")
            return paused_receipt

    lock_fh = try_acquire_gpu_lock(gpu_lock_path) if gpu_lock_path is not None else None
    if gpu_lock_path is not None and lock_fh is None:
        busy_receipt = {
            "commitments_sha256": commitments_sha256,
            "completed_count": 0,
            "failed_final_count": 0,
            "finished": False,
            "fit_status": "incomplete",
            "journal_head_sha256": None,
            "max_prompt_chars": max(len(str(t["agent_input"]["message"])) for t in selected),
            "max_rendered_request_bytes": max(rendered_request_sizes),
            "max_steps_observed": 0,
            "max_ticket_seconds": None,
            "median_ticket_seconds": None,
            "min_prompt_chars": min(len(str(t["agent_input"]["message"])) for t in selected),
            "min_rendered_request_bytes": min(rendered_request_sizes),
            "model_id": model_id,
            "not_run_reason": None,
            "paused_reason": "gpu_busy",
            "schema": "support.pilot-receipt.v1",
            "selected_ticket_ids": selected_ids,
            "split": "development",
            "status": "paused_preflight",
            "tokens_per_second": None,
        }
        pilot_dir.mkdir(parents=True, exist_ok=True)
        (pilot_dir / "pilot_receipt.json").write_bytes(canonical_bytes(busy_receipt) + b"\n")
        return busy_receipt

    try:
        try:
            if hooks is not None:
                hooks.run_start()
                ok, detail = hooks.wait_until_ready()
                if not ok:
                    not_run_receipt = {
                        "commitments_sha256": commitments_sha256,
                        "completed_count": 0,
                        "failed_final_count": 0,
                        "finished": False,
                        "fit_status": "not_run",
                        "journal_head_sha256": None,
                        "max_prompt_chars": max(
                            len(str(t["agent_input"]["message"])) for t in selected
                        ),
                        "max_rendered_request_bytes": max(rendered_request_sizes),
                        "max_steps_observed": 0,
                        "max_ticket_seconds": None,
                        "median_ticket_seconds": None,
                        "min_prompt_chars": min(
                            len(str(t["agent_input"]["message"])) for t in selected
                        ),
                        "min_rendered_request_bytes": min(rendered_request_sizes),
                        "model_id": model_id,
                        "not_run_reason": f"server_readiness_failed:{detail}",
                        "paused_reason": None,
                        "schema": "support.pilot-receipt.v1",
                        "selected_ticket_ids": selected_ids,
                        "split": "development",
                        "status": "not_run",
                        "tokens_per_second": None,
                    }
                    pilot_dir.mkdir(parents=True, exist_ok=True)
                    (pilot_dir / "pilot_receipt.json").write_bytes(
                        canonical_bytes(not_run_receipt) + b"\n"
                    )
                    return not_run_receipt

            effective_weights_sha = (
                weights_sha256
                if dry_run
                else (
                    weights_sha256
                    or (str(committed_w_sha) if committed_w_sha is not None else None)
                )
            )
            summary = run_model_replay(
                run_dir=pilot_dir,
                model_id=model_id,
                endpoint_url=endpoint_url,
                tickets=tuple(selected),
                dataset_manifest_sha256=manifest_sha,
                policy=policy,
                step_budget=step_budget,
                weights_sha256=effective_weights_sha,
                pause_check=guard.check_boundary if guard is not None else None,
                mid_ticket_pause_check=guard.check_mid_ticket if guard is not None else None,
                commitments_path=commitments_path,
                tickets_dir=tickets_dir,
                dry_run=dry_run,
            )
        finally:
            if hooks is not None:
                hooks.run_stop()
    finally:
        release_gpu_lock(lock_fh)

    metrics = _summarize_pilot_attempts(pilot_dir)
    unfit = summary.status == "server_fault" or bool(metrics["fit_failures"])
    has_http_errors = bool(metrics["http_or_transport_errors"])
    all_completed = (
        not unfit
        and not has_http_errors
        and summary.status == "finished"
        and summary.completed_count == len(selected)
        and summary.failed_final_count == 0
    )

    if unfit:
        fit_status = "not_run"
        final_status = "not_run"
        not_run_reason: str | None = (
            metrics["fit_failures"][0]
            if metrics["fit_failures"]
            else (summary.paused_reason or "server_fault_during_pilot")
        )
        max_sec = None
        med_sec = None
        tps_val = None
    elif has_http_errors:
        fit_status = "error"
        final_status = "error"
        not_run_reason = str(metrics["http_or_transport_errors"][0])
        max_sec = None
        med_sec = None
        tps_val = None
    elif all_completed:
        fit_status = "fits"
        final_status = "finished"
        not_run_reason = None
        max_sec = metrics["max_ticket_seconds"]
        med_sec = metrics["median_ticket_seconds"]
        tps_val = metrics["tokens_per_second"]
    else:
        fit_status = "incomplete"
        final_status = summary.status
        not_run_reason = None
        max_sec = None
        med_sec = None
        tps_val = None

    receipt = {
        "commitments_sha256": commitments_sha256,
        "completed_count": summary.completed_count,
        "failed_final_count": summary.failed_final_count,
        "finished": all_completed,
        "fit_status": fit_status,
        "journal_head_sha256": summary.journal_head_sha256,
        "max_prompt_chars": max(len(str(t["agent_input"]["message"])) for t in selected),
        "max_rendered_request_bytes": max(rendered_request_sizes),
        "max_steps_observed": metrics["max_steps_observed"],
        "max_ticket_seconds": max_sec,
        "median_ticket_seconds": med_sec,
        "min_prompt_chars": min(len(str(t["agent_input"]["message"])) for t in selected),
        "min_rendered_request_bytes": min(rendered_request_sizes),
        "model_id": model_id,
        "not_run_reason": not_run_reason,
        "paused_reason": summary.paused_reason,
        "schema": "support.pilot-receipt.v1",
        "selected_ticket_ids": selected_ids,
        "split": "development",
        "status": final_status,
        "tokens_per_second": tps_val,
    }
    (pilot_dir / "pilot_receipt.json").write_bytes(canonical_bytes(receipt) + b"\n")
    return receipt


def run_dryrun_pilot_suite(
    *,
    pilot_root: Path,
    tickets_dir: Path,
    commitments_path: Path,
    simulate_unfit_reasons: dict[str, str] | None = None,
    gpu_lock_path: Path | None = None,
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

    guard = HostSafetyGuard(
        enforce_backup_window=False,
        require_meminfo=False,
        mem_available_fn=lambda: None,
    )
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
                dry_run=True,
                guard=guard,
                gpu_lock_path=gpu_lock_path,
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
