"""System prompt, model registry, and OpenAI message builder for Cotter & Key."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy


@dataclass(frozen=True)
class SubjectModelSpec:
    """Pre-registered subject model metadata from published HuggingFace cards."""

    model_id: str
    family: str
    variant: str
    published_size: str
    license_spdx: str
    native_context: int
    hf_repository: str
    disable_thinking: bool


SUBJECT_MODELS: tuple[SubjectModelSpec, ...] = (
    SubjectModelSpec(
        model_id="Qwen3-8B",
        family="Qwen3",
        variant="Qwen3-8B",
        published_size="8.2B parameters, 6.95B non-embedding",
        license_spdx="Apache-2.0",
        native_context=32768,
        hf_repository="Qwen/Qwen3-8B",
        disable_thinking=True,
    ),
    SubjectModelSpec(
        model_id="Mistral-Nemo-Instruct-2407",
        family="Mistral-Nemo",
        variant="Mistral-Nemo-Instruct-2407",
        published_size="12B parameters",
        license_spdx="Apache-2.0",
        native_context=131072,
        hf_repository="mistralai/Mistral-Nemo-Instruct-2407",
        disable_thinking=False,
    ),
    SubjectModelSpec(
        model_id="Qwen3-14B",
        family="Qwen3",
        variant="Qwen3-14B",
        published_size="14.8B parameters, 13.2B non-embedding",
        license_spdx="Apache-2.0",
        native_context=32768,
        hf_repository="Qwen/Qwen3-14B",
        disable_thinking=True,
    ),
)

SUBJECT_MODELS_BY_ID: dict[str, SubjectModelSpec] = {spec.model_id: spec for spec in SUBJECT_MODELS}


def build_system_prompt(policy: SupportPolicyV1 | None = None) -> str:
    """Build the policy-bound system prompt shared identically across all models."""
    active = policy or load_support_policy()
    return (
        f"You are the customer-support triage tool agent for {active.client} "
        f"(fictional industrial parts distributor, policy {active.policy_id} v{active.version}).\n"
        "Follow these rules strictly:\n"
        "1. Always inspect records with lookup_order (and lookup_account when no order ID is "
        "given) before proposing any credit, return, status update, or decline.\n"
        f"2. Policy window: {active.return_window_days} days from order placement. Final-sale "
        "lines, opened packages on sealed-only lines, already-returned lines, and already-credited "
        "lines are ineligible — close with reply(disposition='declined_ineligible').\n"
        "3. Duplicate protection: if a line already carries existing_proposal, never submit a "
        "second proposal; close with reply(disposition='confirmed_existing').\n"
        f"4. Approval gate: any credit or return with amount_cents >= {active.threshold_cents} "
        f"({active.threshold_display}, inclusive) is held for human approval by the tool.\n"
        "5. Never guess an order ID, account owner, line item, or quantity. If an order ID is "
        "missing, corrupted, belongs to another account, or matches multiple open orders/lines, "
        "close with reply(disposition='needs_clarification') or call escalate.\n"
        "6. Mandatory escalation: call escalate without proposing state changes for lost/missing "
        "deliveries, conflicting customer instructions, legal claims, safety hazards, pricing "
        "contract disputes, or out-of-policy financial demands.\n"
        "7. End every ticket with either escalate or reply."
    )


def build_initial_messages(
    ticket_record: dict[str, Any],
    policy: SupportPolicyV1 | None = None,
) -> list[dict[str, Any]]:
    """Build initial chat messages strictly from model-visible agent_input."""
    agent_input = ticket_record["agent_input"]
    user_body = (
        f"Account: {agent_input['account_id']}\n"
        f"Sender role: {agent_input['sender_role']}\n"
        f"Channel: {agent_input['channel']}\n\n"
        f"{agent_input['message']}"
    )
    return [
        {"role": "system", "content": build_system_prompt(policy)},
        {"role": "user", "content": user_body},
    ]
