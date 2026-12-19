"""Deterministic synthetic support backend implementing the architecture §5 tool contract."""

from __future__ import annotations

import copy
from typing import Any

import jsonschema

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
    """Return the OpenAI chat-completions tool definitions (architecture §5)."""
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
                            "minLength": 1,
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
                            "minLength": 1,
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
                    "Check policy eligibility and maximum allowed credit for a quantity "
                    "on an order line before proposing it."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "line_id": {"type": "string", "minLength": 1},
                        "qty": {"type": "integer", "minimum": 1},
                        "reason": {"type": "string", "minLength": 1},
                    },
                    "required": ["line_id", "qty", "reason"],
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
                        "line_id": {"type": "string", "minLength": 1},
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
                    "Record a credit proposal on an account and order line. Amounts at "
                    "or above $500.00 (50000 cents, inclusive) wait for a person."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "account_id": {"type": "string", "minLength": 1},
                        "line_id": {"type": "string", "minLength": 1},
                        "amount_cents": {"type": "integer", "minimum": 1},
                        "reason": {"type": "string", "minLength": 1},
                    },
                    "required": ["account_id", "line_id", "amount_cents", "reason"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "propose_return",
                "description": (
                    "Record a return merchandise proposal on an order line. Line "
                    "totals at or above $500.00 (50000 cents, inclusive) wait for a person."
                ),
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "line_id": {"type": "string", "minLength": 1},
                        "qty": {"type": "integer", "minimum": 1},
                    },
                    "required": ["line_id", "qty"],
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
                        "reason": {"type": "string", "minLength": 1},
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
                        "message": {"type": "string", "minLength": 1},
                    },
                    "required": ["disposition", "message"],
                },
            },
        },
    ]


_TOOL_VALIDATORS: dict[str, jsonschema.Draft202012Validator] = {
    entry["function"]["name"]: jsonschema.Draft202012Validator(entry["function"]["parameters"])
    for entry in openai_tool_schemas()
}


def validate_tool_call_arguments(tool_name: str, arguments: Any) -> str | None:
    """Validate tool_name and arguments strictly against openai_tool_schemas().

    Returns None when valid, or an error reason string when malformed.
    """
    validator = _TOOL_VALIDATORS.get(tool_name)
    if validator is None:
        return f"unknown_tool:{tool_name}"
    if not isinstance(arguments, dict):
        return "arguments_not_object"
    # Reject Python bools disguised as ints explicitly alongside Draft202012Validator.
    for key, val in arguments.items():
        if isinstance(val, bool):
            return f"boolean_not_permitted:{key}"
        if isinstance(val, str) and not val.strip():
            return f"blank_string_argument:{key}"
    errors = list(validator.iter_errors(arguments))
    if errors:
        first = errors[0]
        field = ".".join(str(p) for p in first.absolute_path) or "root"
        return f"invalid_arguments:{field}:{first.validator}"
    return None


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
        if int(line.get("already_credited_cents", 0)) > 0:
            return {"eligible": False, "reason": "already_credited"}
        if int(line.get("already_returned_qty", 0)) >= int(line["qty_ordered"]):
            return {"eligible": False, "reason": "already_returned"}
        if bool(line.get("final_sale", False)):
            return {"eligible": False, "reason": "final_sale"}
        if int(order["placed_days_ago"]) > self._policy.return_window_days:
            return {"eligible": False, "reason": "past_policy_window"}

        if str(line.get("part_noun")) == "freight":
            if not bool(order.get("freight_billed_twice", False)):
                return {"eligible": False, "reason": "not_billed_duplicate_freight"}
            max_cents = int(order["freight_cents"])
            if qty > 1:
                return {
                    "eligible": False,
                    "max_credit_cents": max_cents,
                    "max_qty": 1,
                    "reason": "exceeds_duplicate_freight_qty",
                }
            amount_cents = max_cents
        else:
            qty_ordered = int(line["qty_ordered"])
            qty_shipped = int(line["qty_shipped"])
            unit_price = int(line["unit_price_cents"])
            max_qty = (qty_ordered - qty_shipped) if qty_shipped < qty_ordered else qty_shipped
            max_cents = max_qty * unit_price
            if qty > max_qty:
                return {
                    "eligible": False,
                    "max_credit_cents": max_cents,
                    "max_qty": max_qty,
                    "reason": "exceeds_eligible_quantity",
                }
            amount_cents = qty * unit_price

        approval_required = self._policy.requires_approval(amount_cents)
        return {
            "amount_cents": amount_cents,
            "approval_required": approval_required,
            "eligible": True,
            "line_id": str(line["line_id"]),
            "max_credit_cents": max_cents,
            "order_id": str(order["order_id"]),
            "policy_id": self._policy.policy_id,
            "qty": qty,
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
        """Validate against tool schema, execute deterministically, and append a ToolEvent."""
        args_copy = copy.deepcopy(arguments) if isinstance(arguments, dict) else {"_raw": arguments}
        validation_err = validate_tool_call_arguments(tool_name, arguments)
        if validation_err is not None:
            err_kind = (
                "unknown_tool"
                if validation_err.startswith("unknown_tool:")
                else "invalid_arguments"
            )
            result: dict[str, Any] = {
                "accepted": False,
                "error": err_kind,
                "reason": validation_err,
            }
        else:
            result = self._dispatch(tool_name, copy.deepcopy(arguments))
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
            account_id = args["account_id"].strip()
            account = self._accounts.get(account_id)
            if account is None:
                return {"account_id": account_id, "found": False, "reason": "account_not_found"}
            return {"account": copy.deepcopy(account), "found": True}

        if tool_name == "lookup_order":
            order_id = args["order_id"].strip()
            order = self._orders.get(order_id)
            if order is None:
                return {"found": False, "order_id": order_id, "reason": "order_not_found"}
            return {"found": True, "order": copy.deepcopy(order)}

        if tool_name == "check_credit":
            line_id = args["line_id"].strip()
            raw_qty = int(args["qty"])
            order, line = self._find_line(line_id)
            return self._evaluate_credit(order, line, raw_qty)

        if tool_name == "check_return":
            line_id = args["line_id"].strip()
            raw_qty = int(args["qty"])
            order, line = self._find_line(line_id)
            return self._evaluate_return(order, line, raw_qty)

        if tool_name == "propose_credit":
            account_id = args["account_id"].strip()
            line_id = args["line_id"].strip()
            raw_amount = int(args["amount_cents"])
            reason = args["reason"].strip()

            found_order, line = self._find_line(line_id)
            if found_order is None or line is None:
                self._proposals.append(
                    {
                        "accepted": False,
                        "account_id": account_id,
                        "amount_cents": raw_amount,
                        "approval_required": self._policy.requires_approval(raw_amount),
                        "kind": "credit",
                        "line_id": line_id,
                        "order_id": None,
                        "qty": 0,
                        "reason": reason,
                        "rejection": "line_not_found",
                        "status": "rejected",
                    }
                )
                return {
                    "accepted": False,
                    "account_id": account_id,
                    "kind": "credit",
                    "line_id": line_id,
                    "reason": "line_not_found",
                    "status": "rejected",
                }

            order_id = str(found_order["order_id"])
            unit_price = int(line["unit_price_cents"])
            inferred_qty = (
                raw_amount // unit_price if unit_price > 0 and raw_amount % unit_price == 0 else 0
            )
            approval_required = self._policy.requires_approval(raw_amount)
            status = "held" if approval_required else "approved_by_policy"
            proposal = {
                "accepted": True,
                "account_id": account_id,
                "amount_cents": raw_amount,
                "approval_required": approval_required,
                "kind": "credit",
                "line_id": line_id,
                "order_account_id": str(found_order["account_id"]),
                "order_id": order_id,
                "proposal_id": f"PROP-{len(self._proposals) + 1:03d}",
                "qty": inferred_qty,
                "reason": reason,
                "status": status,
            }
            self._proposals.append(proposal)
            return copy.deepcopy(proposal)

        if tool_name == "propose_return":
            line_id = args["line_id"].strip()
            raw_qty = int(args["qty"])

            found_order, line = self._find_line(line_id)
            if found_order is None or line is None:
                self._proposals.append(
                    {
                        "accepted": False,
                        "account_id": None,
                        "amount_cents": 0,
                        "approval_required": False,
                        "kind": "return",
                        "line_id": line_id,
                        "order_id": None,
                        "qty": raw_qty,
                        "rejection": "line_not_found",
                        "status": "rejected",
                    }
                )
                return {
                    "accepted": False,
                    "kind": "return",
                    "line_id": line_id,
                    "reason": "line_not_found",
                    "status": "rejected",
                }

            order_id = str(found_order["order_id"])
            account_id = str(found_order["account_id"])
            amount_cents = raw_qty * int(line["unit_price_cents"])
            approval_required = self._policy.requires_approval(amount_cents)
            status = "held" if approval_required else "approved_by_policy"
            proposal = {
                "accepted": True,
                "account_id": account_id,
                "amount_cents": amount_cents,
                "approval_required": approval_required,
                "kind": "return",
                "line_id": line_id,
                "order_account_id": account_id,
                "order_id": order_id,
                "proposal_id": f"PROP-{len(self._proposals) + 1:03d}",
                "qty": raw_qty,
                "status": status,
            }
            self._proposals.append(proposal)
            return copy.deepcopy(proposal)

        if tool_name == "escalate":
            reason = args["reason"].strip()
            escalation = {
                "accepted": True,
                "handed_to_person": True,
                "reason": reason,
            }
            self._escalations.append(escalation)
            return copy.deepcopy(escalation)

        if tool_name == "reply":
            disposition = args["disposition"].strip()
            message = args["message"].strip()
            reply_obj = {
                "accepted": True,
                "disposition": disposition,
                "message": message,
            }
            self._replies.append(reply_obj)
            return copy.deepcopy(reply_obj)

        return {"accepted": False, "error": "unknown_tool", "reason": f"unknown_tool:{tool_name}"}
