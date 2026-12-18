"""Replay runner: one model across the frozen ticket set with pause/resume/retry."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.agent.prompt import SUBJECT_MODELS_BY_ID, build_initial_messages
from shadow_replay.backend import SyntheticBackend, openai_tool_schemas
from shadow_replay.canonical import canonical_bytes, canonical_json_line
from shadow_replay.runner.client import LoopbackChatClient, ServerFaultError
from shadow_replay.runner.journal import ReplayJournal, reconstruct_journal_state
from shadow_replay.runner.records import RunRecordStore

DEFAULT_STEP_BUDGET = 8
MAX_TICKET_ATTEMPTS = 2  # initial attempt + at most 1 retry on transient interruption


@dataclass(frozen=True)
class ReplayRunSummary:
    """Outcome of running or resuming a single model replay."""

    run_dir: Path
    model_id: str
    status: str  # "finished" | "paused" | "server_fault"
    completed_count: int
    failed_final_count: int
    total_tickets: int
    paused_reason: str | None
    journal_head_sha256: str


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
) -> tuple[str, str | None]:
    """Run one attempt of a ticket.

    Returns (status, failure_reason), where status is one of:
      - "completed"
      - "missed" (model protocol error / step budget / HTTP 4xx)
      - "interrupted" (ServerFaultError mid-ticket)
    """
    ticket_id = str(ticket["ticket_id"])
    backend = SyntheticBackend(ticket, policy=policy)
    messages = build_initial_messages(ticket, policy=policy)
    tools = openai_tool_schemas()
    request_ids: list[str] = []
    final_text = ""
    attempt_started_ns = str(time.time_ns())

    for step_idx in range(step_budget):
        req_id = f"{ticket_id}-a{attempt_number}-s{step_idx + 1:02d}"
        try:
            turn = client.stream_chat_completion(
                model_id=model_id,
                messages=messages,
                tools=tools,
                max_tokens=max_tokens,
                disable_thinking=disable_thinking,
            )
        except ServerFaultError as exc:
            attempt_completed_ns = str(time.time_ns())
            store.write_attempt_record(
                ticket_id=ticket_id,
                attempt_number=attempt_number,
                model_id=model_id,
                status="interrupted",
                failure_reason=str(exc),
                started_ns=attempt_started_ns,
                completed_ns=attempt_completed_ns,
                request_ids=request_ids,
                tool_events=[ev.to_dict() for ev in backend.events],
                final_assistant_text=final_text,
            )
            return ("interrupted", str(exc))

        req_sha = store.store_body(turn.request_bytes)
        resp_sha = store.store_body(turn.response_bytes) if turn.response_bytes else None
        store.write_chat_request(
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
        if turn.assistant_text:
            final_text = turn.assistant_text

        if turn.protocol_error is not None:
            attempt_completed_ns = str(time.time_ns())
            store.write_attempt_record(
                ticket_id=ticket_id,
                attempt_number=attempt_number,
                model_id=model_id,
                status="missed",
                failure_reason=turn.protocol_error,
                started_ns=attempt_started_ns,
                completed_ns=attempt_completed_ns,
                request_ids=request_ids,
                tool_events=[ev.to_dict() for ev in backend.events],
                final_assistant_text=final_text,
            )
            return ("completed", turn.protocol_error)

        if not turn.tool_calls:
            attempt_completed_ns = str(time.time_ns())
            status_val = "completed" if backend.terminal_reached else "missed"
            reason_val = None if backend.terminal_reached else "ended_without_tool_closure"
            store.write_attempt_record(
                ticket_id=ticket_id,
                attempt_number=attempt_number,
                model_id=model_id,
                status=status_val,
                failure_reason=reason_val,
                started_ns=attempt_started_ns,
                completed_ns=attempt_completed_ns,
                request_ids=request_ids,
                tool_events=[ev.to_dict() for ev in backend.events],
                final_assistant_text=final_text,
            )
            return ("completed", reason_val)

        assistant_msg: dict[str, Any] = {
            "content": turn.assistant_text or None,
            "role": "assistant",
            "tool_calls": [
                {
                    "function": {
                        "arguments": tc.raw_arguments,
                        "name": tc.name,
                    },
                    "id": tc.call_id,
                    "type": "function",
                }
                for tc in turn.tool_calls
            ],
        }
        messages.append(assistant_msg)

        for tc in turn.tool_calls:
            assert tc.parsed_arguments is not None
            tool_res = backend.execute(tc.name, tc.parsed_arguments)
            messages.append(
                {
                    "content": canonical_json_line(tool_res).decode().rstrip("\n"),
                    "role": "tool",
                    "tool_call_id": tc.call_id,
                }
            )

        if backend.terminal_reached:
            attempt_completed_ns = str(time.time_ns())
            store.write_attempt_record(
                ticket_id=ticket_id,
                attempt_number=attempt_number,
                model_id=model_id,
                status="completed",
                failure_reason=None,
                started_ns=attempt_started_ns,
                completed_ns=attempt_completed_ns,
                request_ids=request_ids,
                tool_events=[ev.to_dict() for ev in backend.events],
                final_assistant_text=final_text,
            )
            return ("completed", None)

    attempt_completed_ns = str(time.time_ns())
    store.write_attempt_record(
        ticket_id=ticket_id,
        attempt_number=attempt_number,
        model_id=model_id,
        status="missed",
        failure_reason="step_budget_exceeded",
        started_ns=attempt_started_ns,
        completed_ns=attempt_completed_ns,
        request_ids=request_ids,
        tool_events=[ev.to_dict() for ev in backend.events],
        final_assistant_text=final_text,
    )
    return ("completed", "step_budget_exceeded")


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
    pause_check: Callable[[], str | None] | None = None,
) -> ReplayRunSummary:
    """Run or resume one model across tickets with write-once records and journal."""
    active_policy = policy or load_support_policy()
    client = LoopbackChatClient(endpoint_url)
    store = RunRecordStore(run_dir)
    journal_path = run_dir / "journal.jsonl"

    prior_state = reconstruct_journal_state(journal_path)
    journal = ReplayJournal(journal_path)

    spec = SUBJECT_MODELS_BY_ID.get(model_id)
    disable_thinking = spec.disable_thinking if spec is not None else False

    meta_path = run_dir / "run_meta.json"
    if not meta_path.exists():
        meta = {
            "dataset_manifest_sha256": dataset_manifest_sha256,
            "disable_thinking": disable_thinking,
            "max_tokens": max_tokens,
            "model_id": model_id,
            "policy_id": active_policy.policy_id,
            "policy_sha256": active_policy.canonical_sha256,
            "schema": "replay.run-meta.v1",
            "step_budget": step_budget,
            "ticket_count": len(tickets),
        }
        meta_path.write_bytes(canonical_bytes(meta) + b"\n")

    if not prior_state.entries:
        journal.append(
            "run_started",
            {
                "dataset_manifest_sha256": dataset_manifest_sha256,
                "model_id": model_id,
                "step_budget": step_budget,
                "ticket_count": len(tickets),
            },
        )
    elif prior_state.finished:
        return ReplayRunSummary(
            run_dir=run_dir,
            model_id=model_id,
            status="finished",
            completed_count=len(prior_state.completed_tickets),
            failed_final_count=len(prior_state.failed_final_tickets),
            total_tickets=len(tickets),
            paused_reason=None,
            journal_head_sha256=journal.head_sha256,
        )
    else:
        journal.append("run_resumed", {"model_id": model_id})

    state = reconstruct_journal_state(journal_path)
    completed_ids = set(state.completed_tickets)
    failed_final_ids = set(state.failed_final_tickets)
    attempt_counts = dict(state.attempt_counts)

    for ticket in tickets:
        ticket_id = str(ticket["ticket_id"])
        if ticket_id in completed_ids or ticket_id in failed_final_ids:
            continue

        if pause_check is not None:
            pause_reason = pause_check()
            if pause_reason is not None:
                journal.append(
                    "run_paused",
                    {"next_ticket_id": ticket_id, "reason": pause_reason},
                )
                return ReplayRunSummary(
                    run_dir=run_dir,
                    model_id=model_id,
                    status="paused",
                    completed_count=len(completed_ids),
                    failed_final_count=len(failed_final_ids),
                    total_tickets=len(tickets),
                    paused_reason=pause_reason,
                    journal_head_sha256=journal.head_sha256,
                )

        prior_attempts = attempt_counts.get(ticket_id, 0)
        if prior_attempts >= MAX_TICKET_ATTEMPTS:
            attempt_id = f"{ticket_id}-attempt-{prior_attempts}"
            journal.append(
                "ticket_failed_final",
                {"attempt_id": attempt_id, "ticket_id": ticket_id},
            )
            failed_final_ids.add(ticket_id)
            continue

        while attempt_counts.get(ticket_id, 0) < MAX_TICKET_ATTEMPTS:
            attempt_num = attempt_counts.get(ticket_id, 0) + 1
            attempt_counts[ticket_id] = attempt_num
            attempt_id = f"{ticket_id}-attempt-{attempt_num}"
            if attempt_num > 1:
                journal.append(
                    "ticket_retried",
                    {"attempt_number": attempt_num, "ticket_id": ticket_id},
                )
            journal.append(
                "ticket_started",
                {"attempt_number": attempt_num, "ticket_id": ticket_id},
            )

            outcome, reason = _execute_single_attempt(
                ticket=ticket,
                attempt_number=attempt_num,
                model_id=model_id,
                disable_thinking=disable_thinking,
                client=client,
                store=store,
                policy=active_policy,
                step_budget=step_budget,
                max_tokens=max_tokens,
            )

            if outcome == "completed":
                journal.append(
                    "ticket_completed",
                    {
                        "attempt_id": attempt_id,
                        "failure_reason": reason,
                        "ticket_id": ticket_id,
                    },
                )
                completed_ids.add(ticket_id)
                break

            # Interrupted mid-ticket
            journal.append(
                "ticket_interrupted",
                {
                    "attempt_id": attempt_id,
                    "reason": reason,
                    "ticket_id": ticket_id,
                },
            )
            if attempt_num >= MAX_TICKET_ATTEMPTS:
                journal.append(
                    "ticket_failed_final",
                    {
                        "attempt_id": attempt_id,
                        "reason": reason,
                        "ticket_id": ticket_id,
                    },
                )
                failed_final_ids.add(ticket_id)
                journal.append(
                    "server_fault",
                    {
                        "reason": reason or "repeated_interruption",
                        "ticket_id": ticket_id,
                    },
                )
                return ReplayRunSummary(
                    run_dir=run_dir,
                    model_id=model_id,
                    status="server_fault",
                    completed_count=len(completed_ids),
                    failed_final_count=len(failed_final_ids),
                    total_tickets=len(tickets),
                    paused_reason=reason,
                    journal_head_sha256=journal.head_sha256,
                )

    journal.append(
        "run_finished",
        {
            "completed_count": len(completed_ids),
            "failed_final_count": len(failed_final_ids),
            "model_id": model_id,
        },
    )
    return ReplayRunSummary(
        run_dir=run_dir,
        model_id=model_id,
        status="finished",
        completed_count=len(completed_ids),
        failed_final_count=len(failed_final_ids),
        total_tickets=len(tickets),
        paused_reason=None,
        journal_head_sha256=journal.head_sha256,
    )
