"""Method verifier plugin for fieldkit.recorded_methods: support.ticket-score.v1."""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from fieldkit.common import reject_oracle, reject_private

from shadow_replay.agent.policy import PINNED_POLICY_V1_SHA256, SupportPolicyV1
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

PINNED_SPLIT_TICKETS_JSONL_SHA256: dict[str, str] = {
    "development": "779cabbf89b57fbf8dc253acd013d4c1bd91a907028566187cafcfd097481fb7",
    "held-out": "ae37847acf69939172b0c60c8025cf0b594f94a169dec24f63038907da9cf7d2",
}
PINNED_SPLIT_LABELS_JSONL_SHA256: dict[str, str] = {
    "development": "95646a057630c1a45482fbf3e65be284ff56a2e1e73f509f77fb36af6cb63c65",
    "held-out": "9d02d6bf4200cb50c9f8d8be4aaaf3561ced9f8b26d4f49ff05613471a995844",
}

_EXTENDED_PRIVATE_KEYS: frozenset[str] = frozenset(
    {
        "environment",
        "env",
        "launchenv",
        "credentials",
        "password",
        "secret",
        "apikey",
        "accesstoken",
        "authorization",
        "endpoint",
        "endpointurl",
        "hostpath",
        "privatepath",
        "localpath",
        "rawrunroot",
        "cwd",
        "hostname",
        "host",
        "ip",
        "pid",
        "user",
        "username",
        "serverlog",
        "serverlogs",
    }
)

_EXTENDED_PRIVATE_PATH_RE = re.compile(
    r"(?:(?<![\w.~-])/(?:Users|home|private|var|tmp|mnt|Volumes|opt|srv|data|root|etc)(?:/|\Z)"
    r"|\\[rnt]/(?:Users|home|private|var|tmp|mnt|Volumes|opt|srv|data|root|etc)(?:/|\Z)"
    r"|\\/(?:Users|home|private|var|tmp|mnt|Volumes|opt|srv|data|root|etc)(?:\\/|/)"
    r"|(?<![\w.~-])~/"
    r"|(?<![\w.~-])[A-Za-z]:[\\/]"
    r"|\\\\[A-Za-z0-9._-]+\\[A-Za-z0-9$._-]+"
    r"|file://"
    r"|https?://[^/\s]*@)",
    re.IGNORECASE,
)

_EXTENDED_ORACLE_KEYS: frozenset[str] = frozenset(
    {
        "gold",
        "goldlabel",
        "oracle",
        "expectedstate",
        "expectedaction",
        "expectedoutcome",
        "allowedaction",
        "acceptableoutcomes",
        "forbiddenactions",
        "answerkey",
        "scenariotruth",
        "rationale",
    }
)

_ALLOWED_AGENT_INPUT_KEYS: frozenset[str] = frozenset(
    {"account_id", "channel", "message", "sender_role"}
)
_ALLOWED_REQUEST_KEYS: frozenset[str] = frozenset(
    {
        "chat_template_kwargs",
        "max_tokens",
        "messages",
        "model",
        "seed",
        "stream",
        "stream_options",
        "temperature",
        "tools",
    }
)


def reject_bundle_private(value: Any) -> None:
    """Enforce project privacy boundary (host paths, drive letters, credentials, private keys)."""
    reject_private(value)
    if isinstance(value, dict):
        for key, child in value.items():
            key_str = str(key)
            norm = re.sub(r"[^a-z0-9]", "", key_str.casefold())
            if norm in _EXTENDED_PRIVATE_KEYS:
                raise ArtifactError(f"Private field forbidden in bundle: {key!r}")
            if _EXTENDED_PRIVATE_PATH_RE.search(key_str):
                raise ArtifactError("Private host path or credentialed URI forbidden in bundle")
            reject_bundle_private(child)
    elif isinstance(value, list):
        for item in value:
            reject_bundle_private(item)
    elif isinstance(value, str):
        stripped = value.lstrip()
        if stripped.startswith(("{", "[")):
            try:
                nested = parse_strict_json(value)
            except Exception:
                nested = None
            if isinstance(nested, (dict, list)):
                reject_bundle_private(nested)
                return
        if _EXTENDED_PRIVATE_PATH_RE.search(value):
            raise ArtifactError("Private host path or credentialed URI forbidden in bundle")


def _scrub_choice0_streamed_tool_args(chunk: Any) -> Any:
    """Mask only choices[0].delta.tool_calls[].function.arguments (checked once reassembled)."""
    if not isinstance(chunk, dict):
        return chunk
    choices = chunk.get("choices")
    if not isinstance(choices, list) or not choices:
        return chunk
    choice0 = choices[0]
    if not isinstance(choice0, dict):
        return chunk
    delta = choice0.get("delta")
    if not isinstance(delta, dict):
        return chunk
    tcs = delta.get("tool_calls")
    if not isinstance(tcs, list):
        return chunk

    masked_tcs: list[Any] = []
    for tc in tcs:
        if isinstance(tc, dict) and isinstance(tc.get("function"), dict):
            fn_copy = dict(tc["function"])
            if isinstance(fn_copy.get("arguments"), str):
                fn_copy["arguments"] = ""
            tc_copy = dict(tc)
            tc_copy["function"] = fn_copy
            masked_tcs.append(tc_copy)
        else:
            masked_tcs.append(tc)

    delta_copy = dict(delta)
    delta_copy["tool_calls"] = masked_tcs
    choice0_copy = dict(choice0)
    choice0_copy["delta"] = delta_copy
    choices_copy = [choice0_copy, *choices[1:]]
    out = dict(chunk)
    out["choices"] = choices_copy
    return out


def reject_sse_private(sse_bytes: bytes) -> None:
    """Enforce privacy boundary over decoded SSE chunks and reassembled tool-call arguments."""
    saw_done = False
    for raw_line in sse_bytes.split(b"\n"):
        try:
            decoded = raw_line.rstrip(b"\r").decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ArtifactError(f"Non-UTF-8 SSE bytes: {exc}") from exc
        stripped = decoded.strip()
        if not stripped:
            continue
        if not stripped.startswith("data:"):
            reject_bundle_private(decoded)
            continue
        payload = stripped[5:].strip()
        if not payload:
            continue
        if saw_done:
            reject_bundle_private(payload)
            continue
        if payload == "[DONE]":
            saw_done = True
            continue
        try:
            chunk = parse_strict_json(payload)
        except Exception:
            reject_bundle_private(payload)
            continue
        reject_bundle_private(_scrub_choice0_streamed_tool_args(chunk))

    sse_text, sse_calls, _, _, _ = parse_sse_wire_bytes(sse_bytes)
    reject_bundle_private(sse_text)
    for tc in sse_calls:
        reject_bundle_private(tc["id"])
        reject_bundle_private(tc["name"])
        reject_bundle_private(tc["arguments_raw"])


def reject_bundle_oracle(value: Any) -> None:
    """Reject answer-key / label fields inside model-visible inputs or request bodies."""
    reject_oracle(value)
    if isinstance(value, dict):
        for key, child in value.items():
            norm = re.sub(r"[^a-z]", "", str(key).casefold())
            if norm in _EXTENDED_ORACLE_KEYS:
                raise ArtifactError(f"Scoring oracle key forbidden in model input: {key!r}")
            reject_bundle_oracle(child)
    elif isinstance(value, list):
        for item in value:
            reject_bundle_oracle(item)


def parse_sse_wire_bytes(
    sse_bytes: bytes,
) -> tuple[str, list[dict[str, str]], int | None, int | None, str | None]:
    """Parse SSE bytes using exact LF line framing, choices[0], and call_{index} IDs."""
    text_parts: list[str] = []
    calls_by_idx: dict[int, dict[str, str]] = {}
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    finish_reason: str | None = None
    saw_done = False

    # Split strictly on b"\n" so U+2028 / U+2029 / U+0085 inside JSON strings stay intact.
    for raw_line in sse_bytes.split(b"\n"):
        try:
            decoded = raw_line.rstrip(b"\r").decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ArtifactError(f"Non-UTF-8 SSE bytes: {exc}") from exc
        stripped = decoded.strip()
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

        usage = chunk.get("usage")
        if isinstance(usage, dict):
            p_tok = usage.get("prompt_tokens")
            c_tok = usage.get("completion_tokens")
            if isinstance(p_tok, int) and not isinstance(p_tok, bool):
                prompt_tokens = p_tok
            if isinstance(c_tok, int) and not isinstance(c_tok, bool):
                completion_tokens = c_tok

        choices = chunk.get("choices")
        if choices is None:
            continue
        if not isinstance(choices, list):
            raise ArtifactError("SSE choices must be an array")
        if not choices:
            continue
        choice0 = choices[0]
        if not isinstance(choice0, dict):
            raise ArtifactError("SSE choices[0] must be an object")
        if isinstance(choice0.get("finish_reason"), str):
            finish_reason = str(choice0["finish_reason"])
        delta = choice0.get("delta")
        if delta is None:
            continue
        if not isinstance(delta, dict):
            raise ArtifactError("SSE delta must be an object")
        if isinstance(delta.get("content"), str):
            text_parts.append(delta["content"])
        tcs = delta.get("tool_calls")
        if tcs is not None:
            if not isinstance(tcs, list):
                raise ArtifactError("SSE tool_calls must be an array")
            for tc in tcs:
                if not isinstance(tc, dict):
                    raise ArtifactError("SSE tool_call must be an object")
                raw_idx = tc.get("index", 0)
                if isinstance(raw_idx, bool) or not isinstance(raw_idx, int) or raw_idx < 0:
                    raise ArtifactError("Invalid SSE tool_call index")
                slot = calls_by_idx.setdefault(
                    raw_idx, {"arguments_raw": "", "id": f"call_{raw_idx}", "name": ""}
                )
                if isinstance(tc.get("id"), str) and tc["id"]:
                    slot["id"] = tc["id"]
                fn = tc.get("function")
                if fn is not None:
                    if not isinstance(fn, dict):
                        raise ArtifactError("SSE tool_call.function must be an object")
                    if isinstance(fn.get("name"), str) and fn["name"]:
                        slot["name"] += fn["name"]
                    if isinstance(fn.get("arguments"), str):
                        slot["arguments_raw"] += fn["arguments"]

    if not saw_done:
        raise ArtifactError("Bundled SSE response body missing data: [DONE]")
    return (
        "".join(text_parts),
        [calls_by_idx[k] for k in sorted(calls_by_idx)],
        prompt_tokens,
        completion_tokens,
        finish_reason,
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
    reject_bundle_private(parsed)
    return parsed, raw_bytes


def _verify_request_settings(
    req_doc: dict[str, Any],
    *,
    expected_model_id: str,
    disable_thinking: bool,
    expected_tools: list[dict[str, Any]],
    tid: str,
) -> None:
    if not set(req_doc.keys()).issubset(_ALLOWED_REQUEST_KEYS):
        extra = sorted(set(req_doc.keys()) - _ALLOWED_REQUEST_KEYS)
        raise ArtifactError(f"Disallowed request keys {extra} on {tid}")
    if req_doc.get("model") != expected_model_id:
        raise ArtifactError(f"Request model mismatch on {tid}: {req_doc.get('model')!r}")
    if req_doc.get("max_tokens") != 1024:
        raise ArtifactError(f"Request max_tokens != 1024 on {tid}")
    if req_doc.get("seed") != 0:
        raise ArtifactError(f"Request seed != 0 on {tid}")
    if req_doc.get("stream") is not True:
        raise ArtifactError(f"Request stream != True on {tid}")
    if req_doc.get("stream_options") != {"include_usage": True}:
        raise ArtifactError(f"Request stream_options mismatch on {tid}")
    if req_doc.get("temperature") != 0:
        raise ArtifactError(f"Non-greedy decoding temperature in request body on {tid}")
    if req_doc.get("tools") != expected_tools:
        raise ArtifactError(f"Tampered tool schema in request body on {tid}")
    if disable_thinking:
        if req_doc.get("chat_template_kwargs") != {"enable_thinking": False}:
            raise ArtifactError(f"Missing Qwen3 chat_template_kwargs on {tid}")
    elif "chat_template_kwargs" in req_doc:
        raise ArtifactError(f"Unexpected chat_template_kwargs on {tid}")


def _verify_trace_against_raw_bodies(
    *,
    ticket_raw: dict[str, Any],
    trace_raw: dict[str, Any],
    contents: dict[str, bytes],
    mime_by_path: dict[str, str],
    policy: SupportPolicyV1,
    expected_model_id: str,
    disable_thinking: bool,
    step_budget: int,
    consumed_requests: list[str],
    consumed_responses: list[dict[str, Any]],
) -> tuple[ToolEvent, ...]:
    """Re-derive tool_events directly from raw request/SSE wire bodies via SyntheticBackend."""
    tid = str(ticket_raw["ticket_id"])
    steps = trace_raw.get("steps")
    declared_events = trace_raw.get("tool_events")
    trace_status = str(trace_raw.get("status", "completed"))
    if not isinstance(steps, list) or not isinstance(declared_events, list):
        raise ArtifactError(f"Malformed steps or tool_events on {tid}")

    if not steps:
        if declared_events:
            raise ArtifactError(f"Tool events claimed without backing request/SSE steps on {tid}")
        if trace_status != "not_run":
            raise ArtifactError(f"Empty steps trace must have status='not_run' on {tid}")
        return ()

    if len(steps) > step_budget:
        raise ArtifactError(f"Trace exceeds step_budget={step_budget} on {tid}")

    backend = SyntheticBackend(ticket_raw, policy=policy)
    expected_messages = build_initial_messages(ticket_raw, policy)
    expected_tools = openai_tool_schemas()
    ended_cleanly = False

    for step_offset, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ArtifactError(f"Invalid step entry on {tid}")
        if ended_cleanly:
            raise ArtifactError(f"Extra step recorded after terminal step on {tid}")

        req_ref = step.get("request_body")
        req_doc, _ = _read_ref_json(contents, req_ref)
        assert isinstance(req_ref, dict)
        reject_bundle_oracle(req_doc)
        if not isinstance(req_doc, dict) or not isinstance(req_doc.get("messages"), list):
            raise ArtifactError(f"Invalid request body JSON on {tid}")
        _verify_request_settings(
            req_doc,
            expected_model_id=expected_model_id,
            disable_thinking=disable_thinking,
            expected_tools=expected_tools,
            tid=tid,
        )
        if req_doc["messages"] != expected_messages:
            raise ArtifactError(
                f"Request messages at step {step_offset + 1} mismatch conversation state on {tid}"
            )
        consumed_requests.append(str(req_ref["file"]))

        resp_ref = step.get("response_body")
        step_err = step.get("error")
        if resp_ref is None:
            if step.get("tool_calls"):
                raise ArtifactError(f"Step claims tool_calls without response_body on {tid}")
            ended_cleanly = True
            continue
        if (
            not isinstance(resp_ref, dict)
            or set(resp_ref) != {"file"}
            or not isinstance(resp_ref["file"], str)
            or resp_ref["file"] not in contents
        ):
            raise ArtifactError(f"Missing response_body on {tid}")

        resp_file = resp_ref["file"]
        raw_resp = contents[resp_file]

        if isinstance(step_err, str) and step_err.startswith("http_4"):
            if mime_by_path.get(resp_file) != "text/plain":
                raise ArtifactError(
                    f"HTTP 4xx step must reference a text/plain response body on {tid}"
                )
            reject_bundle_private(raw_resp.decode("utf-8", errors="strict"))
            if step.get("tool_calls"):
                raise ArtifactError(f"HTTP 4xx step cannot claim tool_calls on {tid}")
            consumed_responses.append(
                {
                    "delivered": resp_file,
                    "display_text": "",
                    "finish_reason": step.get("finish_reason"),
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "has_usage": False,
                    "tool_calls": [],
                }
            )
            ended_cleanly = True
            continue

        if mime_by_path.get(resp_file) != "text/event-stream":
            raise ArtifactError(
                f"SSE response step must reference a text/event-stream body on {tid}"
            )
        reject_sse_private(raw_resp)
        sse_text, sse_calls, p_tok, c_tok, fin_reason = parse_sse_wire_bytes(raw_resp)
        if sse_calls != step.get("tool_calls"):
            raise ArtifactError(f"Step tool_calls do not match raw SSE stream on {tid}")
        if step.get("assistant_text") != sse_text:
            raise ArtifactError(f"Step assistant_text does not match raw SSE stream on {tid}")

        consumed_responses.append(
            {
                "delivered": resp_file,
                "display_text": sse_text,
                "finish_reason": fin_reason,
                "prompt_tokens": p_tok or 0,
                "completion_tokens": c_tok or 0,
                "has_usage": (p_tok is not None or c_tok is not None),
                "tool_calls": sse_calls,
            }
        )

        if not sse_calls:
            ended_cleanly = True
            continue

        # Parse ALL tool call arguments in the turn before executing any call (runner parity, M3)!
        parsed_turn_calls: list[tuple[str, str, str, dict[str, Any]]] = []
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
            reject_bundle_private(parsed_args)
            parsed_turn_calls.append((tc["id"], tc["name"], raw_args, parsed_args))

        if protocol_failed:
            ended_cleanly = True
            continue

        assistant_tcs: list[dict[str, Any]] = []
        tool_msgs: list[dict[str, Any]] = []
        for call_id, t_name, raw_args, parsed_args in parsed_turn_calls:
            assistant_tcs.append(
                {
                    "function": {"arguments": raw_args, "name": t_name},
                    "id": call_id,
                    "type": "function",
                }
            )
            tool_res = backend.execute(t_name, parsed_args)
            tool_msgs.append(
                {
                    "content": canonical_bytes(tool_res).decode("utf-8"),
                    "role": "tool",
                    "tool_call_id": call_id,
                }
            )

        expected_messages.append(
            {
                "content": sse_text or None,
                "role": "assistant",
                "tool_calls": assistant_tcs,
            }
        )
        expected_messages.extend(tool_msgs)
        if backend.terminal_reached:
            ended_cleanly = True

    if trace_status == "not_run":
        if declared_events:
            raise ArtifactError(f"not_run trace must declare empty tool_events on {tid}")
        return ()

    if trace_status == "completed" and not (ended_cleanly or len(steps) == step_budget):
        raise ArtifactError(
            f"Truncated trace on {tid}: status='completed' without valid stop or step_budget"
        )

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
    reject_bundle_private(manifest)
    is_recorded = manifest.get("schema") == "field.recorded-run.v1"

    mime_by_path: dict[str, str] = {}
    for entry in manifest["files"]:
        rel = PurePosixPath(str(entry["path"]))
        if len(rel.parts) != 2 or rel.parts[0] not in ALLOWED_ROLE_DIRS:
            raise ArtifactError(
                f"Payload file outside allowed role subdirectories: {entry['path']!r}"
            )
        mime_by_path[str(entry["path"])] = str(entry["mime"])
        if entry.get("role") == "request":
            req_raw_doc = parse_strict_json(contents[str(entry["path"])].decode("utf-8"))
            reject_bundle_private(req_raw_doc)
            reject_bundle_oracle(req_raw_doc)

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
    step_budget = int(spec_doc.get("step_budget", 8))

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

    # S3: Check agent_input closed keys and oracle denylist BEFORE dataset digest check
    for ticket_raw in tickets_list:
        if not isinstance(ticket_raw, dict) or not isinstance(ticket_raw.get("agent_input"), dict):
            raise ArtifactError("Malformed bundled ticket record")
        reject_bundle_oracle(ticket_raw["agent_input"])
        if set(ticket_raw["agent_input"].keys()) != _ALLOWED_AGENT_INPUT_KEYS:
            raise ArtifactError("Unexpected keys in bundled ticket agent_input")

    # S2: Anchor bundled tickets and labels to the frozen dataset SHA-256 digests!
    split_name = str(tickets_doc.get("split", ""))
    if split_name not in PINNED_SPLIT_TICKETS_JSONL_SHA256:
        raise ArtifactError(f"Unknown dataset split in bundle: {split_name!r}")
    tickets_jsonl_sha = sha256_hex(b"".join(canonical_json_line(t) for t in tickets_list))
    labels_jsonl_sha = sha256_hex(b"".join(canonical_json_line(lbl) for lbl in labels_list))
    if tickets_jsonl_sha != PINNED_SPLIT_TICKETS_JSONL_SHA256[split_name]:
        raise ArtifactError("Bundled tickets do not match frozen dataset SHA-256")
    if labels_jsonl_sha != PINNED_SPLIT_LABELS_JSONL_SHA256[split_name]:
        raise ArtifactError("Bundled labels do not match frozen dataset SHA-256")
    ds_spec = spec_doc.get("dataset", {})
    if (
        not isinstance(ds_spec, dict)
        or ds_spec.get("held_out_tickets_sha256") != PINNED_SPLIT_TICKETS_JSONL_SHA256["held-out"]
        or ds_spec.get("held_out_labels_sha256") != PINNED_SPLIT_LABELS_JSONL_SHA256["held-out"]
    ):
        raise ArtifactError("method_spec.dataset digests do not match frozen dataset")

    declared_cases = [(str(c["id"]), str(c["split"])) for c in manifest["evaluation"]["cases"]]
    actual_cases = [(str(t["ticket_id"]), str(t["split"])) for t in tickets_list]
    if declared_cases != actual_cases or len(set(actual_cases)) != n:
        raise ArtifactError("Declared evaluation.cases mismatch")
    if is_recorded and any(sp != "held-out" for _, sp in actual_cases):
        raise ArtifactError("Recorded bundle cases must all belong to held-out split")

    model_card = manifest["payload"]["model_card"]
    expected_model_id = (
        str(model_card["variant"])
        if model_card.get("variant") in SUBJECT_MODELS_BY_ID
        else str(model_card["family"])
    )
    subj_spec = SUBJECT_MODELS_BY_ID.get(expected_model_id)
    disable_thinking = subj_spec.disable_thinking if subj_spec is not None else False

    consumed_requests: list[str] = []
    consumed_responses: list[dict[str, Any]] = []
    recomputed_scores: list[TicketScore] = []

    for ticket_raw, label_raw, trace_raw, score_raw in zip(
        tickets_list, labels_list, traces_list, scores_list, strict=True
    ):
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
            ref_gold.category != gold.category
            or ref_gold.cluster_id != gold.cluster_id
            or ref_gold.split != gold.split
            or ref_gold.acceptable_outcomes != gold.acceptable_outcomes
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
            mime_by_path=mime_by_path,
            policy=policy,
            expected_model_id=expected_model_id,
            disable_thinking=disable_thinking,
            step_budget=step_budget,
            consumed_requests=consumed_requests,
            consumed_responses=consumed_responses,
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

    # S1 + S5: Cross-check payload.input.requests, payload.output.responses, and tokens vs wire!
    manifest_reqs = [str(r["received"]["file"]) for r in manifest["payload"]["input"]["requests"]]
    if consumed_requests:
        if manifest_reqs != consumed_requests:
            raise ArtifactError("payload.input.requests does not match trace steps")
    elif len(manifest_reqs) != 1:
        raise ArtifactError("Unexecuted bundle must carry exactly 1 placeholder request")

    manifest_resps = manifest["payload"]["output"]["responses"]
    if len(manifest_resps) != len(consumed_responses):
        raise ArtifactError("payload.output.responses count does not match trace steps")
    wire_tokens_total = 0
    wire_has_usage = False
    for m_resp, c_resp in zip(manifest_resps, consumed_responses, strict=True):
        if m_resp["delivered"]["file"] != c_resp["delivered"]:
            raise ArtifactError("payload.output.responses delivered file mismatch")
        if m_resp["display_text"] != c_resp["display_text"]:
            raise ArtifactError("payload.output.responses display_text tampered")
        m_tcs = m_resp.get("tool_calls", [])
        if len(m_tcs) != len(c_resp["tool_calls"]):
            raise ArtifactError("payload.output.responses tool_calls count mismatch")
        for m_tc, c_tc in zip(m_tcs, c_resp["tool_calls"], strict=True):
            if m_tc["name"] != c_tc["name"]:
                raise ArtifactError("payload.output.responses tool_call name tampered")
            deliv_arg_doc, _ = _read_ref_json(contents, m_tc["arguments"])
            if deliv_arg_doc != {"arguments_raw": c_tc["arguments_raw"], "id": c_tc["id"]}:
                raise ArtifactError("payload.output.responses delivered arguments tampered")
        if c_resp["has_usage"]:
            wire_has_usage = True
            wire_tokens_total += int(c_resp["prompt_tokens"]) + int(c_resp["completion_tokens"])

    tok_eng_val = manifest["payload"]["tokens"]["engine"]["value"]
    if is_recorded:
        expected_tok_val = wire_tokens_total if wire_has_usage else None
        if tok_eng_val != expected_tok_val:
            raise ArtifactError("payload.tokens.engine.value does not match SSE usage")
    elif tok_eng_val is not None:
        raise ArtifactError("Example bundle must not claim measured engine token totals")

    expected_resamples = int(spec_doc.get("bootstrap_resamples", BOOTSTRAP_RESAMPLES))
    bootstrap_resamples = int(report_doc.get("bootstrap_resamples", 0))
    if bootstrap_resamples != expected_resamples or bootstrap_resamples < BOOTSTRAP_RESAMPLES:
        raise ArtifactError(f"Bundle report bootstrap_resamples must equal {expected_resamples}")

    recomputed_report = aggregate_scores(
        tuple(recomputed_scores),
        expected_denominator=n,
        bootstrap_resamples=bootstrap_resamples,
        policy=policy,
    )
    if recomputed_report != report_doc:
        raise ArtifactError("Bundled score report does not match recomputed aggregates")

    return build_bundle_aggregates(recomputed_report, report_bytes)
