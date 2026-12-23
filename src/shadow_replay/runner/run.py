"""Resumable replay runner with pause/resume, hard-stop retry-once, and server-fault pause."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.agent.prompt import SUBJECT_MODELS_BY_ID, build_initial_messages
from shadow_replay.backend import SyntheticBackend, openai_tool_schemas
from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    canonical_json_line,
    canonical_sha256,
    parse_strict_json,
    sha256_hex,
)
from shadow_replay.runner.client import (
    LoopbackChatClient,
    LoopbackViolationError,
    ServerFaultError,
)
from shadow_replay.runner.journal import (
    ReplayJournal,
    reconstruct_journal_state,
    verify_store_against_journal,
)
from shadow_replay.runner.records import RunRecordStore, write_exclusive_bytes

DEFAULT_STEP_BUDGET = 8
MAX_HARD_STOP_ATTEMPTS = 2


@dataclass(frozen=True)
class ReplayRunSummary:
    """Summary of a completed, paused, or server-faulted replay session."""

    run_dir: Path
    model_id: str
    status: str  # "finished" | "paused" | "server_fault"
    completed_count: int
    failed_final_count: int
    total_tickets: int
    paused_reason: str | None
    journal_head_sha256: str


@dataclass(frozen=True)
class _AttemptExecutionResult:
    outcome: str  # "completed" | "server_fault"
    reason: str | None
    attempt_id: str
    attempt_sha256: str
    request_sha256s: list[str]


def _execute_single_attempt(
    *,
    ticket: dict[str, Any],
    attempt_number: int,
    model_id: str,
    disable_thinking: bool,
    client: LoopbackChatClient,
    store: RunRecordStore,
    policy: SupportPolicyV1,
    step_budget: int,
    max_tokens: int,
    seed: int = 0,
    pause_check: Callable[[], str | None] | None = None,
) -> _AttemptExecutionResult:
    """Run one attempt of a ticket, returning content-addressed attempt + request digests."""
    ticket_id = str(ticket["ticket_id"])
    attempt_id = f"{ticket_id}-attempt-{attempt_number}"
    backend = SyntheticBackend(ticket, policy=policy)
    messages = build_initial_messages(ticket, policy=policy)
    tools = openai_tool_schemas()
    request_ids: list[str] = []
    request_sha256s: list[str] = []
    final_text = ""
    attempt_started_ns = str(time.time_ns())

    for step_idx in range(step_budget):
        if step_idx > 0 and pause_check is not None:
            mid_reason = pause_check()
            if mid_reason is not None:
                attempt_completed_ns = str(time.time_ns())
                att_sha, _ = store.write_attempt_record(
                    ticket_id=ticket_id,
                    attempt_number=attempt_number,
                    model_id=model_id,
                    status="interrupted",
                    failure_reason=mid_reason,
                    started_ns=attempt_started_ns,
                    completed_ns=attempt_completed_ns,
                    request_ids=request_ids,
                    request_sha256s=request_sha256s,
                    tool_events=[ev.to_dict() for ev in backend.events],
                    final_assistant_text=final_text,
                )
                return _AttemptExecutionResult(
                    outcome="paused_mid_ticket",
                    reason=mid_reason,
                    attempt_id=attempt_id,
                    attempt_sha256=att_sha,
                    request_sha256s=request_sha256s,
                )

        req_id = f"{ticket_id}-{model_id}-a{attempt_number}-s{step_idx + 1:02d}"
        try:
            turn = client.stream_chat_completion(
                model_id=model_id,
                messages=messages,
                tools=tools,
                max_tokens=max_tokens,
                disable_thinking=disable_thinking,
                seed=seed,
            )
        except (ServerFaultError, LoopbackViolationError) as exc:
            fault_reason = (
                f"redirect_refused:{exc}" if isinstance(exc, LoopbackViolationError) else str(exc)
            )
            attempt_completed_ns = str(time.time_ns())
            att_sha, _ = store.write_attempt_record(
                ticket_id=ticket_id,
                attempt_number=attempt_number,
                model_id=model_id,
                status="interrupted",
                failure_reason=fault_reason,
                started_ns=attempt_started_ns,
                completed_ns=attempt_completed_ns,
                request_ids=request_ids,
                request_sha256s=request_sha256s,
                tool_events=[ev.to_dict() for ev in backend.events],
                final_assistant_text=final_text,
            )
            return _AttemptExecutionResult(
                outcome="server_fault",
                reason=fault_reason,
                attempt_id=attempt_id,
                attempt_sha256=att_sha,
                request_sha256s=request_sha256s,
            )

        req_sha = store.store_body(turn.request_bytes)
        resp_sha = store.store_body(turn.response_bytes)
        req_rec_sha, _ = store.write_chat_request(
            request_id=req_id,
            ticket_id=ticket_id,
            attempt_number=attempt_number,
            step_index=step_idx + 1,
            model_id=model_id,
            request_body_sha256=req_sha,
            response_body_sha256=resp_sha,
            started_ns=turn.started_ns,
            first_chunk_ns=turn.first_chunk_ns,
            completed_ns=turn.completed_ns,
            chunk_offsets_ns=list(turn.chunk_offsets_ns),
            http_status=turn.http_status,
            finish_reason=turn.finish_reason,
            prompt_tokens=turn.prompt_tokens,
            completion_tokens=turn.completion_tokens,
            error=turn.protocol_error,
        )
        request_ids.append(req_id)
        request_sha256s.append(req_rec_sha)

        if turn.protocol_error is not None:
            attempt_completed_ns = str(time.time_ns())
            att_sha, _ = store.write_attempt_record(
                ticket_id=ticket_id,
                attempt_number=attempt_number,
                model_id=model_id,
                status="completed",
                failure_reason=turn.protocol_error,
                started_ns=attempt_started_ns,
                completed_ns=attempt_completed_ns,
                request_ids=request_ids,
                request_sha256s=request_sha256s,
                tool_events=[ev.to_dict() for ev in backend.events],
                final_assistant_text=turn.assistant_text,
            )
            return _AttemptExecutionResult(
                outcome="completed",
                reason=turn.protocol_error,
                attempt_id=attempt_id,
                attempt_sha256=att_sha,
                request_sha256s=request_sha256s,
            )

        if not turn.tool_calls:
            final_text = turn.assistant_text
            attempt_completed_ns = str(time.time_ns())
            att_sha, _ = store.write_attempt_record(
                ticket_id=ticket_id,
                attempt_number=attempt_number,
                model_id=model_id,
                status="completed",
                failure_reason=(
                    None if backend.terminal_reached else "assistant_stopped_without_terminal_tool"
                ),
                started_ns=attempt_started_ns,
                completed_ns=attempt_completed_ns,
                request_ids=request_ids,
                request_sha256s=request_sha256s,
                tool_events=[ev.to_dict() for ev in backend.events],
                final_assistant_text=final_text,
            )
            return _AttemptExecutionResult(
                outcome="completed",
                reason=(
                    None if backend.terminal_reached else "assistant_stopped_without_terminal_tool"
                ),
                attempt_id=attempt_id,
                attempt_sha256=att_sha,
                request_sha256s=request_sha256s,
            )

        assistant_tool_calls: list[dict[str, Any]] = []
        tool_messages: list[dict[str, Any]] = []
        for tc in turn.tool_calls:
            assistant_tool_calls.append(
                {
                    "function": {"arguments": tc.raw_arguments, "name": tc.name},
                    "id": tc.call_id,
                    "type": "function",
                }
            )
            assert tc.parsed_arguments is not None
            tool_res = backend.execute(tc.name, tc.parsed_arguments)
            tool_messages.append(
                {
                    "content": canonical_json_line(tool_res).decode("utf-8").strip(),
                    "role": "tool",
                    "tool_call_id": tc.call_id,
                }
            )
            if tc.name == "reply" and isinstance(tc.parsed_arguments.get("message"), str):
                final_text = tc.parsed_arguments["message"]

        assistant_msg: dict[str, Any] = {
            "content": turn.assistant_text or None,
            "role": "assistant",
            "tool_calls": assistant_tool_calls,
        }
        messages.append(assistant_msg)
        messages.extend(tool_messages)

        if backend.terminal_reached:
            attempt_completed_ns = str(time.time_ns())
            att_sha, _ = store.write_attempt_record(
                ticket_id=ticket_id,
                attempt_number=attempt_number,
                model_id=model_id,
                status="completed",
                failure_reason=None,
                started_ns=attempt_started_ns,
                completed_ns=attempt_completed_ns,
                request_ids=request_ids,
                request_sha256s=request_sha256s,
                tool_events=[ev.to_dict() for ev in backend.events],
                final_assistant_text=(
                    final_text or canonical_bytes(assistant_tool_calls[-1]).decode("utf-8")
                ),
            )
            return _AttemptExecutionResult(
                outcome="completed",
                reason=None,
                attempt_id=attempt_id,
                attempt_sha256=att_sha,
                request_sha256s=request_sha256s,
            )

    attempt_completed_ns = str(time.time_ns())
    att_sha, _ = store.write_attempt_record(
        ticket_id=ticket_id,
        attempt_number=attempt_number,
        model_id=model_id,
        status="completed",
        failure_reason="step_budget_exceeded",
        started_ns=attempt_started_ns,
        completed_ns=attempt_completed_ns,
        request_ids=request_ids,
        request_sha256s=request_sha256s,
        tool_events=[ev.to_dict() for ev in backend.events],
        final_assistant_text=final_text,
    )
    return _AttemptExecutionResult(
        outcome="completed",
        reason="step_budget_exceeded",
        attempt_id=attempt_id,
        attempt_sha256=att_sha,
        request_sha256s=request_sha256s,
    )


def _build_run_meta(
    *,
    model_id: str,
    dataset_manifest_sha256: str,
    commitments_sha256: str | None,
    policy: SupportPolicyV1,
    tickets: tuple[dict[str, Any], ...],
    disable_thinking: bool,
    step_budget: int,
    max_tokens: int,
    seed: int,
    weights_sha256: str | None,
    server_build: str | None,
) -> dict[str, Any]:
    touches_held_out = any(t.get("split") == "held-out" for t in tickets)
    split_label = "held-out" if touches_held_out else "development"
    ticket_ids = [str(t["ticket_id"]) for t in tickets]
    return {
        "commitments_sha256": commitments_sha256,
        "dataset_manifest_sha256": dataset_manifest_sha256,
        "disable_thinking": disable_thinking,
        "max_tokens": max_tokens,
        "model_id": model_id,
        "policy_id": policy.policy_id,
        "policy_sha256": policy.canonical_sha256,
        "quantization_scheme": "Q4_K_M",
        "schema": "replay.run-meta.v1",
        "seed": seed,
        "server_build": server_build,
        "split": split_label,
        "step_budget": step_budget,
        "temperature": 0,
        "ticket_count": len(tickets),
        "ticket_ids_sha256": canonical_sha256(ticket_ids),
        "weights_sha256": weights_sha256,
    }


def run_model_replay(
    *,
    run_dir: Path,
    model_id: str,
    endpoint_url: str,
    tickets: tuple[dict[str, Any], ...],
    dataset_manifest_sha256: str,
    policy: SupportPolicyV1 | None = None,
    step_budget: int = DEFAULT_STEP_BUDGET,
    max_tokens: int = 1024,
    seed: int = 0,
    weights_sha256: str | None = None,
    server_build: str | None = None,
    pause_check: Callable[[], str | None] | None = None,
    mid_ticket_pause_check: Callable[[], str | None] | None = None,
    commitments_path: Path | None = None,
    tickets_dir: Path | None = None,
    dry_run: bool = False,
) -> ReplayRunSummary:
    """Run or resume one model across tickets with write-once records and journal."""
    active_policy = policy or load_support_policy()
    touches_held_out = any(t.get("split") == "held-out" for t in tickets)
    commitments_sha256: str | None = None
    if touches_held_out or commitments_path is not None:
        if commitments_path is None or tickets_dir is None:
            raise ArtifactError(
                "Held-out replay refuses to start without commitments_path and tickets_dir"
            )
        from shadow_replay.commitments import is_valid_sha256_hex, verify_commitments
        from shadow_replay.tickets.generator import load_frozen_split
        from shadow_replay.types import SplitName

        verified_commitments = verify_commitments(
            commitments_path,
            tickets_dir,
            require_pinned_model=model_id if touches_held_out else None,
        )
        recomputed_policy_sha = sha256_hex(canonical_bytes(active_policy.to_dict()))
        if (
            active_policy.canonical_sha256 != verified_commitments["policy"]["sha256"]
            or recomputed_policy_sha != verified_commitments["policy"]["sha256"]
        ):
            raise ArtifactError("Active policy SHA-256 disagrees with pre-registered commitments")
        if verified_commitments["dataset"]["manifest_sha256"] != dataset_manifest_sha256:
            raise ArtifactError("dataset_manifest_sha256 does not match pre-registered commitments")

        committed_by_id = {str(m["model_id"]): m for m in verified_commitments["models"]}
        if model_id not in committed_by_id:
            raise ArtifactError(
                f"Model {model_id!r} is not in pre-registered commitments: "
                f"{sorted(committed_by_id)}"
            )
        committed_w_sha = committed_by_id[model_id].get("weights_sha256")
        if touches_held_out:
            if dry_run:
                raise ArtifactError("Held-out replay cannot run with dry_run=True")
            if not is_valid_sha256_hex(committed_w_sha) or weights_sha256 != committed_w_sha:
                raise ArtifactError(
                    f"Held-out replay requires weights_sha256 matching pre-registered pin for "
                    f"{model_id!r}"
                )
        elif (
            committed_w_sha is not None
            and not (dry_run and weights_sha256 is None)
            and weights_sha256 != committed_w_sha
        ):
            raise ArtifactError(
                f"Development replay weights_sha256 disagrees with pinned commitment for "
                f"{model_id!r}"
            )

        if step_budget != int(verified_commitments["step_budget"]):
            raise ArtifactError("step_budget differs from pre-registered commitments")
        if max_tokens != int(verified_commitments["method"]["max_tokens"]):
            raise ArtifactError("max_tokens differs from pre-registered commitments")
        if seed != int(verified_commitments["method"]["seed"]):
            raise ArtifactError("seed differs from pre-registered greedy decoding commitment")

        expected_split: SplitName = "held-out" if touches_held_out else "development"
        frozen_tickets, _, _ = load_frozen_split(tickets_dir, expected_split, policy=active_policy)
        frozen_bytes_by_id = {str(ft["ticket_id"]): canonical_bytes(ft) for ft in frozen_tickets}
        for t in tickets:
            tid_check = str(t.get("ticket_id", ""))
            if (
                t.get("split") != expected_split
                or tid_check not in frozen_bytes_by_id
                or canonical_bytes(t) != frozen_bytes_by_id[tid_check]
            ):
                raise ArtifactError(
                    f"Ticket {tid_check!r} disagrees with frozen {expected_split} dataset"
                )

        commitments_sha256 = sha256_hex(commitments_path.read_bytes())

    client = LoopbackChatClient(endpoint_url)
    store = RunRecordStore(run_dir)
    journal_path = run_dir / "journal.jsonl"
    meta_path = run_dir / "run_meta.json"

    prior_state = reconstruct_journal_state(journal_path)
    orphaned_attempts: dict[str, tuple[str, dict[str, Any]]] = {}
    orphaned_requests = verify_store_against_journal(
        store, prior_state, orphaned_attempts_out=orphaned_attempts
    )
    journal = ReplayJournal(journal_path)

    spec = SUBJECT_MODELS_BY_ID.get(model_id)
    disable_thinking = spec.disable_thinking if spec is not None else False
    expected_meta = _build_run_meta(
        model_id=model_id,
        dataset_manifest_sha256=dataset_manifest_sha256,
        commitments_sha256=commitments_sha256,
        policy=active_policy,
        tickets=tickets,
        disable_thinking=disable_thinking,
        step_budget=step_budget,
        max_tokens=max_tokens,
        seed=seed,
        weights_sha256=weights_sha256,
        server_build=server_build,
    )
    expected_meta_bytes = canonical_bytes(expected_meta) + b"\n"
    expected_meta_sha = sha256_hex(expected_meta_bytes)

    if not prior_state.entries:
        if meta_path.exists():
            actual_meta_bytes = meta_path.read_bytes()
            if actual_meta_bytes != expected_meta_bytes:
                raise ArtifactError("Existing run_meta.json disagrees with run arguments")
        else:
            write_exclusive_bytes(meta_path, expected_meta_bytes, mode=0o444)

        journal.append(
            "run_opened",
            {
                "commitments_sha256": commitments_sha256,
                "dataset_manifest_sha256": dataset_manifest_sha256,
                "model_id": model_id,
                "policy_sha256": active_policy.canonical_sha256,
                "run_meta_sha256": expected_meta_sha,
                "split": expected_meta["split"],
                "ticket_count": len(tickets),
                "ticket_ids_sha256": expected_meta["ticket_ids_sha256"],
            },
        )
        journal.append(
            "model_started",
            {
                "disable_thinking": disable_thinking,
                "max_tokens": max_tokens,
                "model_id": model_id,
                "quantization_scheme": "Q4_K_M",
                "seed": seed,
                "server_build": server_build,
                "step_budget": step_budget,
                "temperature": 0,
                "weights_sha256": weights_sha256,
            },
        )
    else:
        if not meta_path.is_file():
            raise ArtifactError("Missing run_meta.json on resume")
        actual_meta_bytes = meta_path.read_bytes()
        actual_meta_sha = sha256_hex(actual_meta_bytes)
        actual_meta = parse_strict_json(actual_meta_bytes.decode("utf-8"))
        if actual_meta != expected_meta or actual_meta_bytes != expected_meta_bytes:
            raise ArtifactError(
                "Run resume identity mismatch: model, dataset, ticket list, or settings differ"
            )
        if prior_state.run_meta_sha256 != actual_meta_sha:
            raise ArtifactError("run_meta.json SHA-256 disagrees with journal run_opened entry")

        if prior_state.finished:
            return ReplayRunSummary(
                run_dir=run_dir,
                model_id=model_id,
                status="finished",
                completed_count=len(prior_state.completed_tickets),
                failed_final_count=len(prior_state.not_run_tickets),
                total_tickets=len(tickets),
                paused_reason=None,
                journal_head_sha256=journal.head_sha256,
            )

        journal.append("resumed", {"model_id": model_id, "run_meta_sha256": expected_meta_sha})

        # 1. Recover crash-window attempt records written just before their journal line (K2/K5).
        for o_tid, (o_att_sha, o_att_doc) in sorted(orphaned_attempts.items()):
            o_att_id = str(o_att_doc["attempt_id"])
            o_req_shas = [str(s) for s in o_att_doc.get("request_sha256s", [])]
            o_reason = o_att_doc.get("failure_reason")
            o_status = str(o_att_doc["status"])
            if o_status in ("completed", "not_run"):
                journal.append(
                    "ticket_recorded",
                    {
                        "attempt_id": o_att_id,
                        "attempt_sha256": o_att_sha,
                        "failure_reason": o_reason,
                        "request_sha256s": o_req_shas,
                        "status": o_status,
                        "ticket_id": o_tid,
                    },
                )
            else:
                o_kind = (
                    "hard_stop"
                    if o_reason == "hard_stop"
                    else (
                        "guard_pause"
                        if o_reason
                        in {
                            "low_memory",
                            "pause_signal",
                            "maintenance_window",
                            "meminfo_unavailable",
                        }
                        else "server_fault"
                    )
                )
                journal.append(
                    "ticket_interrupted",
                    {
                        "attempt_id": o_att_id,
                        "attempt_sha256": o_att_sha,
                        "kind": o_kind,
                        "reason": o_reason,
                        "request_sha256s": o_req_shas,
                        "ticket_id": o_tid,
                    },
                )

        # 2. Close any remaining unclosed ticket_started entries from a prior hard stop (M5).
        mid_state = reconstruct_journal_state(journal_path)
        for open_tid, open_att in sorted(mid_state.open_tickets.items()):
            orphans = orphaned_requests.get((open_tid, open_att), [])
            orphan_ids = [rid for rid, _ in orphans]
            orphan_shas = [rsha for _, rsha in orphans]
            now_ns = str(time.time_ns())
            started_ns = mid_state.open_ticket_started_ns.get(open_tid, now_ns)
            int_sha, _ = store.write_attempt_record(
                ticket_id=open_tid,
                attempt_number=open_att,
                model_id=model_id,
                status="interrupted",
                failure_reason="hard_stop",
                started_ns=started_ns,
                completed_ns=now_ns,
                request_ids=orphan_ids,
                request_sha256s=orphan_shas,
                tool_events=[],
                final_assistant_text="",
            )
            journal.append(
                "ticket_interrupted",
                {
                    "attempt_id": f"{open_tid}-attempt-{open_att}",
                    "attempt_sha256": int_sha,
                    "kind": "hard_stop",
                    "reason": "hard_stop",
                    "request_sha256s": orphan_shas,
                    "ticket_id": open_tid,
                },
            )

    state = reconstruct_journal_state(journal_path)
    completed_ids = set(state.completed_tickets)
    not_run_ids = set(state.not_run_tickets)
    attempt_counts = dict(state.attempt_counts)
    hard_stop_counts = dict(state.hard_stop_counts)
    last_interrupted_reqs = dict(state.last_interrupted_reqs)

    effective_mid_pause: Callable[[], str | None] | None = mid_ticket_pause_check
    if effective_mid_pause is None and pause_check is not None:
        bound_self = getattr(pause_check, "__self__", None)
        mid_fn = getattr(bound_self, "check_mid_ticket", None) if bound_self is not None else None
        if getattr(pause_check, "__name__", "") == "check_boundary" and callable(mid_fn):
            effective_mid_pause = mid_fn
        else:
            effective_mid_pause = pause_check

    for ticket in tickets:
        ticket_id = str(ticket["ticket_id"])
        if ticket_id in completed_ids or ticket_id in not_run_ids:
            continue

        # K4 + M5: Any ticket with >= 2 hard stops is finalized as not_run before starting try #3!
        if hard_stop_counts.get(ticket_id, 0) >= MAX_HARD_STOP_ATTEMPTS:
            now_ns = str(time.time_ns())
            nr_att_num = attempt_counts.get(ticket_id, 0) + 1
            attempt_counts[ticket_id] = nr_att_num
            prev_req_shas = list(last_interrupted_reqs.get(ticket_id, ()))
            prev_req_ids = [
                str(store.read_chat_request(r_sha)["request_id"]) for r_sha in prev_req_shas
            ]
            nr_sha, _ = store.write_attempt_record(
                ticket_id=ticket_id,
                attempt_number=nr_att_num,
                model_id=model_id,
                status="not_run",
                failure_reason="hard_stop_retry_exhausted",
                started_ns=now_ns,
                completed_ns=now_ns,
                request_ids=prev_req_ids,
                request_sha256s=prev_req_shas,
                tool_events=[],
                final_assistant_text="",
            )
            journal.append(
                "ticket_recorded",
                {
                    "attempt_id": f"{ticket_id}-attempt-{nr_att_num}",
                    "attempt_sha256": nr_sha,
                    "failure_reason": "hard_stop_retry_exhausted",
                    "request_sha256s": prev_req_shas,
                    "status": "not_run",
                    "ticket_id": ticket_id,
                },
            )
            not_run_ids.add(ticket_id)
            continue

        if pause_check is not None:
            pause_reason = pause_check()
            if pause_reason is not None:
                journal.append(
                    "paused",
                    {
                        "next_ticket_id": ticket_id,
                        "reason": pause_reason,
                        "server_fault": False,
                    },
                )
                return ReplayRunSummary(
                    run_dir=run_dir,
                    model_id=model_id,
                    status="paused",
                    completed_count=len(completed_ids),
                    failed_final_count=len(not_run_ids),
                    total_tickets=len(tickets),
                    paused_reason=pause_reason,
                    journal_head_sha256=journal.head_sha256,
                )

        attempt_num = attempt_counts.get(ticket_id, 0) + 1
        attempt_counts[ticket_id] = attempt_num
        journal.append(
            "ticket_started",
            {"attempt_number": attempt_num, "ticket_id": ticket_id},
        )

        exec_res = _execute_single_attempt(
            ticket=ticket,
            attempt_number=attempt_num,
            model_id=model_id,
            disable_thinking=disable_thinking,
            client=client,
            store=store,
            policy=active_policy,
            step_budget=step_budget,
            max_tokens=max_tokens,
            seed=seed,
            pause_check=effective_mid_pause,
        )

        if exec_res.outcome == "completed":
            journal.append(
                "ticket_recorded",
                {
                    "attempt_id": exec_res.attempt_id,
                    "attempt_sha256": exec_res.attempt_sha256,
                    "failure_reason": exec_res.reason,
                    "request_sha256s": exec_res.request_sha256s,
                    "status": "completed",
                    "ticket_id": ticket_id,
                },
            )
            completed_ids.add(ticket_id)
            continue

        if exec_res.outcome == "paused_mid_ticket":
            journal.append(
                "ticket_interrupted",
                {
                    "attempt_id": exec_res.attempt_id,
                    "attempt_sha256": exec_res.attempt_sha256,
                    "kind": "guard_pause",
                    "reason": exec_res.reason,
                    "request_sha256s": exec_res.request_sha256s,
                    "ticket_id": ticket_id,
                },
            )
            journal.append(
                "paused",
                {
                    "next_ticket_id": ticket_id,
                    "reason": exec_res.reason or "low_memory",
                    "server_fault": False,
                },
            )
            return ReplayRunSummary(
                run_dir=run_dir,
                model_id=model_id,
                status="paused",
                completed_count=len(completed_ids),
                failed_final_count=len(not_run_ids),
                total_tickets=len(tickets),
                paused_reason=exec_res.reason or "low_memory",
                journal_head_sha256=journal.head_sha256,
            )

        # ServerFaultError (M1): pause immediately without retrying or burning the ticket!
        journal.append(
            "ticket_interrupted",
            {
                "attempt_id": exec_res.attempt_id,
                "attempt_sha256": exec_res.attempt_sha256,
                "kind": "server_fault",
                "reason": exec_res.reason,
                "request_sha256s": exec_res.request_sha256s,
                "ticket_id": ticket_id,
            },
        )
        journal.append(
            "paused",
            {
                "next_ticket_id": ticket_id,
                "reason": exec_res.reason or "server_fault",
                "server_fault": True,
            },
        )
        return ReplayRunSummary(
            run_dir=run_dir,
            model_id=model_id,
            status="server_fault",
            completed_count=len(completed_ids),
            failed_final_count=len(not_run_ids),
            total_tickets=len(tickets),
            paused_reason=exec_res.reason or "server_fault",
            journal_head_sha256=journal.head_sha256,
        )

    journal.append(
        "model_finished",
        {
            "completed_count": len(completed_ids),
            "model_id": model_id,
            "not_run_count": len(not_run_ids),
        },
    )
    journal.append(
        "run_closed",
        {
            "completed_count": len(completed_ids),
            "model_id": model_id,
            "not_run_count": len(not_run_ids),
            "run_meta_sha256": expected_meta_sha,
        },
    )
    return ReplayRunSummary(
        run_dir=run_dir,
        model_id=model_id,
        status="finished",
        completed_count=len(completed_ids),
        failed_final_count=len(not_run_ids),
        total_tickets=len(tickets),
        paused_reason=None,
        journal_head_sha256=journal.head_sha256,
    )
