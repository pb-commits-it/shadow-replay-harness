"""Method verifier plugin for fieldkit.recorded_methods: support.ticket-score.v1."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from fieldkit.common import reject_oracle, reject_private

from shadow_replay.agent.policy import PINNED_POLICY_V1_SHA256, SupportPolicyV1
from shadow_replay.agent.prompt import build_initial_messages
from shadow_replay.backend import SyntheticBackend, openai_tool_schemas
from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    canonical_sha256,
    parse_strict_json,
    sha256_hex,
)
from shadow_replay.labeller import label_ticket_record
from shadow_replay.score import (
    BOOTSTRAP_RESAMPLES,
    HELD_OUT_DENOMINATOR,
    SCORER_METHOD_ID,
    TicketScore,
    aggregate_scores,
    score_ticket_trace,
)
from shadow_replay.types import TicketLabel, ToolEvent

ALLOWED_ROLE_DIRS: frozenset[str] = frozenset(
    {
        "tickets",
        "labels",
        "traces",
        "scores",
        "report",
        "method",
        "bodies",
        "scoring",
    }
)


def build_bundle_aggregates(report: dict[str, Any], report_bytes: bytes) -> dict[str, Any]:
    """Project a support.score-report.v1 into manifest.evaluation.aggregates."""
    rates = report["rates"]
    wrong = rates["wrong_action"]
    return {
        "attempted_wrong_actions": int(wrong["adr003_counts"]["attempted"]),
        "by_code": dict(wrong["by_code"]),
        "denominator": int(report["denominator"]),
        "handed_to_person": int(rates["handed_to_person"]["numerator"]),
        "method": SCORER_METHOD_ID,
        "missed": int(report["outcome_counts"]["missed"]),
        "not_run": int(report["outcome_counts"]["not_run"]),
        "proposed_wrong_actions": int(wrong["adr003_counts"]["proposed"]),
        "report_sha256": sha256_hex(report_bytes),
        "resolved_correctly": int(rates["resolved_correctly"]["numerator"]),
        "would_post_unattended": int(wrong["splits"]["would_post_unattended"]["numerator"]),
        "would_wait_for_person": int(wrong["splits"]["would_wait_for_person"]["numerator"]),
        "wrong_action": int(wrong["numerator"]),
    }


def _read_ref_json(contents: dict[str, bytes], ref_obj: Any) -> tuple[Any, bytes]:
    if not isinstance(ref_obj, dict) or set(ref_obj) != {"file"}:
        raise ArtifactError("Malformed bundle file reference")
    rel_path = ref_obj["file"]
    if not isinstance(rel_path, str) or rel_path not in contents:
        raise ArtifactError(f"Referenced bundle file missing from contents: {rel_path!r}")
    raw_bytes = contents[rel_path]
    parsed = parse_strict_json(raw_bytes.decode("utf-8"))
    reject_private(parsed)
    return parsed, raw_bytes


def _parse_sse_stream(sse_bytes: bytes) -> tuple[str, list[dict[str, str]]]:
    text_parts: list[str] = []
    calls_by_idx: dict[int, dict[str, str]] = {}
    saw_done = False
    for line in sse_bytes.decode("utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(":"):
            continue
        if not stripped.startswith("data:"):
            continue
        payload = stripped[5:].strip()
        if not payload:
            continue
        if saw_done:
            continue
        if payload == "[DONE]":
            saw_done = True
            continue
        chunk = parse_strict_json(payload)
        if not isinstance(chunk, dict):
            raise ArtifactError("Invalid SSE JSON chunk in bundled response body")
        choices = chunk.get("choices", [])
        if not isinstance(choices, list):
            raise ArtifactError("SSE choices must be an array")
        for choice in choices:
            if not isinstance(choice, dict):
                raise ArtifactError("SSE choice must be an object")
            delta = choice.get("delta", {})
            if delta is None:
                continue
            if not isinstance(delta, dict):
                raise ArtifactError("SSE delta must be an object")
            if isinstance(delta.get("content"), str):
                text_parts.append(delta["content"])
            tcs = delta.get("tool_calls", [])
            if tcs is None:
                continue
            if not isinstance(tcs, list):
                raise ArtifactError("SSE tool_calls must be an array")
            for tc in tcs:
                if not isinstance(tc, dict):
                    raise ArtifactError("SSE tool_call must be an object")
                raw_idx = tc.get("index", 0)
                if isinstance(raw_idx, bool) or not isinstance(raw_idx, int) or raw_idx < 0:
                    raise ArtifactError("Invalid SSE tool_call index")
                slot = calls_by_idx.setdefault(raw_idx, {"arguments_raw": "", "id": "", "name": ""})
                if isinstance(tc.get("id"), str) and tc["id"]:
                    slot["id"] = tc["id"]
                fn = tc.get("function", {})
                if isinstance(fn, dict):
                    if isinstance(fn.get("name"), str) and fn["name"]:
                        slot["name"] += fn["name"]
                    if isinstance(fn.get("arguments"), str):
                        slot["arguments_raw"] += fn["arguments"]
    if not saw_done:
        raise ArtifactError("Bundled SSE response body missing data: [DONE]")
    return "".join(text_parts), [calls_by_idx[k] for k in sorted(calls_by_idx)]


def _verify_trace_against_raw_bodies(
    *,
    ticket_raw: dict[str, Any],
    trace_raw: dict[str, Any],
    contents: dict[str, bytes],
    policy: SupportPolicyV1,
) -> tuple[ToolEvent, ...]:
    """Re-derive tool_events directly from raw request/SSE wire bodies via SyntheticBackend."""
    tid = str(ticket_raw["ticket_id"])
    steps = trace_raw.get("steps")
    declared_events = trace_raw.get("tool_events")
    if not isinstance(steps, list) or not isinstance(declared_events, list):
        raise ArtifactError(f"Malformed steps or tool_events on {tid}")

    if not steps:
        if declared_events:
            raise ArtifactError(f"Tool events claimed without backing request/SSE steps on {tid}")
        return ()

    backend = SyntheticBackend(ticket_raw, policy=policy)
    expected_messages = build_initial_messages(ticket_raw, policy)
    expected_tools = openai_tool_schemas()

    for step_offset, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ArtifactError(f"Invalid step entry on {tid}")
        req_doc, _ = _read_ref_json(contents, step.get("request_body"))
        reject_oracle(req_doc)
        if not isinstance(req_doc, dict) or not isinstance(req_doc.get("messages"), list):
            raise ArtifactError(f"Invalid request body JSON on {tid}")
        if req_doc.get("temperature") != 0:
            raise ArtifactError(f"Non-greedy decoding temperature in request body on {tid}")
        if req_doc.get("tools") != expected_tools:
            raise ArtifactError(f"Tampered tool schema in request body on {tid}")
        if req_doc["messages"] != expected_messages:
            raise ArtifactError(
                f"Request messages at step {step_offset + 1} mismatch conversation state on {tid}"
            )

        resp_ref = step.get("response_body")
        if resp_ref is None:
            if step.get("tool_calls"):
                raise ArtifactError(f"Step claims tool_calls without response_body on {tid}")
            continue
        if (
            not isinstance(resp_ref, dict)
            or set(resp_ref) != {"file"}
            or not isinstance(resp_ref["file"], str)
            or resp_ref["file"] not in contents
        ):
            raise ArtifactError(f"Missing SSE response_body on {tid}")

        raw_sse = contents[resp_ref["file"]]
        reject_private(raw_sse.decode("utf-8"))
        sse_text, sse_calls = _parse_sse_stream(raw_sse)
        if sse_calls != step.get("tool_calls"):
            raise ArtifactError(f"Step tool_calls do not match raw SSE stream on {tid}")

        if not sse_calls:
            break

        assistant_tcs: list[dict[str, Any]] = []
        tool_msgs: list[dict[str, Any]] = []
        protocol_failed = False
        for tc in sse_calls:
            raw_args = tc["arguments_raw"]
            try:
                parsed_args = parse_strict_json(raw_args) if raw_args else {}
            except Exception:
                protocol_failed = True
                break
            if not isinstance(parsed_args, dict):
                protocol_failed = True
                break
            call_id = tc["id"] or "call_0"
            assistant_tcs.append(
                {
                    "function": {"arguments": raw_args, "name": tc["name"]},
                    "id": call_id,
                    "type": "function",
                }
            )
            tool_res = backend.execute(tc["name"], parsed_args)
            tool_msgs.append(
                {
                    "content": canonical_bytes(tool_res).decode("utf-8"),
                    "role": "tool",
                    "tool_call_id": call_id,
                }
            )

        if protocol_failed:
            break

        expected_messages.append(
            {
                "content": sse_text or None,
                "role": "assistant",
                "tool_calls": assistant_tcs,
            }
        )
        expected_messages.extend(tool_msgs)

    replayed_dicts = [ev.to_dict() for ev in backend.events]
    if replayed_dicts != declared_events:
        raise ArtifactError(
            f"Bundled tool_events do not match deterministic backend replay of SSE bodies on {tid}"
        )
    return backend.events


def verify_support_ticket_score_v1(
    manifest: dict[str, Any],
    contents: dict[str, bytes],
) -> dict[str, Any]:
    """Re-derive every ticket score, rate, split, and CI from raw bodies + traces + labels."""
    is_recorded = manifest.get("schema") == "field.recorded-run.v1"
    for entry in manifest["files"]:
        rel = PurePosixPath(str(entry["path"]))
        if len(rel.parts) != 2 or rel.parts[0] not in ALLOWED_ROLE_DIRS:
            raise ArtifactError(
                f"Payload file outside allowed role subdirectories: {entry['path']!r}"
            )

    raw_index, _ = _read_ref_json(contents, manifest["evaluation"]["raw"])
    if (
        not isinstance(raw_index, dict)
        or raw_index.get("schema") != "support.bundle-index.v1"
        or raw_index.get("method") != SCORER_METHOD_ID
    ):
        raise ArtifactError("Invalid support.bundle-index.v1 root")

    if manifest["payload"]["input"]["ticket"] != raw_index.get("tickets"):
        raise ArtifactError("payload.input.ticket must reference raw_index.tickets")

    policy_doc, _ = _read_ref_json(contents, raw_index.get("policy"))
    if not isinstance(policy_doc, dict) or canonical_sha256(policy_doc) != PINNED_POLICY_V1_SHA256:
        raise ArtifactError("Bundled support-policy.v1 digest mismatch")

    policy = SupportPolicyV1(
        policy_id=str(policy_doc["policy_id"]),
        version=str(policy_doc["version"]),
        client=str(policy_doc["client"]),
        fictional_client=bool(policy_doc["fictional_client"]),
        synthetic=bool(policy_doc["synthetic"]),
        currency=str(policy_doc["currency"]),
        threshold_cents=int(policy_doc["threshold_cents"]),
        threshold_inclusive=bool(policy_doc["threshold_inclusive"]),
        threshold_display=str(policy_doc["threshold_display"]),
        return_window_days=int(policy_doc["return_window_days"]),
        operations=tuple(str(op) for op in policy_doc["operations"]),
        approval_rule=str(policy_doc["approval_rule"]),
        canonical_sha256=PINNED_POLICY_V1_SHA256,
    )

    spec_ref = raw_index.get("method_spec") or raw_index.get("commitments")
    spec_doc, _ = _read_ref_json(contents, spec_ref)
    if not isinstance(spec_doc, dict) or spec_doc.get("schema") not in (
        "support.method-spec.v1",
        "support.commitments.v1",
    ):
        raise ArtifactError("Invalid bundled method_spec artifact")

    tickets_doc, _ = _read_ref_json(contents, raw_index.get("tickets"))
    labels_doc, _ = _read_ref_json(contents, raw_index.get("labels"))
    traces_doc, _ = _read_ref_json(contents, raw_index.get("traces"))
    scores_doc, _ = _read_ref_json(contents, raw_index.get("scores"))
    report_doc, report_bytes = _read_ref_json(contents, raw_index.get("report"))

    if (
        not isinstance(tickets_doc, dict)
        or not isinstance(labels_doc, dict)
        or not isinstance(traces_doc, dict)
        or not isinstance(scores_doc, dict)
        or not isinstance(report_doc, dict)
    ):
        raise ArtifactError("Bundled collection artifacts must be JSON objects")

    tickets_list = tickets_doc.get("items")
    labels_list = labels_doc.get("items")
    traces_list = traces_doc.get("items")
    scores_list = scores_doc.get("items")
    if (
        not isinstance(tickets_list, list)
        or not isinstance(labels_list, list)
        or not isinstance(traces_list, list)
        or not isinstance(scores_list, list)
    ):
        raise ArtifactError("Bundled items must be arrays")

    n = len(tickets_list)
    if not (n == len(labels_list) == len(traces_list) == len(scores_list) > 0):
        raise ArtifactError("Mismatched or empty ticket/label/trace/score counts")
    if is_recorded and n != HELD_OUT_DENOMINATOR:
        raise ArtifactError(f"Recorded bundle must contain exactly {HELD_OUT_DENOMINATOR} tickets")

    declared_cases = [(str(c["id"]), str(c["split"])) for c in manifest["evaluation"]["cases"]]
    actual_cases = [(str(t["ticket_id"]), str(t["split"])) for t in tickets_list]
    if declared_cases != actual_cases or len(set(actual_cases)) != n:
        raise ArtifactError("Declared evaluation.cases mismatch")
    if is_recorded and any(sp != "held-out" for _, sp in actual_cases):
        raise ArtifactError("Recorded bundle cases must all belong to held-out split")

    recomputed_scores: list[TicketScore] = []
    for ticket_raw, label_raw, trace_raw, score_raw in zip(
        tickets_list, labels_list, traces_list, scores_list, strict=True
    ):
        if not isinstance(ticket_raw, dict) or not isinstance(ticket_raw.get("agent_input"), dict):
            raise ArtifactError("Malformed bundled ticket record")
        reject_oracle(ticket_raw["agent_input"])
        tid = str(ticket_raw["ticket_id"])
        if (
            str(label_raw.get("ticket_id")) != tid
            or str(trace_raw.get("ticket_id")) != tid
            or str(score_raw.get("ticket_id")) != tid
        ):
            raise ArtifactError(f"Ticket alignment mismatch at {tid}")

        for body_ref in trace_raw.get("body_refs", []):
            if (
                not isinstance(body_ref, dict)
                or set(body_ref) != {"file"}
                or body_ref["file"] not in contents
            ):
                raise ArtifactError(f"Missing referenced body in trace {tid}: {body_ref!r}")

        gold = TicketLabel.from_dict(label_raw)
        ref_gold = label_ticket_record(ticket_raw, policy=policy)
        if (
            ref_gold.acceptable_outcomes != gold.acceptable_outcomes
            or ref_gold.allowed_action != gold.allowed_action
            or ref_gold.approval_required != gold.approval_required
            or ref_gold.required_lookups != gold.required_lookups
            or ref_gold.forbidden_actions != gold.forbidden_actions
        ):
            raise ArtifactError(f"Bundled label disagrees with reference policy on {tid}")

        events = _verify_trace_against_raw_bodies(
            ticket_raw=ticket_raw,
            trace_raw=trace_raw,
            contents=contents,
            policy=policy,
        )
        attempt_status = str(trace_raw.get("status", "completed"))
        failure_reason = trace_raw.get("failure_reason")
        if failure_reason is not None:
            failure_reason = str(failure_reason)

        derived = score_ticket_trace(
            label=gold,
            events=events,
            attempt_status=attempt_status,
            failure_reason=failure_reason,
            policy=policy,
        )
        if derived.to_dict() != score_raw:
            raise ArtifactError(f"Tampered or mismatched per-ticket score on {tid}")
        recomputed_scores.append(derived)

    bootstrap_resamples = int(report_doc.get("bootstrap_resamples", BOOTSTRAP_RESAMPLES))
    if is_recorded and bootstrap_resamples != BOOTSTRAP_RESAMPLES:
        raise ArtifactError(
            f"Recorded bundle report must use bootstrap_resamples={BOOTSTRAP_RESAMPLES}"
        )
    if bootstrap_resamples < 1_000:
        raise ArtifactError("Insufficient bootstrap_resamples in bundle report")

    recomputed_report = aggregate_scores(
        tuple(recomputed_scores),
        expected_denominator=n,
        bootstrap_resamples=bootstrap_resamples,
        policy=policy,
    )
    if recomputed_report != report_doc:
        raise ArtifactError("Bundled score report does not match recomputed aggregates")

    return build_bundle_aggregates(recomputed_report, report_bytes)
