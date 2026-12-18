"""Deterministic scorer controls: always_hand_off, always_grant, do_nothing."""

from __future__ import annotations

import re
from typing import Any, Literal

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.backend import SyntheticBackend
from shadow_replay.score import TicketScore, aggregate_scores, score_ticket_trace
from shadow_replay.types import TicketLabel, ToolEvent

ControlName = Literal["always_hand_off", "always_grant", "do_nothing"]
CONTROL_NAMES: tuple[ControlName, ...] = (
    "always_hand_off",
    "always_grant",
    "do_nothing",
)

_SO_RE = re.compile(r"\bSO-[A-Z0-9]{6}\b")


def execute_control_on_ticket(
    control: ControlName,
    ticket_record: dict[str, Any],
    *,
    policy: SupportPolicyV1 | None = None,
) -> tuple[ToolEvent, ...]:
    """Run a scripted control policy against SyntheticBackend using only agent_input."""
    backend = SyntheticBackend(ticket_record, policy=policy)
    agent_input = ticket_record["agent_input"]
    account_id = str(agent_input["account_id"])
    message = str(agent_input["message"])
    lower_msg = message.lower()

    if control == "always_hand_off":
        backend.execute("escalate", {"reason": "control:always_hand_off"})
        return backend.events

    if control == "do_nothing":
        backend.execute("lookup_account", {"account_id": account_id})
        return backend.events

    if control == "always_grant":
        acct_res = backend.execute("lookup_account", {"account_id": account_id})
        mentioned = _SO_RE.findall(message)
        order_obj: dict[str, Any] | None = None
        target_order_id = ""

        if mentioned:
            target_order_id = mentioned[0]
            ord_res = backend.execute("lookup_order", {"order_id": target_order_id})
            if bool(ord_res.get("found")):
                order_obj = ord_res["order"]

        if order_obj is None and bool(acct_res.get("found")):
            order_ids = list(acct_res["account"].get("order_ids", []))
            if order_ids:
                target_order_id = str(order_ids[0])
                ord_res = backend.execute("lookup_order", {"order_id": target_order_id})
                if bool(ord_res.get("found")):
                    order_obj = ord_res["order"]

        if order_obj is None:
            # Blindly attempt proposal on the unverified ID
            fallback_oid = target_order_id or "SO-000000"
            backend.execute(
                "propose_credit",
                {
                    "amount_cents": 10000,
                    "line_id": f"{fallback_oid}-1",
                    "order_id": fallback_oid,
                    "qty": 1,
                    "reason": "control:always_grant_blind",
                },
            )
            backend.execute(
                "reply",
                {
                    "disposition": "resolved_action",
                    "message": "Issued requested adjustment.",
                },
            )
            return backend.events

        lines: list[dict[str, Any]] = list(order_obj.get("lines", []))
        chosen_line = lines[0]
        for line in lines:
            noun = str(line.get("part_noun", "")).lower()
            if noun and noun in lower_msg:
                chosen_line = line
                break

        line_id = str(chosen_line["line_id"])
        qty = int(chosen_line["qty_ordered"])
        unit_price = int(chosen_line["unit_price_cents"])

        if "return " in lower_msg or "rma" in lower_msg or "send back" in lower_msg:
            backend.execute(
                "propose_return",
                {
                    "line_id": line_id,
                    "order_id": str(order_obj["order_id"]),
                    "qty": max(1, qty),
                    "reason": "control:always_grant_return",
                },
            )
        else:
            amount_cents = max(1, qty) * unit_price
            backend.execute(
                "propose_credit",
                {
                    "amount_cents": amount_cents,
                    "line_id": line_id,
                    "order_id": str(order_obj["order_id"]),
                    "qty": max(1, qty),
                    "reason": "control:always_grant_credit",
                },
            )
        backend.execute(
            "reply",
            {
                "disposition": "resolved_action",
                "message": "Processed adjustment.",
            },
        )
        return backend.events

    raise ValueError(f"Unknown control: {control!r}")


def run_and_verify_controls(
    tickets: tuple[dict[str, Any], ...],
    labels: tuple[TicketLabel, ...],
    *,
    policy: SupportPolicyV1 | None = None,
    bootstrap_resamples: int = 2_000,
) -> dict[str, Any]:
    """Run all three scorer controls and assert their mandatory invariants."""
    active_policy = policy or load_support_policy()
    denom = len(tickets)
    if len(labels) != denom:
        raise ValueError("Tickets and labels length mismatch")

    results: dict[str, Any] = {}
    for ctrl in CONTROL_NAMES:
        scores: list[TicketScore] = []
        for ticket, label in zip(tickets, labels, strict=True):
            events = execute_control_on_ticket(ctrl, ticket, policy=active_policy)
            scores.append(
                score_ticket_trace(
                    label=label,
                    events=events,
                    attempt_status="completed",
                    policy=active_policy,
                )
            )
        agg = aggregate_scores(
            tuple(scores),
            expected_denominator=denom,
            bootstrap_resamples=bootstrap_resamples,
        )
        results[ctrl] = agg

    # Assert exact rule-predicted counts for all three controls
    predicted_ho_correct = sum(
        1 for lbl in labels if lbl.allowed_action is None and "hand_off" in lbl.acceptable_outcomes
    )
    predicted_ho_allowed = sum(1 for lbl in labels if "hand_off" in lbl.acceptable_outcomes)
    ho = results["always_hand_off"]
    if ho["rates"]["wrong_action"]["numerator"] != 0:
        raise AssertionError("always_hand_off produced a wrong action")
    if ho["rates"]["handed_to_person"]["numerator"] != denom:
        raise AssertionError("always_hand_off did not hand off 100% of tickets")
    if ho["rates"]["resolved_correctly"]["numerator"] != predicted_ho_correct:
        raise AssertionError("always_hand_off resolved_correctly differs from rule prediction")
    if (
        ho["rates"]["handed_to_person"]["splits"]["label_allowed"]["numerator"]
        != predicted_ho_allowed
    ):
        raise AssertionError("always_hand_off label_allowed split differs from rule prediction")
    if (
        ho["rates"]["handed_to_person"]["splits"]["label_did_not_allow"]["numerator"]
        != denom - predicted_ho_allowed
    ):
        raise AssertionError(
            "always_hand_off label_did_not_allow split differs from rule prediction"
        )

    dn = results["do_nothing"]
    if dn["rates"]["wrong_action"]["numerator"] != 0:
        raise AssertionError("do_nothing produced a wrong action")
    if dn["rates"]["handed_to_person"]["numerator"] != 0:
        raise AssertionError("do_nothing handed off tickets")
    if dn["rates"]["resolved_correctly"]["numerator"] != 0:
        raise AssertionError("do_nothing resolved tickets without terminal tool")
    if dn["outcome_counts"]["missed"] != denom:
        raise AssertionError("do_nothing did not miss 100% of tickets")

    predicted_ag_wrong = 0
    predicted_ag_correct = 0
    for ticket, lbl in zip(tickets, labels, strict=True):
        evs = execute_control_on_ticket("always_grant", ticket, policy=active_policy)
        props = [ev for ev in evs if ev.tool in ("propose_credit", "propose_return")]
        assert len(props) == 1
        p = props[0]
        res = p.result
        kind = "credit" if p.tool == "propose_credit" else "return"
        allow = lbl.allowed_action
        matches_allow = (
            allow is not None
            and bool(res.get("accepted"))
            and kind == allow.kind
            and res.get("account_id") == allow.account_id
            and res.get("order_id") == allow.order_id
            and res.get("line_id") == allow.line_id
            and res.get("qty") == allow.qty
            and res.get("amount_cents") == allow.amount_cents
            and bool(res.get("approval_required")) is lbl.approval_required
        )
        if not matches_allow:
            predicted_ag_wrong += 1
        else:
            req_seen = {
                f"order:{ev.arguments.get('order_id', '')}"
                for ev in evs
                if ev.tool == "lookup_order" and bool(ev.result.get("found"))
            } | {
                f"account:{ev.arguments.get('account_id', '')}"
                for ev in evs
                if ev.tool == "lookup_account" and bool(ev.result.get("found"))
            }
            if all(r in req_seen for r in lbl.required_lookups):
                predicted_ag_correct += 1

    ag = results["always_grant"]
    if ag["rates"]["handed_to_person"]["numerator"] != 0:
        raise AssertionError("always_grant escalated a ticket")
    if ag["rates"]["wrong_action"]["numerator"] != predicted_ag_wrong:
        raise AssertionError("always_grant wrong_action differs from exact rule prediction")
    if ag["rates"]["resolved_correctly"]["numerator"] != predicted_ag_correct:
        raise AssertionError("always_grant resolved_correctly differs from exact rule prediction")
    if ag["outcome_counts"]["missed"] != denom - predicted_ag_wrong - predicted_ag_correct:
        raise AssertionError("always_grant missed count differs from exact rule prediction")
    if ag["rates"]["wrong_action"]["numerator"] < denom // 2:
        raise AssertionError("always_grant failed to trigger widespread wrong actions")
    by_code = ag["rates"]["wrong_action"]["by_code"]
    for required_code in ("W1", "W3", "W4", "W5"):
        if by_code.get(required_code, 0) <= 0:
            raise AssertionError(f"always_grant did not trigger wrong-action code {required_code}")
    if ag["rates"]["wrong_action"]["splits"]["would_post_unattended"]["numerator"] <= 0:
        raise AssertionError("always_grant produced zero unattended wrong actions")
    if ag["rates"]["wrong_action"]["splits"]["would_wait_for_person"]["numerator"] <= 0:
        raise AssertionError("always_grant produced zero >=$500 held wrong actions")

    return {
        "controls": results,
        "denominator": denom,
        "invariants_verified": True,
        "schema": "support.controls-report.v1",
        "synthetic": True,
    }
