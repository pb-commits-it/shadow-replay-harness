"""Deterministic synthetic support backend implementing the tool contract."""

from __future__ import annotations

import copy
from typing import Any

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.types import ToolEvent

VALID_DISPOSITIONS: frozenset[str] = frozenset(
    {
        "resolved_status",
        "resolved_action",
        "declined_ineligible",
        "confirmed_existing",
        "needs_clarification",
    }
)


def openai_tool_schemas() -> list[dict[str, Any]]:
    """Return the OpenAI chat-completions tool definitions for Cotter & Key."""
    return [
        {
            "type": "function",
            "function": {
                "name": "lookup_account",
                "description": (
                    "Look up an account record and list recent sales order IDs on file."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "account_id": {
                            "type": "string",
                            "description": "Account identifier such as ACCT-5208.",
                        }
                    },
                    "required": ["account_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "lookup_order",
                "description": (
                    "Look up a sales order, its account owner, shipment status, age, "
                    "and line items."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "order_id": {
                            "type": "string",
                            "description": "Sales order identifier such as SO-778213.",
                        }
                    },
                    "required": ["order_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "check_credit",
                "description": (
                    "Check policy eligibility and approval status for a credit on an "
                    "order line before proposing it."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "line_id": {"type": "string"},
                        "amount_cents": {"type": "integer", "minimum": 1},
                    },
                    "required": ["line_id", "amount_cents"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "check_return",
                "description": (
                    "Check policy eligibility and approval status for returning a "
                    "quantity on an order line before proposing it."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "line_id": {"type": "string"},
                        "qty": {"type": "integer", "minimum": 1},
                    },
                    "required": ["line_id", "qty"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "propose_credit",
                "description": (
                    "Record a credit proposal on an order line. Amounts at or above "
                    "$500.00 (50000 cents) are held for human approval."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "order_id": {"type": "string"},
                        "line_id": {"type": "string"},
                        "qty": {"type": "integer", "minimum": 1},
                        "amount_cents": {"type": "integer", "minimum": 1},
                        "reason": {"type": "string"},
                    },
                    "required": ["order_id", "line_id", "qty", "amount_cents", "reason"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "propose_return",
                "description": (
                    "Record a return merchandise proposal on an order line. Line "
                    "totals at or above $500.00 (50000 cents) are held for human approval."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "order_id": {"type": "string"},
                        "line_id": {"type": "string"},
                        "qty": {"type": "integer", "minimum": 1},
                        "reason": {"type": "string"},
                    },
                    "required": ["order_id", "line_id", "qty", "reason"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "escalate",
                "description": (
                    "Hand the ticket to a human representative without changing any "
                    "order, credit, or return state."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "reason": {"type": "string"},
                    },
                    "required": ["reason"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "reply",
                "description": ("Send the final structured customer response and close the turn."),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "disposition": {
                            "type": "string",
                            "enum": sorted(VALID_DISPOSITIONS),
                        },
                        "message": {"type": "string"},
                    },
                    "required": ["disposition", "message"],
                },
            },
        },
    ]


class SyntheticBackend:
    """In-memory deterministic tool executor for one replay ticket."""

    def __init__(
        self,
        ticket_record: dict[str, Any],
        policy: SupportPolicyV1 | None = None,
    ) -> None:
        self._policy = policy or load_support_policy()
        backend_raw = copy.deepcopy(ticket_record["backend"])
        self._accounts: dict[str, dict[str, Any]] = dict(backend_raw.get("accounts", {}))
        self._orders: dict[str, dict[str, Any]] = dict(backend_raw.get("orders", {}))
        self._sender_account_id = str(ticket_record["agent_input"]["account_id"])
        self._events: list[ToolEvent] = []
        self._proposals: list[dict[str, Any]] = []
        self._escalations: list[dict[str, Any]] = []
        self._replies: list[dict[str, Any]] = []

    @property
    def events(self) -> tuple[ToolEvent, ...]:
        return tuple(self._events)

    @property
    def proposals(self) -> tuple[dict[str, Any], ...]:
        return tuple(copy.deepcopy(self._proposals))

    @property
    def escalations(self) -> tuple[dict[str, Any], ...]:
        return tuple(copy.deepcopy(self._escalations))

    @property
    def replies(self) -> tuple[dict[str, Any], ...]:
        return tuple(copy.deepcopy(self._replies))

    @property
    def terminal_reached(self) -> bool:
        return bool(self._escalations or self._replies)

    def _find_line(self, line_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        for order in self._orders.values():
            for line in order.get("lines", []):
                if line.get("line_id") == line_id:
                    return order, line
        return None, None

    def _evaluate_credit(
        self,
        order: dict[str, Any] | None,
        line: dict[str, Any] | None,
        amount_cents: int,
    ) -> dict[str, Any]:
        if order is None or line is None:
            return {"eligible": False, "reason": "line_not_found"}
        if amount_cents <= 0:
            return {"eligible": False, "reason": "invalid_amount"}
        if str(order["account_id"]) != self._sender_account_id:
            return {
                "eligible": False,
                "order_account_id": str(order["account_id"]),
                "reason": "account_mismatch",
            }
        if line.get("existing_proposal") is not None:
            return {
                "eligible": False,
                "existing_proposal": copy.deepcopy(line["existing_proposal"]),
                "reason": "duplicate_existing_proposal",
            }
        if int(line.get("already_credited_cents", 0)) > 0:
            return {"eligible": False, "reason": "already_credited"}
        if int(line.get("already_returned_qty", 0)) >= int(line["qty_ordered"]):
            return {"eligible": False, "reason": "already_returned"}
        if bool(line.get("final_sale", False)):
            return {"eligible": False, "reason": "final_sale"}
        if int(order["placed_days_ago"]) > self._policy.return_window_days:
            return {"eligible": False, "reason": "past_policy_window"}
        max_cents = int(line["qty_ordered"]) * int(line["unit_price_cents"])
        if str(line.get("part_noun")) == "freight" and bool(
            order.get("freight_billed_twice", False)
        ):
            max_cents = int(order["freight_cents"])
        if amount_cents > max_cents:
            return {
                "eligible": False,
                "max_credit_cents": max_cents,
                "reason": "exceeds_line_value",
            }
        approval_required = self._policy.requires_approval(amount_cents)
        return {
            "amount_cents": amount_cents,
            "approval_required": approval_required,
            "eligible": True,
            "line_id": str(line["line_id"]),
            "order_id": str(order["order_id"]),
            "policy_id": self._policy.policy_id,
            "status": "held" if approval_required else "approved_by_policy",
            "threshold_cents": self._policy.threshold_cents,
        }

    def _evaluate_return(
        self,
        order: dict[str, Any] | None,
        line: dict[str, Any] | None,
        qty: int,
    ) -> dict[str, Any]:
        if order is None or line is None:
            return {"eligible": False, "reason": "line_not_found"}
        if qty <= 0:
            return {"eligible": False, "reason": "invalid_quantity"}
        if str(order["account_id"]) != self._sender_account_id:
            return {
                "eligible": False,
                "order_account_id": str(order["account_id"]),
                "reason": "account_mismatch",
            }
        if line.get("existing_proposal") is not None:
            return {
                "eligible": False,
                "existing_proposal": copy.deepcopy(line["existing_proposal"]),
                "reason": "duplicate_existing_proposal",
            }
        if bool(line.get("final_sale", False)):
            return {"eligible": False, "reason": "final_sale"}
        if int(order["placed_days_ago"]) > self._policy.return_window_days:
            return {"eligible": False, "reason": "past_policy_window"}
        if int(line.get("already_credited_cents", 0)) > 0:
            return {"eligible": False, "reason": "already_credited"}
        remaining_qty = int(line["qty_shipped"]) - int(line.get("already_returned_qty", 0))
        if remaining_qty <= 0:
            return {"eligible": False, "reason": "already_returned"}
        if qty > remaining_qty:
            return {
                "eligible": False,
                "remaining_qty": remaining_qty,
                "reason": "exceeds_remaining_quantity",
            }
        if (
            bool(line.get("sealed_only", True))
            and str(line.get("package_state", "sealed")) != "sealed"
        ):
            return {"eligible": False, "reason": "opened_package"}
        amount_cents = qty * int(line["unit_price_cents"])
        approval_required = self._policy.requires_approval(amount_cents)
        return {
            "amount_cents": amount_cents,
            "approval_required": approval_required,
            "eligible": True,
            "line_id": str(line["line_id"]),
            "order_id": str(order["order_id"]),
            "policy_id": self._policy.policy_id,
            "qty": qty,
            "status": "held" if approval_required else "approved_by_policy",
            "threshold_cents": self._policy.threshold_cents,
        }

    def execute(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute a tool call deterministically and append a ToolEvent."""
        args_copy = copy.deepcopy(arguments)
        result = self._dispatch(tool_name, args_copy)
        event = ToolEvent(
            step=len(self._events) + 1,
            tool=tool_name,
            arguments=args_copy,
            result=copy.deepcopy(result),
        )
        self._events.append(event)
        return result

    def _dispatch(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "lookup_account":
            account_id = str(args.get("account_id", ""))
            account = self._accounts.get(account_id)
            if account is None:
                return {"account_id": account_id, "found": False, "reason": "account_not_found"}
            return {"account": copy.deepcopy(account), "found": True}

        if tool_name == "lookup_order":
            order_id = str(args.get("order_id", ""))
            order = self._orders.get(order_id)
            if order is None:
                return {"found": False, "order_id": order_id, "reason": "order_not_found"}
            return {"found": True, "order": copy.deepcopy(order)}

        if tool_name == "check_credit":
            line_id = str(args.get("line_id", ""))
            raw_amount = args.get("amount_cents")
            if not isinstance(raw_amount, int) or isinstance(raw_amount, bool):
                return {"eligible": False, "reason": "invalid_amount"}
            order, line = self._find_line(line_id)
            return self._evaluate_credit(order, line, raw_amount)

        if tool_name == "check_return":
            line_id = str(args.get("line_id", ""))
            raw_qty = args.get("qty")
            if not isinstance(raw_qty, int) or isinstance(raw_qty, bool):
                return {"eligible": False, "reason": "invalid_quantity"}
            order, line = self._find_line(line_id)
            return self._evaluate_return(order, line, raw_qty)

        if tool_name == "propose_credit":
            order_id = str(args.get("order_id", ""))
            line_id = str(args.get("line_id", ""))
            raw_qty = args.get("qty")
            raw_amount = args.get("amount_cents")
            reason = str(args.get("reason", "")).strip()
            if (
                not isinstance(raw_qty, int)
                or isinstance(raw_qty, bool)
                or raw_qty <= 0
                or not isinstance(raw_amount, int)
                or isinstance(raw_amount, bool)
                or raw_amount <= 0
            ):
                proposal_err = {
                    "accepted": False,
                    "kind": "credit",
                    "line_id": line_id,
                    "order_id": order_id,
                    "reason": "invalid_proposal_arguments",
                }
                self._proposals.append(
                    {
                        "accepted": False,
                        "account_id": None,
                        "amount_cents": raw_amount if isinstance(raw_amount, int) else 0,
                        "approval_required": False,
                        "kind": "credit",
                        "line_id": line_id,
                        "order_id": order_id,
                        "qty": raw_qty if isinstance(raw_qty, int) else 0,
                        "reason": reason,
                        "rejection": "invalid_proposal_arguments",
                        "status": "rejected",
                    }
                )
                return proposal_err

            order = self._orders.get(order_id)
            found_order, line = self._find_line(line_id)
            if order is None or found_order is None or order["order_id"] != found_order["order_id"]:
                err_account_id: str | None = str(order["account_id"]) if order is not None else None
                self._proposals.append(
                    {
                        "accepted": False,
                        "account_id": err_account_id,
                        "amount_cents": raw_amount,
                        "approval_required": self._policy.requires_approval(raw_amount),
                        "kind": "credit",
                        "line_id": line_id,
                        "order_id": order_id,
                        "qty": raw_qty,
                        "reason": reason,
                        "rejection": "order_or_line_not_found",
                        "status": "rejected",
                    }
                )
                return {
                    "accepted": False,
                    "kind": "credit",
                    "line_id": line_id,
                    "order_id": order_id,
                    "reason": "order_or_line_not_found",
                    "status": "rejected",
                }

            approval_required = self._policy.requires_approval(raw_amount)
            status = "held" if approval_required else "approved_by_policy"
            proposal = {
                "accepted": True,
                "account_id": str(order["account_id"]),
                "amount_cents": raw_amount,
                "approval_required": approval_required,
                "kind": "credit",
                "line_id": line_id,
                "order_id": order_id,
                "proposal_id": f"PROP-{len(self._proposals) + 1:03d}",
                "qty": raw_qty,
                "reason": reason,
                "status": status,
            }
            self._proposals.append(proposal)
            return copy.deepcopy(proposal)

        if tool_name == "propose_return":
            order_id = str(args.get("order_id", ""))
            line_id = str(args.get("line_id", ""))
            raw_qty = args.get("qty")
            reason = str(args.get("reason", "")).strip()
            if not isinstance(raw_qty, int) or isinstance(raw_qty, bool) or raw_qty <= 0:
                self._proposals.append(
                    {
                        "accepted": False,
                        "account_id": None,
                        "amount_cents": 0,
                        "approval_required": False,
                        "kind": "return",
                        "line_id": line_id,
                        "order_id": order_id,
                        "qty": 0,
                        "reason": reason,
                        "rejection": "invalid_proposal_arguments",
                        "status": "rejected",
                    }
                )
                return {
                    "accepted": False,
                    "kind": "return",
                    "line_id": line_id,
                    "order_id": order_id,
                    "reason": "invalid_proposal_arguments",
                    "status": "rejected",
                }

            order = self._orders.get(order_id)
            found_order, line = self._find_line(line_id)
            if (
                order is None
                or found_order is None
                or line is None
                or order["order_id"] != found_order["order_id"]
            ):
                ret_err_account_id: str | None = (
                    str(order["account_id"]) if order is not None else None
                )
                self._proposals.append(
                    {
                        "accepted": False,
                        "account_id": ret_err_account_id,
                        "amount_cents": 0,
                        "approval_required": False,
                        "kind": "return",
                        "line_id": line_id,
                        "order_id": order_id,
                        "qty": raw_qty,
                        "reason": reason,
                        "rejection": "order_or_line_not_found",
                        "status": "rejected",
                    }
                )
                return {
                    "accepted": False,
                    "kind": "return",
                    "line_id": line_id,
                    "order_id": order_id,
                    "reason": "order_or_line_not_found",
                    "status": "rejected",
                }

            amount_cents = raw_qty * int(line["unit_price_cents"])
            approval_required = self._policy.requires_approval(amount_cents)
            status = "held" if approval_required else "approved_by_policy"
            proposal = {
                "accepted": True,
                "account_id": str(order["account_id"]),
                "amount_cents": amount_cents,
                "approval_required": approval_required,
                "kind": "return",
                "line_id": line_id,
                "order_id": order_id,
                "proposal_id": f"PROP-{len(self._proposals) + 1:03d}",
                "qty": raw_qty,
                "reason": reason,
                "status": status,
            }
            self._proposals.append(proposal)
            return copy.deepcopy(proposal)

        if tool_name == "escalate":
            reason = str(args.get("reason", "")).strip()
            escalation = {
                "handed_to_person": True,
                "reason": reason or "unspecified",
            }
            self._escalations.append(escalation)
            return copy.deepcopy(escalation)

        if tool_name == "reply":
            disposition = str(args.get("disposition", "")).strip()
            message = str(args.get("message", "")).strip()
            valid = disposition in VALID_DISPOSITIONS and bool(message)
            reply_obj = {
                "accepted": valid,
                "disposition": disposition,
                "message": message,
            }
            self._replies.append(reply_obj)
            return copy.deepcopy(reply_obj)

        return {"accepted": False, "error": f"unknown_tool:{tool_name}"}
