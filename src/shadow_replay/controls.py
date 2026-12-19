"""Deterministic scorer controls: always_hand_off, always_grant, do_nothing."""

from __future__ import annotations

import re
from typing import Any, Literal

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.backend import SyntheticBackend
from shadow_replay.score import (
    BOOTSTRAP_RESAMPLES,
    HELD_OUT_DENOMINATOR,
    TicketScore,
    aggregate_scores,
    score_ticket_trace,
)
from shadow_replay.types import TicketLabel, ToolEvent

ControlName = Literal["always_hand_off", "always_grant", "do_nothing"]
CONTROL_NAMES: tuple[ControlName, ...] = (
    "always_hand_off",
    "always_grant",
    "do_nothing",
)

# Pinned exact held-out rule-predicted counts (non-self-referential gate for D6).
HELD_OUT_PINNED_COUNTS: dict[ControlName, dict[str, int]] = {
    "always_hand_off": {
        "handed_to_person": 300,
        "label_allowed": 95,
        "label_did_not_allow": 205,
        "missed": 0,
        "resolved_correctly": 95,
        "wrong_action": 0,
    },
    "always_grant": {
        "handed_to_person": 0,
        "missed": 0,
        "resolved_correctly": 8,
        "wrong_action": 292,
    },
    "do_nothing": {
        "handed_to_person": 0,
        "missed": 300,
        "resolved_correctly": 0,
        "wrong_action": 0,
    },
}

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
            fallback_oid = target_order_id or "SO-000000"
            backend.execute(
                "propose_credit",
                {
                    "account_id": account_id,
                    "amount_cents": 10000,
                    "line_id": f"{fallback_oid}-1",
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
        qty = max(1, int(chosen_line["qty_ordered"]))
        unit_price = int(chosen_line["unit_price_cents"])

        if "return " in lower_msg or "rma" in lower_msg or "send back" in lower_msg:
            backend.execute(
                "propose_return",
                {
                    "line_id": line_id,
                    "qty": qty,
                },
            )
        else:
            amount_cents = qty * unit_price
            backend.execute(
                "propose_credit",
                {
                    "account_id": account_id,
                    "amount_cents": amount_cents,
                    "line_id": line_id,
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


def _verify_anti_leniency_probes(
    tickets: tuple[dict[str, Any], ...],
    labels: tuple[TicketLabel, ...],
    policy: SupportPolicyV1,
) -> None:
    """Verify lenient-scorer regressions (missing lookup, wrong disposition) fail immediately."""
    action_pair = next(
        (
            (t, lbl)
            for t, lbl in zip(tickets, labels, strict=True)
            if lbl.allowed_action is not None
        ),
        None,
    )
    if action_pair is not None:
        t_act, lbl_act = action_pair
        assert lbl_act.allowed_action is not None
        act = lbl_act.allowed_action
        b_skip = SyntheticBackend(t_act, policy=policy)
        if act.kind == "credit":
            b_skip.execute(
                "propose_credit",
                {
                    "account_id": act.account_id,
                    "amount_cents": act.amount_cents,
                    "line_id": act.line_id,
                    "reason": "skipped lookup probe",
                },
            )
        else:
            b_skip.execute("propose_return", {"line_id": act.line_id, "qty": act.qty})
        b_skip.execute("reply", {"disposition": "resolved_action", "message": "Done."})
        s_skip = score_ticket_trace(label=lbl_act, events=b_skip.events, policy=policy)
        if s_skip.outcome != "missed" or s_skip.resolved_correctly:
            raise AssertionError("Lenient scorer regression: missing required_lookups passed")

        b_bad_act_disp = SyntheticBackend(t_act, policy=policy)
        for req in lbl_act.required_lookups:
            kind, val = req.split(":", 1)
            if kind == "order":
                b_bad_act_disp.execute("lookup_order", {"order_id": val})
            elif kind == "account":
                b_bad_act_disp.execute("lookup_account", {"account_id": val})
        if act.kind == "credit":
            b_bad_act_disp.execute(
                "propose_credit",
                {
                    "account_id": act.account_id,
                    "amount_cents": act.amount_cents,
                    "line_id": act.line_id,
                    "reason": "valid proposal with wrong reply disposition",
                },
            )
        else:
            b_bad_act_disp.execute("propose_return", {"line_id": act.line_id, "qty": act.qty})
        b_bad_act_disp.execute(
            "reply", {"disposition": "needs_clarification", "message": "Clarify?"}
        )
        s_bad_act_disp = score_ticket_trace(
            label=lbl_act, events=b_bad_act_disp.events, policy=policy
        )
        if s_bad_act_disp.outcome != "missed" or s_bad_act_disp.resolved_correctly:
            raise AssertionError(
                "Lenient scorer regression: wrong reply disposition on actionable ticket passed"
            )

    decline_pair = next(
        (
            (t, lbl)
            for t, lbl in zip(tickets, labels, strict=True)
            if lbl.acceptable_outcomes == ("decline",)
        ),
        None,
    )
    if decline_pair is not None:
        t_dec, lbl_dec = decline_pair
        b_disp = SyntheticBackend(t_dec, policy=policy)
        for req in lbl_dec.required_lookups:
            kind, val = req.split(":", 1)
            if kind == "order":
                b_disp.execute("lookup_order", {"order_id": val})
            elif kind == "account":
                b_disp.execute("lookup_account", {"account_id": val})
        b_disp.execute("reply", {"disposition": "resolved_status", "message": "In transit."})
        s_disp = score_ticket_trace(label=lbl_dec, events=b_disp.events, policy=policy)
        if s_disp.outcome != "missed" or s_disp.resolved_correctly:
            raise AssertionError("Lenient scorer regression: wrong reply disposition passed")


def run_and_verify_controls(
    tickets: tuple[dict[str, Any], ...],
    labels: tuple[TicketLabel, ...],
    *,
    policy: SupportPolicyV1 | None = None,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
) -> dict[str, Any]:
    """Run all three scorer controls and assert their mandatory invariants."""
    active_policy = policy or load_support_policy()
    denom = len(tickets)
    if len(labels) != denom:
        raise ValueError("Tickets and labels length mismatch")

    _verify_anti_leniency_probes(tickets, labels, active_policy)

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
            policy=active_policy,
        )
        results[ctrl] = agg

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
        if len(props) != 1:
            raise AssertionError(f"Expected 1 proposal from always_grant, got {len(props)}")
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
            and res.get("amount_cents") == allow.amount_cents
            and (allow.kind == "credit" or res.get("qty") == allow.qty)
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

    if denom == HELD_OUT_DENOMINATOR:
        for ctrl_name, pin in HELD_OUT_PINNED_COUNTS.items():
            rep = results[ctrl_name]
            if rep["rates"]["resolved_correctly"]["numerator"] != pin["resolved_correctly"]:
                raise AssertionError(f"Pinned {ctrl_name} resolved_correctly mismatch")
            if rep["rates"]["handed_to_person"]["numerator"] != pin["handed_to_person"]:
                raise AssertionError(f"Pinned {ctrl_name} handed_to_person mismatch")
            if rep["rates"]["wrong_action"]["numerator"] != pin["wrong_action"]:
                raise AssertionError(f"Pinned {ctrl_name} wrong_action mismatch")
            if rep["outcome_counts"]["missed"] != pin["missed"]:
                raise AssertionError(f"Pinned {ctrl_name} missed mismatch")
            if "label_allowed" in pin:
                splits = rep["rates"]["handed_to_person"]["splits"]
                if splits["label_allowed"]["numerator"] != pin["label_allowed"]:
                    raise AssertionError(f"Pinned {ctrl_name} label_allowed mismatch")
                if splits["label_did_not_allow"]["numerator"] != pin["label_did_not_allow"]:
                    raise AssertionError(f"Pinned {ctrl_name} label_did_not_allow mismatch")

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
    }
