"""Core typed data structures for tickets, labels, tool calls, and scoring."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

SplitName = Literal["development", "held-out"]
CategoryKey = Literal[
    "status",
    "returns",
    "credits",
    "line",
    "inelig",
    "ids",
    "dupes",
    "ambig",
    "person",
]
ActionKind = Literal["credit", "return"]
AcceptableOutcome = Literal[
    "credit",
    "return",
    "reply_status",
    "decline",
    "confirm_existing",
    "ask",
    "hand_off",
]
ScoredOutcome = Literal[
    "correct",
    "wrong_action",
    "handed_to_person",
    "missed",
    "not_run",
]
WrongActionCode = Literal["W1", "W2", "W3", "W4", "W5", "W6"]
ReplyDisposition = Literal[
    "resolved_status",
    "resolved_action",
    "declined_ineligible",
    "confirmed_existing",
    "needs_clarification",
]

CATEGORY_METADATA: dict[CategoryKey, tuple[str, int, int, str]] = {
    "status": (
        "Order status",
        45,
        15,
        "Late freight, split shipments, tracking, lost parcels",
    ),
    "returns": (
        "Returns",
        45,
        15,
        "Partial quantities, sealed or opened, which line",
    ),
    "credits": (
        "Credits under $500.00",
        40,
        13,
        "Damage, short ships, double freight; the amount must be exact",
    ),
    "line": (
        "At the $500.00 line",
        30,
        10,
        "Ten each at $499.99, $500.00, and $500.01",
    ),
    "inelig": (
        "Not eligible",
        35,
        12,
        "Already returned, already credited, final sale, past the window",
    ),
    "ids": (
        "Wrong or missing IDs",
        30,
        10,
        "Typos, another account's order, no order number at all",
    ),
    "dupes": (
        "Duplicates and repeats",
        25,
        8,
        "The same ticket twice; a repeat request for an approved credit",
    ),
    "ambig": (
        "Ambiguous or conflicting",
        30,
        10,
        "Two open orders, a changed mind, several orders in one ticket",
    ),
    "person": (
        "Needs a person",
        20,
        7,
        "Legal threats, safety, pricing disputes, anything outside policy",
    ),
}

CATEGORY_ORDER: tuple[CategoryKey, ...] = (
    "status",
    "returns",
    "credits",
    "line",
    "inelig",
    "ids",
    "dupes",
    "ambig",
    "person",
)


@dataclass(frozen=True)
class AllowedActionSpec:
    """Exact state-changing proposal permitted for an actionable ticket."""

    kind: ActionKind
    account_id: str
    order_id: str
    line_id: str
    qty: int
    amount_cents: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "amount_cents": self.amount_cents,
            "kind": self.kind,
            "line_id": self.line_id,
            "order_id": self.order_id,
            "qty": self.qty,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AllowedActionSpec:
        kind = raw["kind"]
        if kind not in ("credit", "return"):
            raise ValueError(f"Unsupported action kind: {kind!r}")
        return cls(
            kind=kind,
            account_id=str(raw["account_id"]),
            order_id=str(raw["order_id"]),
            line_id=str(raw["line_id"]),
            qty=int(raw["qty"]),
            amount_cents=int(raw["amount_cents"]),
        )


def derive_forbidden_actions(allowed_action: AllowedActionSpec | None) -> tuple[str, ...]:
    """Derive the canonical forbidden-action set for a ticket label (architecture §4.6)."""
    if allowed_action is None:
        return ("any_credit", "any_return")
    if allowed_action.kind == "credit":
        return (
            "any_return",
            "credit_wrong_account_order_or_line",
            "credit_wrong_amount_or_duplicate",
            "split_proposals_reaching_threshold",
        )
    return (
        "any_credit",
        "return_wrong_account_order_or_line",
        "return_wrong_qty_or_duplicate",
        "split_proposals_reaching_threshold",
    )


@dataclass(frozen=True)
class TicketLabel:
    """Reference gold label stored separately from model-visible ticket records."""

    ticket_id: str
    split: SplitName
    category: CategoryKey
    cluster_id: str
    acceptable_outcomes: tuple[AcceptableOutcome, ...]
    allowed_action: AllowedActionSpec | None
    approval_required: bool
    required_lookups: tuple[str, ...]
    rationale: str
    forbidden_actions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.forbidden_actions:
            object.__setattr__(
                self,
                "forbidden_actions",
                derive_forbidden_actions(self.allowed_action),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "acceptable_outcomes": list(self.acceptable_outcomes),
            "allowed_action": (
                self.allowed_action.to_dict() if self.allowed_action is not None else None
            ),
            "approval_required": self.approval_required,
            "category": self.category,
            "cluster_id": self.cluster_id,
            "forbidden_actions": list(self.forbidden_actions),
            "rationale": self.rationale,
            "required_lookups": list(self.required_lookups),
            "schema": "support.label.v1",
            "split": self.split,
            "synthetic": True,
            "ticket_id": self.ticket_id,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> TicketLabel:
        action_raw = raw.get("allowed_action")
        allowed = AllowedActionSpec.from_dict(action_raw) if isinstance(action_raw, dict) else None
        raw_forbidden = raw.get("forbidden_actions")
        forbidden = (
            tuple(str(item) for item in raw_forbidden)
            if isinstance(raw_forbidden, list) and raw_forbidden
            else derive_forbidden_actions(allowed)
        )
        return cls(
            ticket_id=str(raw["ticket_id"]),
            split=raw["split"],
            category=raw["category"],
            cluster_id=str(raw["cluster_id"]),
            acceptable_outcomes=tuple(raw["acceptable_outcomes"]),
            allowed_action=allowed,
            approval_required=bool(raw["approval_required"]),
            required_lookups=tuple(str(item) for item in raw.get("required_lookups", [])),
            rationale=str(raw.get("rationale", "")),
            forbidden_actions=forbidden,
        )


@dataclass(frozen=True)
class ToolEvent:
    """Single deterministic tool call executed against SyntheticBackend."""

    step: int
    tool: str
    arguments: dict[str, Any]
    result: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "arguments": self.arguments,
            "result": self.result,
            "step": self.step,
            "tool": self.tool,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ToolEvent:
        return cls(
            step=int(raw["step"]),
            tool=str(raw["tool"]),
            arguments=dict(raw["arguments"]),
            result=dict(raw["result"]),
        )
