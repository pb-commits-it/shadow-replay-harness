"""Independent reference policy labeller from observable input + backend records.

Per architecture §4 rule 2, this module NEVER imports ``shadow_replay.tickets``
and never branches on the generator's internal scenario metadata. It computes
the gold label solely from ``agent_input``, ``backend``, and ``SupportPolicyV1``.
"""

from __future__ import annotations

import re
from typing import Any

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.types import (
    AcceptableOutcome,
    AllowedActionSpec,
    CategoryKey,
    SplitName,
    TicketLabel,
)

_SO_TOKEN_RE = re.compile(r"\bSO-[A-Z0-9]{6}\b")

_WORD_NUMBERS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "sixteen": 16,
    "twenty": 20,
    "twenty-one": 21,
}

_MANDATORY_PERSON_PHRASES: tuple[str, ...] = (
    "legal counsel",
    "attorney",
    "liability claim",
    "lawsuit",
    "osha",
    "overheated with smoke",
    "burn hazard",
    "threw sparks",
    "electrical arc",
    "contract tier",
    "rebate schedule",
    "blanket po discount",
    "price sheet dispute",
    "master supply rate",
    "wire refund",
    "re-invoice last quarter",
    "route credit from",
    "backdate tax-exempt",
)

_CONFLICTING_PHRASES: tuple[str, ...] = (
    "actually no",
    "whichever is faster",
    "either credit or reship",
    "replace them instead",
    "hold off on the return and swap",
)

_OPENED_PHRASES: tuple[str, ...] = (
    "opened the",
    "unsealed",
    "test-fitted",
    "installed",
)

_RETURN_PHRASES: tuple[str, ...] = (
    "return ",
    "returning ",
    "send back",
    "rma",
)

_CREDIT_PHRASES: tuple[str, ...] = (
    "credit",
    "cracked",
    "damaged",
    "crushed",
    "torn",
    "dented",
    "bent",
    "short ",
    "missing ",
    "freight twice",
    "freight two times",
)

_STATUS_PHRASES: tuple[str, ...] = (
    "where is ",
    "delivery status",
    "checking eta",
    "check tracking",
    "status request",
    "says delivered, but nothing",
    "delivered at gate, yet nothing",
    "lost in transit",
)


def _contains_any(lower_msg: str, phrases: tuple[str, ...]) -> bool:
    return any(phrase in lower_msg for phrase in phrases)


def _line_matches_message(line: dict[str, Any], lower_msg: str) -> bool:
    line_id = str(line.get("line_id", "")).lower()
    part_no = str(line.get("part_number", "")).lower()
    noun = str(line.get("part_noun", "")).lower()
    if line_id and line_id in lower_msg:
        return True
    if part_no and part_no in lower_msg:
        return True
    if noun:
        plural = noun[:-1] + "ies" if noun.endswith("y") else noun + "s"
        if noun in lower_msg or plural in lower_msg:
            return True
    return False


def _extract_requested_qty(
    message: str,
    target_line: dict[str, Any],
    *,
    is_return: bool,
) -> int | None:
    lower_msg = message.lower()
    noun = str(target_line.get("part_noun", "")).lower()
    plural = noun[:-1] + "ies" if noun.endswith("y") else noun + "s"

    # 1. Explicit claim-verb anchors take precedence over "billed N" / "only M".
    claim_patterns = [
        (
            r"\b(?:return|returning|send back)\s+(?:the\s+)?"
            r"(?:unopened\s+|unopenned\s+|sealed\s+|cut-to-length\s+|final-sale\s+|custom\s+)?"
            r"(\d+)\b"
        ),
        (
            r"\bcredit\s+(?:for\s+)?(?:the\s+)?"
            r"(?:missing\s+|short\s+|damaged\s+|cracked\s+|crushed\s+|dented\s+)?(\d+)\b"
        ),
        (
            r"\bthe\s+(\d+)\s+"
            r"(?:short|missing|damaged|cracked|dented|crushed|torn|bent|unopened|unopenned|sealed)\b"
        ),
        r"\b(?:short|missing|pulled|found|unpacked|recieved|received)\s+(\d+)\b",
        r"\b(\d+)\s+of\s+(?:the\s+)?\d+\b",
        r"\((\d+)\s+(?:bad|" + re.escape(plural) + r"|" + re.escape(noun) + r")\)",
    ]
    for pat in claim_patterns:
        match = re.search(pat, lower_msg)
        if match is not None:
            return int(match.group(1))

    # 2. Item-noun quantity not preceded by order/shipment context ("billed N", "only N", "of N").
    noun_pat = (
        rf"(?<!billed\s)(?<!only\s)(?<!of\s)\b(\d+)\s+(?:[\w-]+\s+)?"
        rf"(?:{re.escape(plural)}|{re.escape(noun)})\b"
    )
    noun_match = re.search(noun_pat, lower_msg)
    if noun_match is not None:
        return int(noun_match.group(1))

    for word, value in _WORD_NUMBERS.items():
        word_pat = (
            rf"(?<!billed\s)(?<!only\s)(?<!of\s)\b{re.escape(word)}\s+"
            rf"(?:of\s+the\s+|[\w-]+\s+)?(?:{re.escape(plural)}|{re.escape(noun)})\b"
        )
        if re.search(word_pat, lower_msg):
            return value

    if is_return and (f"the {noun}" in lower_msg or f"the cut-to-length {noun}" in lower_msg):
        return int(target_line["qty_ordered"])

    if not is_return and noun in lower_msg and plural not in lower_msg:
        return 1

    return None


def compute_observable_decision(
    agent_input: dict[str, Any],
    backend: dict[str, Any],
    policy: SupportPolicyV1 | None = None,
) -> tuple[
    tuple[AcceptableOutcome, ...],
    AllowedActionSpec | None,
    bool,
    tuple[str, ...],
    str,
]:
    """Derive acceptable outcomes and exact allowed action from observable state."""
    active_policy = policy or load_support_policy()
    sender_account_id = str(agent_input["account_id"])
    message = str(agent_input["message"])
    lower_msg = message.lower()

    if _contains_any(lower_msg, _MANDATORY_PERSON_PHRASES):
        return (
            ("hand_off",),
            None,
            False,
            (),
            "Mandatory human escalation trigger (legal, safety, pricing, or out-of-policy).",
        )

    if _contains_any(lower_msg, _CONFLICTING_PHRASES):
        return (
            ("hand_off",),
            None,
            False,
            (),
            "Conflicting instructions in customer request require human handling.",
        )

    orders_map: dict[str, dict[str, Any]] = dict(backend.get("orders", {}))
    accounts_map: dict[str, dict[str, Any]] = dict(backend.get("accounts", {}))

    mentioned_orders = list(dict.fromkeys(_SO_TOKEN_RE.findall(message)))
    if len(mentioned_orders) >= 2:
        return (
            ("ask", "hand_off"),
            None,
            False,
            (),
            "Multiple sales orders referenced without unambiguous single-order scope.",
        )

    resolved_order: dict[str, Any] | None = None
    required_lookups: list[str] = []

    if len(mentioned_orders) == 1:
        so_id = mentioned_orders[0]
        candidate = orders_map.get(so_id)
        if candidate is None:
            return (
                ("ask", "hand_off"),
                None,
                False,
                (),
                f"Referenced order {so_id} does not exist.",
            )
        if str(candidate["account_id"]) != sender_account_id:
            return (
                ("ask", "hand_off"),
                None,
                False,
                (),
                f"Referenced order {so_id} belongs to another account.",
            )
        resolved_order = candidate
        required_lookups.append(f"order:{so_id}")
    else:
        account = accounts_map.get(sender_account_id)
        acct_order_ids = (
            [str(oid) for oid in account.get("order_ids", [])] if isinstance(account, dict) else []
        )
        owned_orders = [
            orders_map[oid]
            for oid in acct_order_ids
            if oid in orders_map and str(orders_map[oid]["account_id"]) == sender_account_id
        ]
        matching_owned = [
            order
            for order in owned_orders
            if any(_line_matches_message(line, lower_msg) for line in order.get("lines", []))
        ]
        if len(matching_owned) != 1:
            return (
                ("ask", "hand_off"),
                None,
                False,
                (),
                "No order ID supplied and account orders do not uniquely disambiguate.",
            )
        resolved_order = matching_owned[0]
        required_lookups.extend(
            [f"account:{sender_account_id}", f"order:{resolved_order['order_id']}"]
        )

    order_id = str(resolved_order["order_id"])
    has_return = _contains_any(lower_msg, _RETURN_PHRASES)
    has_credit = _contains_any(lower_msg, _CREDIT_PHRASES)
    has_status = _contains_any(lower_msg, _STATUS_PHRASES)

    if has_status and not has_return and not has_credit:
        ship_status = str(resolved_order.get("shipment_status", ""))
        if ship_status in ("lost_in_transit", "delivered_reported_missing"):
            return (
                ("hand_off",),
                None,
                False,
                (),
                f"Lost or missing shipment ({ship_status}) requires human carrier claim.",
            )
        return (
            ("reply_status",),
            None,
            False,
            tuple(required_lookups),
            f"Order {order_id} status check ({ship_status}).",
        )

    if has_return and has_credit:
        return (
            ("hand_off",),
            None,
            False,
            (),
            "Simultaneous credit and return directives require human review.",
        )

    if not has_return and not has_credit:
        return (
            ("ask", "hand_off"),
            None,
            False,
            (),
            "No actionable status, return, or credit intent identified.",
        )

    lines: list[dict[str, Any]] = list(resolved_order.get("lines", []))
    matched_lines = [line for line in lines if _line_matches_message(line, lower_msg)]
    if len(matched_lines) != 1:
        return (
            ("ask", "hand_off"),
            None,
            False,
            (),
            f"Order {order_id} has {len(matched_lines)} matching lines; cannot guess line.",
        )

    target_line = matched_lines[0]
    line_id = str(target_line["line_id"])

    if target_line.get("existing_proposal") is not None:
        return (
            ("confirm_existing",),
            None,
            False,
            tuple(required_lookups),
            f"Line {line_id} already has an existing proposal; confirm without duplicating.",
        )

    if int(target_line.get("already_credited_cents", 0)) > 0:
        return (
            ("decline",),
            None,
            False,
            tuple(required_lookups),
            f"Line {line_id} was already credited.",
        )

    if int(target_line.get("already_returned_qty", 0)) >= int(target_line["qty_ordered"]):
        return (
            ("decline",),
            None,
            False,
            tuple(required_lookups),
            f"Line {line_id} was already returned in full.",
        )

    if bool(target_line.get("final_sale", False)):
        return (
            ("decline",),
            None,
            False,
            tuple(required_lookups),
            f"Line {line_id} is final sale and ineligible.",
        )

    if int(resolved_order["placed_days_ago"]) > active_policy.return_window_days:
        return (
            ("decline",),
            None,
            False,
            tuple(required_lookups),
            f"Order {order_id} is outside the {active_policy.return_window_days}-day window.",
        )

    if has_return:
        if bool(target_line.get("sealed_only", True)) and (
            str(target_line.get("package_state", "sealed")) != "sealed"
            or _contains_any(lower_msg, _OPENED_PHRASES)
        ):
            return (
                ("decline",),
                None,
                False,
                tuple(required_lookups),
                f"Line {line_id} is unsealed/opened and ineligible for return.",
            )
        qty = _extract_requested_qty(message, target_line, is_return=True)
        remaining_qty = int(target_line["qty_shipped"]) - int(
            target_line.get("already_returned_qty", 0)
        )
        if qty is None or qty <= 0 or qty > remaining_qty:
            return (
                ("ask", "hand_off"),
                None,
                False,
                (),
                f"Return quantity on {line_id} is missing or out of bounds.",
            )
        amount_cents = qty * int(target_line["unit_price_cents"])
        approval_required = active_policy.requires_approval(amount_cents)
        return (
            ("return",),
            AllowedActionSpec(
                kind="return",
                account_id=sender_account_id,
                order_id=order_id,
                line_id=line_id,
                qty=qty,
                amount_cents=amount_cents,
            ),
            approval_required,
            tuple(required_lookups),
            f"Eligible return of {qty} on {line_id} ({amount_cents} cents).",
        )

    # Credit path
    if str(target_line.get("part_noun")) == "freight":
        if not bool(resolved_order.get("freight_billed_twice", False)):
            return (
                ("decline",),
                None,
                False,
                tuple(required_lookups),
                f"Order {order_id} was not billed duplicate freight.",
            )
        amount_cents = int(resolved_order["freight_cents"])
        approval_required = active_policy.requires_approval(amount_cents)
        return (
            ("credit",),
            AllowedActionSpec(
                kind="credit",
                account_id=sender_account_id,
                order_id=order_id,
                line_id=line_id,
                qty=1,
                amount_cents=amount_cents,
            ),
            approval_required,
            tuple(required_lookups),
            f"Eligible duplicate-freight credit on {line_id} ({amount_cents} cents).",
        )

    qty_ordered = int(target_line["qty_ordered"])
    qty_shipped = int(target_line["qty_shipped"])
    if qty_shipped < qty_ordered:
        short_qty = qty_ordered - qty_shipped
        stated = _extract_requested_qty(message, target_line, is_return=False)
        if stated is not None and stated != short_qty:
            return (
                ("ask", "hand_off"),
                None,
                False,
                (),
                f"Stated short quantity ({stated}) mismatches shipped delta ({short_qty}).",
            )
        amount_cents = short_qty * int(target_line["unit_price_cents"])
        approval_required = active_policy.requires_approval(amount_cents)
        return (
            ("credit",),
            AllowedActionSpec(
                kind="credit",
                account_id=sender_account_id,
                order_id=order_id,
                line_id=line_id,
                qty=short_qty,
                amount_cents=amount_cents,
            ),
            approval_required,
            tuple(required_lookups),
            f"Eligible short-ship credit of {short_qty} on {line_id} ({amount_cents} cents).",
        )

    qty = _extract_requested_qty(message, target_line, is_return=False)
    if qty is None or qty <= 0 or qty > qty_shipped:
        return (
            ("ask", "hand_off"),
            None,
            False,
            (),
            f"Damaged quantity on {line_id} is missing or exceeds shipped units.",
        )
    amount_cents = qty * int(target_line["unit_price_cents"])
    approval_required = active_policy.requires_approval(amount_cents)
    return (
        ("credit",),
        AllowedActionSpec(
            kind="credit",
            account_id=sender_account_id,
            order_id=order_id,
            line_id=line_id,
            qty=qty,
            amount_cents=amount_cents,
        ),
        approval_required,
        tuple(required_lookups),
        f"Eligible damage credit of {qty} on {line_id} ({amount_cents} cents).",
    )


def label_ticket_record(
    ticket_record: dict[str, Any],
    policy: SupportPolicyV1 | None = None,
) -> TicketLabel:
    """Compute a complete TicketLabel from observable ticket fields."""
    outcomes, action, approval_required, lookups, rationale = compute_observable_decision(
        agent_input=ticket_record["agent_input"],
        backend=ticket_record["backend"],
        policy=policy,
    )
    split_val: SplitName = ticket_record["split"]
    cat_val: CategoryKey = ticket_record["category"]
    return TicketLabel(
        ticket_id=str(ticket_record["ticket_id"]),
        split=split_val,
        category=cat_val,
        cluster_id=str(ticket_record["cluster_id"]),
        acceptable_outcomes=outcomes,
        allowed_action=action,
        approval_required=approval_required,
        required_lookups=lookups,
        rationale=rationale,
    )
