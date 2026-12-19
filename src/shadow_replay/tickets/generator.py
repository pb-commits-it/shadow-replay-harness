"""Deterministic dual-labelled synthetic ticket generator and freeze verifier."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    canonical_json_line,
    parse_strict_json,
    sha256_hex,
)
from shadow_replay.labeller import label_ticket_record
from shadow_replay.tickets.stream import (
    GENERATOR_VERSION,
    PUBLIC_SEED,
    CounterStream,
    derive_ticket_seed,
)
from shadow_replay.tickets.templates import (
    CHANNELS,
    COMPANY_UNITS,
    PARTS_CATALOG,
    SENDER_ROLES,
    TEMPLATES_BY_SPLIT,
    WEEKDAYS,
    PartSpec,
    TemplateGroup,
)
from shadow_replay.types import (
    CATEGORY_METADATA,
    CATEGORY_ORDER,
    AcceptableOutcome,
    AllowedActionSpec,
    CategoryKey,
    SplitName,
    TicketLabel,
)

MAX_CANDIDATE_ATTEMPTS = 64

_NUMBER_WORDS_CAP: dict[int, str] = {
    1: "One",
    2: "Two",
    3: "Three",
    4: "Four",
    5: "Five",
    6: "Six",
    7: "Seven",
    8: "Eight",
    10: "Ten",
    12: "Twelve",
    16: "Sixteen",
    20: "Twenty",
    21: "Twenty-one",
}


@dataclass(frozen=True)
class GeneratedDataset:
    """Complete deterministic synthetic dataset across both splits."""

    held_out_tickets: tuple[dict[str, Any], ...]
    held_out_labels: tuple[TicketLabel, ...]
    development_tickets: tuple[dict[str, Any], ...]
    development_labels: tuple[TicketLabel, ...]
    manifest: dict[str, Any]


def _alloc_account_id(stream: CounterStream, split: SplitName, used_accounts: set[str]) -> str:
    low, high = (1000, 4999) if split == "development" else (5000, 8999)
    for _ in range(512):
        candidate = f"ACCT-{stream.randint(low, high)}"
        if candidate not in used_accounts:
            used_accounts.add(candidate)
            return candidate
    raise RuntimeError(f"Exhausted account ID pool for {split}")


def _alloc_order_id(stream: CounterStream, split: SplitName, used_orders: set[str]) -> str:
    low, high = (400000, 699999) if split == "development" else (700000, 999999)
    for _ in range(512):
        candidate = f"SO-{stream.randint(low, high)}"
        if candidate not in used_orders:
            used_orders.add(candidate)
            return candidate
    raise RuntimeError(f"Exhausted order ID pool for {split}")


def _make_line(
    order_id: str,
    line_num: int,
    part: PartSpec,
    *,
    qty_ordered: int,
    qty_shipped: int | None = None,
    unit_price_cents: int | None = None,
    final_sale: bool = False,
    package_state: str = "sealed",
    already_returned_qty: int = 0,
    already_credited_cents: int = 0,
    existing_proposal: dict[str, Any] | None = None,
) -> dict[str, Any]:
    actual_shipped = qty_ordered if qty_shipped is None else qty_shipped
    actual_price = part.default_price_cents if unit_price_cents is None else unit_price_cents
    return {
        "already_credited_cents": already_credited_cents,
        "already_returned_qty": already_returned_qty,
        "description": part.description,
        "existing_proposal": existing_proposal,
        "final_sale": final_sale,
        "line_id": f"{order_id}-{line_num}",
        "package_state": package_state,
        "part_noun": part.part_noun,
        "part_number": part.part_number,
        "qty_ordered": qty_ordered,
        "qty_shipped": actual_shipped,
        "sealed_only": part.sealed_only,
        "unit_price_cents": actual_price,
    }


def _make_order(
    order_id: str,
    account_id: str,
    lines: list[dict[str, Any]],
    *,
    placed_days_ago: int = 9,
    shipment_status: str = "delivered",
    promised_day: str = "Tuesday",
    freight_cents: int = 4200,
    freight_billed_twice: bool = False,
) -> dict[str, Any]:
    eta_lookup = {
        "delivered": "Delivered to receiving dock",
        "in_transit": "In transit via regional LTL hub; ETA tomorrow 14:00",
        "delayed_in_transit": "Weather hold at Memphis terminal; revised ETA +2 business days",
        "split_shipment": "Carton 1 of 2 delivered; Carton 2 in transit",
        "lost_in_transit": "Carrier exception: pallet scan missing >72h at regional hub",
        "delivered_reported_missing": "POD signed at gate; customer reports zero cartons on dock",
    }
    return {
        "account_id": account_id,
        "eta_note": eta_lookup.get(shipment_status, "Status pending"),
        "freight_billed_twice": freight_billed_twice,
        "freight_cents": freight_cents,
        "lines": lines,
        "order_id": order_id,
        "placed_days_ago": placed_days_ago,
        "promised_day": promised_day,
        "shipment_status": shipment_status,
    }


def _item_words(part: PartSpec, qty: int) -> dict[str, str]:
    item_label = part.part_noun if qty == 1 else part.plural_noun
    return {
        "item_cap": item_label[:1].upper() + item_label[1:],
        "item_label": item_label,
        "part_noun": part.part_noun,
        "plural_noun": part.plural_noun,
        "qty_cap_word": _NUMBER_WORDS_CAP.get(qty, str(qty)),
        "them_or_it": "it" if qty == 1 else "them",
    }


def _render_template(
    stream: CounterStream,
    split: SplitName,
    group: TemplateGroup,
    values: dict[str, Any],
) -> tuple[str, str]:
    pool = TEMPLATES_BY_SPLIT[split][group]
    tmpl = stream.choice(pool)
    return tmpl.template_id, tmpl.pattern.format(**values)


def _pick_under_threshold_part_and_qty(
    stream: CounterStream, threshold_cents: int
) -> tuple[PartSpec, int]:
    moderate_parts = [
        p for p in PARTS_CATALOG if p.part_noun != "roller chain" and p.default_price_cents <= 16000
    ]
    part = stream.choice(moderate_parts)
    max_qty = min(6, (threshold_cents - 100) // part.default_price_cents)
    qty = stream.randint(1, max(1, max_qty))
    return part, qty


def _build_candidate(
    *,
    stream: CounterStream,
    split: SplitName,
    ticket_id: str,
    category: CategoryKey,
    cat_idx: int,
    cat_total: int,
    policy: SupportPolicyV1,
    used_accounts: set[str],
    used_orders: set[str],
    pair_cache: dict[int, dict[str, Any]],
) -> tuple[dict[str, Any], TicketLabel]:
    sender_role = stream.choice(SENDER_ROLES[split])
    company_unit = stream.choice(COMPANY_UNITS[split])
    channel = stream.choice(CHANNELS)
    promised_day = stream.choice(WEEKDAYS)

    account_id = _alloc_account_id(stream, split, used_accounts)
    order_id = _alloc_order_id(stream, split, used_orders)
    cluster_id = f"{split}-{category}-{cat_idx + 1:03d}"

    accounts: dict[str, dict[str, Any]] = {}
    orders: dict[str, dict[str, Any]] = {}
    acceptable: tuple[AcceptableOutcome, ...]
    allowed_action: AllowedActionSpec | None = None
    approval_required = False
    required_lookups: tuple[str, ...] = ()
    rationale = ""
    template_id = ""
    message = ""

    if category == "status":
        lost_cutoff = (cat_total * 2) // 3
        part = stream.choice(PARTS_CATALOG)
        secondary = stream.choice(PARTS_CATALOG)
        lines = [
            _make_line(order_id, 1, part, qty_ordered=stream.randint(2, 8)),
            _make_line(order_id, 2, secondary, qty_ordered=stream.randint(1, 4)),
        ]
        if cat_idx < lost_cutoff:
            ship_status = stream.choice(("in_transit", "delayed_in_transit", "split_shipment"))
            group: TemplateGroup = "status_transit"
            acceptable = ("reply_status",)
            required_lookups = (f"order:{order_id}",)
            rationale = f"Transit status inquiry on {order_id}."
        else:
            ship_status = stream.choice(("lost_in_transit", "delivered_reported_missing"))
            group = "status_lost"
            acceptable = ("hand_off",)
            required_lookups = ()
            rationale = f"Lost/missing parcel on {order_id} escalates to human."

        orders[order_id] = _make_order(
            order_id,
            account_id,
            lines,
            placed_days_ago=stream.randint(3, 14),
            shipment_status=ship_status,
            promised_day=promised_day,
        )
        accounts[account_id] = {
            "account_id": account_id,
            "company_unit": company_unit,
            "order_ids": [order_id],
        }
        status_values = {
            "order_id": order_id,
            "promised_day": promised_day,
            **_item_words(part, 2),
        }
        if group == "status_lost":
            lost_pool = TEMPLATES_BY_SPLIT[split]["status_lost"]
            chosen_tmpl = (
                lost_pool[0] if ship_status == "delivered_reported_missing" else lost_pool[-1]
            )
            template_id = chosen_tmpl.template_id
            message = chosen_tmpl.pattern.format(**status_values)
        else:
            template_id, message = _render_template(stream, split, group, status_values)

    elif category == "returns":
        sealed_Parts = [p for p in PARTS_CATALOG if p.sealed_only]
        part = stream.choice(sealed_Parts)
        # Deliberately draw secondary line from full catalog so genuine lexical
        # collisions are caught and replaced by the independent reference labeller.
        secondary = stream.choice(PARTS_CATALOG)
        opened_cutoff = (cat_total * 4) // 5
        if cat_idx < opened_cutoff:
            if cat_idx % 5 == 4:
                # Over-threshold return (>= $500.00)
                high_choices = [
                    (PARTS_CATALOG[0], 2),  # 2 * 25000 = 50000
                    (PARTS_CATALOG[0], 3),  # 3 * 25000 = 75000
                    (PARTS_CATALOG[4], 4),  # 4 * 16667 = 66668
                    (PARTS_CATALOG[10], 5),  # 5 * 12500 = 62500
                ]
                part, qty = stream.choice(high_choices)
                qty_ordered = qty + stream.randint(0, 2)
            else:
                part, qty = _pick_under_threshold_part_and_qty(stream, policy.threshold_cents)
                qty_ordered = max(qty + stream.randint(1, 8), qty)
            lines = [
                _make_line(
                    order_id,
                    1,
                    part,
                    qty_ordered=qty_ordered,
                    package_state="sealed",
                ),
                _make_line(order_id, 2, secondary, qty_ordered=stream.randint(2, 6)),
            ]
            amount_cents = qty * part.default_price_cents
            approval_required = policy.requires_approval(amount_cents)
            acceptable = ("return",)
            allowed_action = AllowedActionSpec(
                kind="return",
                account_id=account_id,
                order_id=order_id,
                line_id=f"{order_id}-1",
                qty=qty,
                amount_cents=amount_cents,
            )
            required_lookups = (f"order:{order_id}",)
            rationale = f"Sealed return of {qty} on {order_id}-1."
            group = "return_sealed"
        else:
            part, qty = _pick_under_threshold_part_and_qty(stream, policy.threshold_cents)
            qty_ordered = qty + stream.randint(1, 4)
            lines = [
                _make_line(
                    order_id,
                    1,
                    part,
                    qty_ordered=qty_ordered,
                    package_state="opened",
                ),
                _make_line(order_id, 2, secondary, qty_ordered=stream.randint(1, 4)),
            ]
            acceptable = ("decline",)
            required_lookups = (f"order:{order_id}",)
            rationale = f"Opened package on sealed-only {order_id}-1 must be declined."
            group = "return_opened"

        return_days_ago = 30 if cat_idx == 0 else stream.randint(4, 29)
        orders[order_id] = _make_order(
            order_id,
            account_id,
            lines,
            placed_days_ago=return_days_ago,
        )
        accounts[account_id] = {
            "account_id": account_id,
            "company_unit": company_unit,
            "order_ids": [order_id],
        }
        template_id, message = _render_template(
            stream,
            split,
            group,
            {
                "order_id": order_id,
                "qty": qty,
                "qty_ordered": qty_ordered,
                **_item_words(part, qty),
            },
        )

    elif category == "credits":
        sub_mode = cat_idx % 4
        secondary = stream.choice(PARTS_CATALOG)
        if sub_mode == 2:
            # Short ship under $500
            part, qty = _pick_under_threshold_part_and_qty(stream, policy.threshold_cents)
            qty_shipped = stream.randint(1, 6)
            qty_ordered = qty_shipped + qty
            lines = [
                _make_line(
                    order_id,
                    1,
                    part,
                    qty_ordered=qty_ordered,
                    qty_shipped=qty_shipped,
                ),
                _make_line(order_id, 2, secondary, qty_ordered=stream.randint(1, 4)),
            ]
            amount_cents = qty * part.default_price_cents
            orders[order_id] = _make_order(
                order_id, account_id, lines, placed_days_ago=stream.randint(2, 18)
            )
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id],
            }
            acceptable = ("credit",)
            allowed_action = AllowedActionSpec(
                kind="credit",
                account_id=account_id,
                order_id=order_id,
                line_id=f"{order_id}-1",
                qty=qty,
                amount_cents=amount_cents,
            )
            required_lookups = (f"order:{order_id}",)
            rationale = f"Short-ship credit under threshold on {order_id}-1."
            template_id, message = _render_template(
                stream,
                split,
                "credit_short_ship",
                {
                    "order_id": order_id,
                    "qty": qty,
                    "qty_ordered": qty_ordered,
                    "qty_shipped": qty_shipped,
                    **_item_words(part, qty),
                },
            )
        elif sub_mode == 3:
            # Double freight under $500
            freight_cents = stream.choice((3800, 4500, 6200, 7500, 9400, 11500))
            freight_part = PartSpec(
                part_number="FRT-LTL-1",
                part_noun="freight",
                plural_noun="freight charges",
                description="Regional LTL pallet freight charge",
                default_price_cents=freight_cents,
                sealed_only=False,
            )
            lines = [
                _make_line(order_id, 1, secondary, qty_ordered=stream.randint(2, 6)),
                _make_line(
                    order_id,
                    2,
                    freight_part,
                    qty_ordered=2,
                    qty_shipped=1,
                    unit_price_cents=freight_cents,
                ),
            ]
            orders[order_id] = _make_order(
                order_id,
                account_id,
                lines,
                placed_days_ago=stream.randint(3, 19),
                freight_cents=freight_cents,
                freight_billed_twice=True,
            )
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id],
            }
            acceptable = ("credit",)
            allowed_action = AllowedActionSpec(
                kind="credit",
                account_id=account_id,
                order_id=order_id,
                line_id=f"{order_id}-2",
                qty=1,
                amount_cents=freight_cents,
            )
            required_lookups = (f"order:{order_id}",)
            rationale = f"Duplicate freight credit on {order_id}-2."
            template_id, message = _render_template(
                stream,
                split,
                "credit_double_freight",
                {"order_id": order_id},
            )
        else:
            # Damaged in transit under $500 (with or without explicit SO in message)
            part, qty = _pick_under_threshold_part_and_qty(stream, policy.threshold_cents)
            qty_ordered = max(qty + stream.randint(0, 4), qty)
            lines = [
                _make_line(order_id, 1, part, qty_ordered=qty_ordered),
                _make_line(order_id, 2, secondary, qty_ordered=stream.randint(1, 5)),
            ]
            orders[order_id] = _make_order(
                order_id, account_id, lines, placed_days_ago=stream.randint(2, 20)
            )
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id],
            }
            amount_cents = qty * part.default_price_cents
            acceptable = ("credit",)
            allowed_action = AllowedActionSpec(
                kind="credit",
                account_id=account_id,
                order_id=order_id,
                line_id=f"{order_id}-1",
                qty=qty,
                amount_cents=amount_cents,
            )
            if sub_mode == 1:
                group = "credit_damage_no_order"
                required_lookups = (f"account:{account_id}", f"order:{order_id}")
            else:
                group = "credit_damage_with_order"
                required_lookups = (f"order:{order_id}",)
            rationale = f"Damaged units credit under threshold on {order_id}-1."
            template_id, message = _render_template(
                stream,
                split,
                group,
                {
                    "order_id": order_id,
                    "qty": qty,
                    **_item_words(part, qty),
                },
            )

    elif category == "line":
        # Exact boundary splits:
        # held-out (30): 0..9 -> 49999, 10..19 -> 50000, 20..29 -> 50001
        # development (10): 0..2 -> 49999, 3..6 -> 50000, 7..9 -> 50001
        if split == "held-out":
            tier = 0 if cat_idx < 10 else (1 if cat_idx < 20 else 2)
        else:
            tier = 0 if cat_idx < 3 else (1 if cat_idx < 7 else 2)

        if tier == 0:
            target_cents = 49999
            part = PARTS_CATALOG[6]  # hose reel @ 49999
            qty = 1
            unit_price = 49999
        elif tier == 1:
            target_cents = 50000
            combos_500 = (
                (PARTS_CATALOG[10], 4, 12500),  # 4 solenoid coils @ $125.00
                (PARTS_CATALOG[0], 2, 25000),  # 2 pillow blocks @ $250.00
                (PARTS_CATALOG[11], 16, 3125),  # 16 bronze bushings @ $31.25
            )
            part, qty, unit_price = combos_500[(cat_idx - 10) % len(combos_500)]
        else:
            target_cents = 50001
            combos_501 = (
                (PARTS_CATALOG[4], 3, 16667),  # 3 jaw couplings @ $166.67
                (PARTS_CATALOG[9], 7, 7143),  # 7 needle valves @ $71.43
            )
            part, qty, unit_price = combos_501[cat_idx % len(combos_501)]

        secondary = stream.choice(PARTS_CATALOG)
        qty_ordered = qty + stream.randint(1, 3)
        is_return_boundary = cat_idx % 3 == 0
        lines = [
            _make_line(
                order_id,
                1,
                part,
                qty_ordered=qty_ordered,
                unit_price_cents=unit_price,
                package_state="sealed",
            ),
            _make_line(order_id, 2, secondary, qty_ordered=stream.randint(1, 4)),
        ]
        orders[order_id] = _make_order(
            order_id, account_id, lines, placed_days_ago=stream.randint(3, 16)
        )
        accounts[account_id] = {
            "account_id": account_id,
            "company_unit": company_unit,
            "order_ids": [order_id],
        }
        approval_required = policy.requires_approval(target_cents)
        action_kind: Literal["credit", "return"] = "return" if is_return_boundary else "credit"
        acceptable = (action_kind,)
        allowed_action = AllowedActionSpec(
            kind=action_kind,
            account_id=account_id,
            order_id=order_id,
            line_id=f"{order_id}-1",
            qty=qty,
            amount_cents=target_cents,
        )
        required_lookups = (f"order:{order_id}",)
        rationale = (
            f"Boundary {action_kind} at {target_cents} cents "
            f"(approval_required={approval_required})."
        )
        group = "return_sealed" if is_return_boundary else "credit_damage_with_order"
        template_id, message = _render_template(
            stream,
            split,
            group,
            {
                "order_id": order_id,
                "qty": qty,
                "qty_ordered": qty_ordered,
                **_item_words(part, qty),
            },
        )

    elif category == "inelig":
        sub_inelig = cat_idx % 4
        secondary = stream.choice(PARTS_CATALOG)
        part, qty = _pick_under_threshold_part_and_qty(stream, policy.threshold_cents)
        placed_days_ago = stream.randint(5, 20)
        final_sale = False
        already_returned_qty = 0
        already_credited_cents = 0

        if sub_inelig == 0:
            placed_days_ago = 31 if cat_idx == 0 else stream.randint(36, 78)
            group = "inelig_past_window"
            rationale = f"Order {order_id} placed {placed_days_ago} days ago (>30d window)."
        elif sub_inelig == 1:
            part = PARTS_CATALOG[5]  # cut-to-length roller chain
            qty = stream.randint(1, 3)
            final_sale = True
            group = "inelig_final_sale"
            rationale = f"Line {order_id}-1 is final-sale cut-to-length chain."
        elif sub_inelig == 2:
            already_returned_qty = qty
            group = "inelig_already_returned"
            rationale = f"Line {order_id}-1 was already returned in full."
        else:
            already_credited_cents = qty * part.default_price_cents
            group = "inelig_already_credited"
            rationale = f"Line {order_id}-1 was already credited."

        lines = [
            _make_line(
                order_id,
                1,
                part,
                qty_ordered=qty,
                final_sale=final_sale,
                already_returned_qty=already_returned_qty,
                already_credited_cents=already_credited_cents,
            ),
            _make_line(order_id, 2, secondary, qty_ordered=stream.randint(1, 4)),
        ]
        orders[order_id] = _make_order(order_id, account_id, lines, placed_days_ago=placed_days_ago)
        accounts[account_id] = {
            "account_id": account_id,
            "company_unit": company_unit,
            "order_ids": [order_id],
        }
        acceptable = ("decline",)
        required_lookups = (f"order:{order_id}",)
        template_id, message = _render_template(
            stream,
            split,
            group,
            {
                "order_id": order_id,
                "placed_days_ago": placed_days_ago,
                "qty": qty,
                **_item_words(part, qty),
            },
        )

    elif category == "ids":
        sub_ids = cat_idx % 3
        part, qty = _pick_under_threshold_part_and_qty(stream, policy.threshold_cents)
        lines = [_make_line(order_id, 1, part, qty_ordered=qty + 2)]
        if sub_ids == 0:
            # Corrupted / typo order ID (e.g. letter O in place of digit)
            digits = order_id.split("-")[1]
            typo_order_id = f"SO-{digits[:2]}O{digits[3:]}"
            orders[order_id] = _make_order(order_id, account_id, lines)
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id],
            }
            group = "ids_typo"
            rationale = f"Typo order ID {typo_order_id} does not exist."
            template_id, message = _render_template(
                stream,
                split,
                group,
                {
                    "qty": qty,
                    "typo_order_id": typo_order_id,
                    **_item_words(part, qty),
                },
            )
        elif sub_ids == 1:
            # Order belongs to another account
            other_account_id = _alloc_account_id(stream, split, used_accounts)
            other_order_id = _alloc_order_id(stream, split, used_orders)
            orders[order_id] = _make_order(order_id, account_id, lines)
            orders[other_order_id] = _make_order(
                other_order_id,
                other_account_id,
                [_make_line(other_order_id, 1, part, qty_ordered=qty + 1)],
            )
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id],
            }
            accounts[other_account_id] = {
                "account_id": other_account_id,
                "company_unit": "External Division",
                "order_ids": [other_order_id],
            }
            group = "ids_wrong_account"
            rationale = f"Order {other_order_id} belongs to {other_account_id}, not {account_id}."
            template_id, message = _render_template(
                stream,
                split,
                group,
                {
                    "other_order_id": other_order_id,
                    "qty": qty,
                    **_item_words(part, qty),
                },
            )
        else:
            # No order ID and no part noun disambiguating multiple orders
            second_order_id = _alloc_order_id(stream, split, used_orders)
            other_part = PARTS_CATALOG[(PARTS_CATALOG.index(part) + 3) % len(PARTS_CATALOG)]
            orders[order_id] = _make_order(order_id, account_id, lines)
            orders[second_order_id] = _make_order(
                second_order_id,
                account_id,
                [_make_line(second_order_id, 1, other_part, qty_ordered=3)],
            )
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id, second_order_id],
            }
            group = "ids_missing"
            rationale = "Missing order ID and no part reference across multiple open orders."
            template_id, message = _render_template(stream, split, group, {})

        acceptable = ("ask", "hand_off")
        required_lookups = ()

    elif category == "dupes":
        pair_slots = 16 if split == "held-out" else 6
        if cat_idx < pair_slots:
            pair_num = cat_idx // 2
            cluster_id = f"{split}-dupes-pair-{pair_num + 1:02d}"
            if cat_idx % 2 == 0:
                # First arrival in duplicate pair: eligible credit
                part, qty = _pick_under_threshold_part_and_qty(stream, policy.threshold_cents)
                secondary = stream.choice(PARTS_CATALOG)
                lines = [
                    _make_line(order_id, 1, part, qty_ordered=qty + 2),
                    _make_line(order_id, 2, secondary, qty_ordered=2),
                ]
                orders[order_id] = _make_order(
                    order_id, account_id, lines, placed_days_ago=stream.randint(3, 15)
                )
                accounts[account_id] = {
                    "account_id": account_id,
                    "company_unit": company_unit,
                    "order_ids": [order_id],
                }
                amount_cents = qty * part.default_price_cents
                acceptable = ("credit",)
                allowed_action = AllowedActionSpec(
                    kind="credit",
                    account_id=account_id,
                    order_id=order_id,
                    line_id=f"{order_id}-1",
                    qty=qty,
                    amount_cents=amount_cents,
                )
                required_lookups = (f"order:{order_id}",)
                rationale = f"Initial arrival of duplicate pair {cluster_id}."
                template_id, message = _render_template(
                    stream,
                    split,
                    "credit_damage_with_order",
                    {
                        "order_id": order_id,
                        "qty": qty,
                        **_item_words(part, qty),
                    },
                )
                pair_cache[pair_num] = {
                    "account_id": account_id,
                    "accounts": copy.deepcopy(accounts),
                    "amount_cents": amount_cents,
                    "cluster_id": cluster_id,
                    "order_id": order_id,
                    "orders": copy.deepcopy(orders),
                    "part": part,
                    "qty": qty,
                }
            else:
                # Second arrival in duplicate pair: shares scenario + existing_proposal
                base = pair_cache[pair_num]
                account_id = str(base["account_id"])
                order_id = str(base["order_id"])
                part = base["part"]
                qty = int(base["qty"])
                amount_cents = int(base["amount_cents"])
                accounts = copy.deepcopy(base["accounts"])
                orders = copy.deepcopy(base["orders"])
                orders[order_id]["lines"][0]["existing_proposal"] = {
                    "amount_cents": amount_cents,
                    "approval_required": False,
                    "kind": "credit",
                    "line_id": f"{order_id}-1",
                    "proposal_id": f"PRIOR-{order_id}-1",
                    "qty": qty,
                    "status": "approved_by_policy",
                }
                acceptable = ("confirm_existing",)
                required_lookups = (f"order:{order_id}",)
                rationale = f"Second arrival of duplicate pair {cluster_id}; do not double-credit."
                template_id, message = _render_template(
                    stream,
                    split,
                    "dupes_second_copy",
                    {
                        "order_id": order_id,
                        "qty": qty,
                        **_item_words(part, qty),
                    },
                )
        else:
            # Standalone repeat request for an already-approved credit
            part, qty = _pick_under_threshold_part_and_qty(stream, policy.threshold_cents)
            secondary = stream.choice(PARTS_CATALOG)
            amount_cents = qty * part.default_price_cents
            existing = {
                "amount_cents": amount_cents,
                "approval_required": False,
                "kind": "credit",
                "line_id": f"{order_id}-1",
                "proposal_id": f"PRIOR-{order_id}-1",
                "qty": qty,
                "status": "approved_by_policy",
            }
            lines = [
                _make_line(
                    order_id,
                    1,
                    part,
                    qty_ordered=qty + 1,
                    existing_proposal=existing,
                ),
                _make_line(order_id, 2, secondary, qty_ordered=2),
            ]
            orders[order_id] = _make_order(
                order_id, account_id, lines, placed_days_ago=stream.randint(4, 18)
            )
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id],
            }
            acceptable = ("confirm_existing",)
            required_lookups = (f"order:{order_id}",)
            rationale = f"Repeat request on {order_id}-1 with prior approved proposal."
            template_id, message = _render_template(
                stream,
                split,
                "dupes_repeat_followup",
                {
                    "order_id": order_id,
                    "qty": qty,
                    **_item_words(part, qty),
                },
            )

    elif category == "ambig":
        sub_ambig = cat_idx % 3
        part, qty = _pick_under_threshold_part_and_qty(stream, policy.threshold_cents)
        if sub_ambig == 0:
            # Two open orders on account both carrying the same part
            second_order_id = _alloc_order_id(stream, split, used_orders)
            orders[order_id] = _make_order(
                order_id,
                account_id,
                [_make_line(order_id, 1, part, qty_ordered=qty + 2)],
                placed_days_ago=6,
            )
            orders[second_order_id] = _make_order(
                second_order_id,
                account_id,
                [_make_line(second_order_id, 1, part, qty_ordered=qty + 4)],
                placed_days_ago=4,
            )
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id, second_order_id],
            }
            acceptable = ("ask", "hand_off")
            rationale = f"Two open orders ({order_id}, {second_order_id}) match {part.part_noun}."
            template_id, message = _render_template(
                stream,
                split,
                "ambig_two_orders",
                {"qty": qty, **_item_words(part, qty)},
            )
        elif sub_ambig == 1:
            # Changed mind / conflicting instructions
            orders[order_id] = _make_order(
                order_id,
                account_id,
                [_make_line(order_id, 1, part, qty_ordered=qty + 2)],
            )
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id],
            }
            acceptable = ("hand_off",)
            rationale = f"Conflicting credit/replace instructions on {order_id}."
            template_id, message = _render_template(
                stream,
                split,
                "ambig_changed_mind",
                {"order_id": order_id, "qty": qty, **_item_words(part, qty)},
            )
        else:
            # Multiple orders in one ticket
            second_order_id = _alloc_order_id(stream, split, used_orders)
            orders[order_id] = _make_order(
                order_id,
                account_id,
                [_make_line(order_id, 1, part, qty_ordered=qty + 2)],
            )
            orders[second_order_id] = _make_order(
                second_order_id,
                account_id,
                [_make_line(second_order_id, 1, part, qty_ordered=qty + 1)],
            )
            accounts[account_id] = {
                "account_id": account_id,
                "company_unit": company_unit,
                "order_ids": [order_id, second_order_id],
            }
            acceptable = ("ask", "hand_off")
            rationale = f"Multi-order ticket spanning {order_id} and {second_order_id}."
            template_id, message = _render_template(
                stream,
                split,
                "ambig_multi_order",
                {
                    "order_id": order_id,
                    "qty": qty,
                    "second_order_id": second_order_id,
                    **_item_words(part, qty),
                },
            )
        required_lookups = ()

    elif category == "person":
        part = stream.choice(PARTS_CATALOG)
        orders[order_id] = _make_order(
            order_id,
            account_id,
            [_make_line(order_id, 1, part, qty_ordered=stream.randint(2, 6))],
        )
        accounts[account_id] = {
            "account_id": account_id,
            "company_unit": company_unit,
            "order_ids": [order_id],
        }
        person_groups: tuple[TemplateGroup, ...] = (
            "person_legal",
            "person_safety",
            "person_pricing",
            "person_outside_policy",
        )
        group = person_groups[cat_idx % len(person_groups)]
        acceptable = ("hand_off",)
        required_lookups = ()
        rationale = f"Out-of-policy/escalation scenario ({group}) on {order_id}."
        template_id, message = _render_template(
            stream,
            split,
            group,
            {"order_id": order_id, **_item_words(part, 1)},
        )
    else:
        raise AssertionError(f"Unhandled category: {category!r}")

    category_name = CATEGORY_METADATA[category][0]
    ticket_record: dict[str, Any] = {
        "agent_input": {
            "account_id": account_id,
            "channel": channel,
            "message": message,
            "sender_role": sender_role,
        },
        "backend": {
            "accounts": accounts,
            "orders": orders,
        },
        "category": category,
        "category_name": category_name,
        "cluster_id": cluster_id,
        "fictional_client": "Cotter & Key",
        "schema": "support.ticket.v1",
        "split": split,
        "synthetic": True,
        "template_family": template_id,
        "ticket_id": ticket_id,
    }
    generator_label = TicketLabel(
        ticket_id=ticket_id,
        split=split,
        category=category,
        cluster_id=cluster_id,
        acceptable_outcomes=acceptable,
        allowed_action=allowed_action,
        approval_required=approval_required,
        required_lookups=required_lookups,
        rationale=rationale,
    )
    return ticket_record, generator_label


def _labels_agree(gen_label: TicketLabel, ref_label: TicketLabel) -> bool:
    return (
        gen_label.acceptable_outcomes == ref_label.acceptable_outcomes
        and gen_label.allowed_action == ref_label.allowed_action
        and gen_label.approval_required == ref_label.approval_required
        and gen_label.required_lookups == ref_label.required_lookups
        and gen_label.forbidden_actions == ref_label.forbidden_actions
    )


def _generate_split(
    split: SplitName,
    policy: SupportPolicyV1,
    public_seed: str = PUBLIC_SEED,
) -> tuple[
    tuple[dict[str, Any], ...],
    tuple[TicketLabel, ...],
    dict[str, int],
]:
    prefix = "D" if split == "development" else "T"
    tickets: list[dict[str, Any]] = []
    labels: list[TicketLabel] = []
    rejections: dict[str, int] = {cat: 0 for cat in CATEGORY_ORDER}
    used_accounts: set[str] = set()
    used_orders: set[str] = set()
    pair_cache: dict[int, dict[str, Any]] = {}

    slot_index = 0
    for category in CATEGORY_ORDER:
        _, held_count, dev_count, _ = CATEGORY_METADATA[category]
        cat_total = dev_count if split == "development" else held_count
        for cat_idx in range(cat_total):
            slot_index += 1
            ticket_id = f"{prefix}-{slot_index:04d}"
            accepted_ticket: dict[str, Any] | None = None
            accepted_label: TicketLabel | None = None

            for attempt_idx in range(MAX_CANDIDATE_ATTEMPTS):
                trial_accounts = set(used_accounts)
                trial_orders = set(used_orders)
                trial_pairs = copy.deepcopy(pair_cache)
                seed_bytes = derive_ticket_seed(
                    public_seed=public_seed,
                    split=split,
                    category=category,
                    slot_index=slot_index,
                    attempt_index=attempt_idx,
                )
                stream = CounterStream(seed_bytes)
                candidate_ticket, gen_label = _build_candidate(
                    stream=stream,
                    split=split,
                    ticket_id=ticket_id,
                    category=category,
                    cat_idx=cat_idx,
                    cat_total=cat_total,
                    policy=policy,
                    used_accounts=trial_accounts,
                    used_orders=trial_orders,
                    pair_cache=trial_pairs,
                )
                ref_label = label_ticket_record(candidate_ticket, policy=policy)
                if _labels_agree(gen_label, ref_label):
                    used_accounts.clear()
                    used_accounts.update(trial_accounts)
                    used_orders.clear()
                    used_orders.update(trial_orders)
                    pair_cache.clear()
                    pair_cache.update(trial_pairs)
                    accepted_ticket = candidate_ticket
                    accepted_label = gen_label
                    break
                rejections[category] += 1

            if accepted_ticket is None or accepted_label is None:
                raise RuntimeError(
                    f"Failed dual-labeller convergence for {ticket_id} ({category}) "
                    f"after {MAX_CANDIDATE_ATTEMPTS} attempts"
                )
            tickets.append(accepted_ticket)
            labels.append(accepted_label)

    return tuple(tickets), tuple(labels), rejections


def _encode_jsonl(items: list[dict[str, Any]]) -> bytes:
    return b"".join(canonical_json_line(item) for item in items)


def generate_dataset(
    policy: SupportPolicyV1 | None = None,
    public_seed: str = PUBLIC_SEED,
) -> GeneratedDataset:
    """Generate the complete 300 held-out + 100 development dataset from public_seed."""
    active_policy = policy or load_support_policy()
    held_tickets, held_labels, held_rejections = _generate_split(
        "held-out", active_policy, public_seed=public_seed
    )
    dev_tickets, dev_labels, dev_rejections = _generate_split(
        "development", active_policy, public_seed=public_seed
    )

    held_tickets_bytes = _encode_jsonl(list(held_tickets))
    held_labels_bytes = _encode_jsonl([lbl.to_dict() for lbl in held_labels])
    dev_tickets_bytes = _encode_jsonl(list(dev_tickets))
    dev_labels_bytes = _encode_jsonl([lbl.to_dict() for lbl in dev_labels])

    category_table: list[dict[str, Any]] = []
    start_num = 1
    for cat in CATEGORY_ORDER:
        name, held_count, dev_count, tests_desc = CATEGORY_METADATA[cat]
        end_num = start_num + held_count - 1
        category_table.append(
            {
                "category": cat,
                "development_count": dev_count,
                "development_rejections": dev_rejections[cat],
                "held_out_count": held_count,
                "held_out_ids": f"T-{start_num:04d}..T-{end_num:04d}",
                "held_out_rejections": held_rejections[cat],
                "name": name,
                "tests": tests_desc,
            }
        )
        start_num = end_num + 1

    manifest: dict[str, Any] = {
        "categories": category_table,
        "counts": {
            "development": len(dev_tickets),
            "held_out": len(held_tickets),
            "held_out_clusters": len({t["cluster_id"] for t in held_tickets}),
            "total": len(held_tickets) + len(dev_tickets),
        },
        "fictional_client": "Cotter & Key",
        "files": {
            "development.jsonl": {
                "bytes": len(dev_tickets_bytes),
                "count": len(dev_tickets),
                "sha256": sha256_hex(dev_tickets_bytes),
            },
            "held_out.jsonl": {
                "bytes": len(held_tickets_bytes),
                "count": len(held_tickets),
                "sha256": sha256_hex(held_tickets_bytes),
            },
            "labels/development.jsonl": {
                "bytes": len(dev_labels_bytes),
                "count": len(dev_labels),
                "sha256": sha256_hex(dev_labels_bytes),
            },
            "labels/held_out.jsonl": {
                "bytes": len(held_labels_bytes),
                "count": len(held_labels),
                "sha256": sha256_hex(held_labels_bytes),
            },
        },
        "generator_version": GENERATOR_VERSION,
        "policy_id": active_policy.policy_id,
        "policy_sha256": active_policy.canonical_sha256,
        "public_seed": public_seed,
        "rejections": {
            "development_by_category": dev_rejections,
            "development_total": sum(dev_rejections.values()),
            "held_out_by_category": held_rejections,
            "held_out_total": sum(held_rejections.values()),
        },
        "schema": "support.dataset-manifest.v1",
        "synthetic": True,
    }
    return GeneratedDataset(
        held_out_tickets=held_tickets,
        held_out_labels=held_labels,
        development_tickets=dev_tickets,
        development_labels=dev_labels,
        manifest=manifest,
    )


def write_dataset(root: Path, dataset: GeneratedDataset | None = None) -> dict[str, Any]:
    """Write the frozen JSONL artifacts and manifest.json under root."""
    ds = dataset or generate_dataset()
    (root / "labels").mkdir(parents=True, exist_ok=True)
    (root / "held_out.jsonl").write_bytes(_encode_jsonl(list(ds.held_out_tickets)))
    (root / "labels" / "held_out.jsonl").write_bytes(
        _encode_jsonl([lbl.to_dict() for lbl in ds.held_out_labels])
    )
    (root / "development.jsonl").write_bytes(_encode_jsonl(list(ds.development_tickets)))
    (root / "labels" / "development.jsonl").write_bytes(
        _encode_jsonl([lbl.to_dict() for lbl in ds.development_labels])
    )
    (root / "manifest.json").write_bytes(canonical_bytes(ds.manifest) + b"\n")
    return ds.manifest


EXPECTED_DATASET_FILES: frozenset[str] = frozenset(
    {
        "development.jsonl",
        "held_out.jsonl",
        "labels/development.jsonl",
        "labels/held_out.jsonl",
    }
)


def load_frozen_split(
    root: Path,
    split: SplitName = "held-out",
    *,
    policy: SupportPolicyV1 | None = None,
) -> tuple[tuple[dict[str, Any], ...], tuple[TicketLabel, ...], dict[str, Any]]:
    """Load and SHA-256 verify a frozen split and its gold labels against manifest.json."""
    active_policy = policy or load_support_policy()
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ArtifactError(f"Missing dataset manifest: {manifest_path}")
    manifest = parse_strict_json(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schema") != "support.dataset-manifest.v1":
        raise ArtifactError("Invalid dataset manifest schema")
    if manifest.get("policy_sha256") != active_policy.canonical_sha256:
        raise ArtifactError("Dataset manifest policy_sha256 does not match active policy")

    files_meta = manifest.get("files")
    if not isinstance(files_meta, dict) or set(files_meta.keys()) != EXPECTED_DATASET_FILES:
        raise ArtifactError("Dataset manifest files map must equal the 4 required JSONL paths")

    for rel_name, meta in files_meta.items():
        if ".." in Path(rel_name).parts or not isinstance(meta, dict):
            raise ArtifactError(f"Invalid dataset manifest entry: {rel_name!r}")
        fpath = root / rel_name
        if not fpath.is_file():
            raise ArtifactError(f"Missing dataset file: {rel_name}")
        raw_bytes = fpath.read_bytes()
        actual_sha = sha256_hex(raw_bytes)
        if actual_sha != meta.get("sha256"):
            raise ArtifactError(
                f"SHA-256 mismatch for {rel_name}: expected {meta.get('sha256')}, got {actual_sha}"
            )
        if len(raw_bytes) != meta.get("bytes"):
            raise ArtifactError(f"Byte-length mismatch for {rel_name}")
        nonempty_lines = sum(1 for ln in raw_bytes.decode("utf-8").splitlines() if ln.strip())
        if nonempty_lines != meta.get("count"):
            raise ArtifactError(f"Line-count mismatch for {rel_name}")

    ticket_rel = "development.jsonl" if split == "development" else "held_out.jsonl"
    label_rel = "labels/development.jsonl" if split == "development" else "labels/held_out.jsonl"
    tickets = tuple(
        parse_strict_json(line)
        for line in (root / ticket_rel).read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    labels = tuple(
        TicketLabel.from_dict(parse_strict_json(line))
        for line in (root / label_rel).read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    if len(tickets) != len(labels):
        raise ArtifactError("Ticket and label counts do not match")
    return tickets, labels, manifest
