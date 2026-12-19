"""Pre-registration commitments artifact (set, labels, policy, method, pilot rule, models)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.agent.prompt import SUBJECT_MODELS, build_system_prompt
from shadow_replay.backend import openai_tool_schemas
from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    canonical_sha256,
    parse_strict_json,
    sha256_hex,
)
from shadow_replay.compare import COMPARISON_SEED_TAG
from shadow_replay.score import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED_TAG,
    HELD_OUT_DENOMINATOR,
    SCORER_METHOD_ID,
)
from shadow_replay.tickets.generator import load_frozen_split
from shadow_replay.tickets.stream import GENERATOR_VERSION, PUBLIC_SEED
from shadow_replay.types import CATEGORY_ORDER

COMMITTED_STEP_BUDGET = 8
COMMITTED_SEED = 0
COMMITTED_MAX_TOKENS = 1024
PILOT_TICKET_COUNT = 10
PILOT_SELECTION_RULE = "development_split_longest_customer_message_desc_then_ticket_id_asc"
_HEX64_RE = re.compile(r"^[0-9a-f]{64}\Z")


def is_valid_sha256_hex(value: object) -> bool:
    return isinstance(value, str) and bool(_HEX64_RE.fullmatch(value))


def select_longest_development_tickets(
    tickets_dir: Path,
    *,
    count: int = PILOT_TICKET_COUNT,
    policy: SupportPolicyV1 | None = None,
) -> list[dict[str, Any]]:
    """Return the `count` development-split tickets with the longest customer messages."""
    if count <= 0:
        raise ValueError("Pilot ticket count must be positive")
    active_policy = policy or load_support_policy()
    dev_tickets, _, _ = load_frozen_split(tickets_dir, "development", policy=active_policy)
    for t in dev_tickets:
        if t.get("split") != "development":
            raise ArtifactError("Pilot rule refuses non-development ticket")
    ranked = sorted(
        dev_tickets,
        key=lambda t: (-len(str(t["agent_input"]["message"])), str(t["ticket_id"])),
    )
    return ranked[:count]


def select_pilot_ticket_ids(
    tickets_dir: Path,
    *,
    count: int = PILOT_TICKET_COUNT,
    policy: SupportPolicyV1 | None = None,
) -> list[str]:
    """Deterministically select the `count` longest development-split ticket IDs."""
    return [
        str(t["ticket_id"])
        for t in select_longest_development_tickets(tickets_dir, count=count, policy=policy)
    ]


def build_method_commitment(
    *,
    policy: SupportPolicyV1,
    step_budget: int = COMMITTED_STEP_BUDGET,
) -> dict[str, Any]:
    """Build the canonical scoring & prompt method descriptor whose SHA-256 is pre-registered."""
    return {
        "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
        "bootstrap_seed": BOOTSTRAP_SEED_TAG,
        "categories_ordered": list(CATEGORY_ORDER),
        "comparison_seed": COMPARISON_SEED_TAG,
        "held_out_denominator": HELD_OUT_DENOMINATOR,
        "max_tokens": COMMITTED_MAX_TOKENS,
        "outcome_precedence": [
            "wrong_action",
            "correct",
            "handed_to_person",
            "missed",
            "not_run",
        ],
        "policy_id": policy.policy_id,
        "policy_sha256": policy.canonical_sha256,
        "scorer_method": SCORER_METHOD_ID,
        "seed": COMMITTED_SEED,
        "step_budget": step_budget,
        "system_prompt_sha256": sha256_hex(build_system_prompt(policy).encode("utf-8")),
        "temperature": 0,
        "tools_schema_sha256": canonical_sha256(openai_tool_schemas()),
        "wrong_action_codes": ["W1", "W2", "W3", "W4", "W5", "W6"],
    }


def build_pilot_rule_commitment(
    tickets_dir: Path,
    *,
    policy: SupportPolicyV1,
) -> dict[str, Any]:
    """Build the pre-registered pilot selection and non-tuning rule."""
    selected_ids = select_pilot_ticket_ids(tickets_dir, count=PILOT_TICKET_COUNT, policy=policy)
    return {
        "fit_failure_handling": "record_as_not_run_with_reason_never_drop",
        "held_out_touched": False,
        "measured_outputs": [
            "fit_status",
            "peak_vram_bytes",
            "max_ticket_seconds",
            "median_ticket_seconds",
            "tokens_per_second",
        ],
        "models": [spec.model_id for spec in SUBJECT_MODELS],
        "purpose": "fit_and_runtime_only",
        "selected_ticket_ids": selected_ids,
        "selection_rule": PILOT_SELECTION_RULE,
        "split": "development",
        "ticket_count": PILOT_TICKET_COUNT,
    }


def build_commitments(
    tickets_dir: Path,
    *,
    policy: SupportPolicyV1 | None = None,
    step_budget: int = COMMITTED_STEP_BUDGET,
    weights_by_model: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build deterministic pre-replay commitments bound by SHA-256."""
    active_policy = policy or load_support_policy()
    _, _, manifest = load_frozen_split(tickets_dir, "held-out", policy=active_policy)
    _, _, _ = load_frozen_split(tickets_dir, "development", policy=active_policy)
    manifest_sha = sha256_hex((tickets_dir / "manifest.json").read_bytes())
    files = manifest["files"]

    method_spec = build_method_commitment(policy=active_policy, step_budget=step_budget)
    method_sha256 = canonical_sha256(method_spec)
    pilot_rule = build_pilot_rule_commitment(tickets_dir, policy=active_policy)
    pilot_rule_sha256 = canonical_sha256(pilot_rule)

    pins = dict(weights_by_model or {})
    known_ids = {spec.model_id for spec in SUBJECT_MODELS}
    unknown_pins = set(pins) - known_ids
    if unknown_pins:
        raise ArtifactError(f"Cannot pin unknown model(s) in commitments: {sorted(unknown_pins)}")

    models_list: list[dict[str, Any]] = []
    for spec in SUBJECT_MODELS:
        pinned_sha = pins.get(spec.model_id)
        if pinned_sha is not None and not is_valid_sha256_hex(pinned_sha):
            raise ArtifactError(f"Invalid weights_sha256 pin for {spec.model_id}: {pinned_sha!r}")
        models_list.append(
            {
                "disable_thinking": spec.disable_thinking,
                "family": spec.family,
                "hf_repository": spec.hf_repository,
                "license": spec.license_spdx,
                "max_tokens": COMMITTED_MAX_TOKENS,
                "model_id": spec.model_id,
                "native_context": spec.native_context,
                "published_size": spec.published_size,
                "quantization_format": "GGUF",
                "quantization_scheme": "Q4_K_M",
                "temperature": 0,
                "variant": spec.variant,
                "weights_sha256": pinned_sha,
                "weights_sha256_unavailable_reason": (
                    None
                    if pinned_sha is not None
                    else "Pinned on the recording host immediately prior to Run 1 pilot."
                ),
            }
        )

    return {
        "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
        "bootstrap_seed": BOOTSTRAP_SEED_TAG,
        "comparison_seed": COMPARISON_SEED_TAG,
        "dataset": {
            "development_count": manifest["counts"]["development"],
            "development_labels_sha256": files["labels/development.jsonl"]["sha256"],
            "development_tickets_sha256": files["development.jsonl"]["sha256"],
            "generator_version": GENERATOR_VERSION,
            "held_out_clusters": manifest["counts"]["held_out_clusters"],
            "held_out_count": manifest["counts"]["held_out"],
            "held_out_labels_sha256": files["labels/held_out.jsonl"]["sha256"],
            "held_out_tickets_sha256": files["held_out.jsonl"]["sha256"],
            "manifest_sha256": manifest_sha,
            "public_seed": PUBLIC_SEED,
        },
        "fictional_client": "Cotter & Key",
        "hardware_target": "one 12 GB RTX 5070",
        "method": method_spec,
        "method_sha256": method_sha256,
        "models": models_list,
        "pilot_rule": pilot_rule,
        "pilot_rule_sha256": pilot_rule_sha256,
        "policy": {
            "policy_id": active_policy.policy_id,
            "sha256": active_policy.canonical_sha256,
            "threshold_cents": active_policy.threshold_cents,
            "threshold_inclusive": active_policy.threshold_inclusive,
        },
        "schema": "support.commitments.v1",
        "scorer_method": SCORER_METHOD_ID,
        "step_budget": step_budget,
        "synthetic": True,
    }


def write_commitments(
    out_path: Path,
    tickets_dir: Path,
    *,
    weights_by_model: dict[str, str] | None = None,
) -> dict[str, Any]:
    doc = build_commitments(tickets_dir, weights_by_model=weights_by_model)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(canonical_bytes(doc) + b"\n")
    return doc


def verify_commitments(
    commitments_path: Path,
    tickets_dir: Path,
    *,
    require_pinned_model: str | None = None,
) -> dict[str, Any]:
    """Verify pre-registration commitments fail-closed against dataset, policy, and method."""
    if not commitments_path.is_file():
        raise ArtifactError(f"Missing pre-registration commitments file: {commitments_path}")
    actual = parse_strict_json(commitments_path.read_text(encoding="utf-8"))
    if not isinstance(actual, dict):
        raise ArtifactError("Commitments root must be a JSON object")

    expected = build_commitments(tickets_dir)
    actual_normalized = parse_strict_json(canonical_bytes(actual))

    actual_models = actual_normalized.get("models")
    expected_models = expected["models"]
    if not isinstance(actual_models, list) or len(actual_models) != len(expected_models):
        raise ArtifactError("Pre-replay commitments model list mismatch")

    pinned_by_model: dict[str, str | None] = {}
    for act_m, exp_m in zip(actual_models, expected_models, strict=True):
        if not isinstance(act_m, dict):
            raise ArtifactError("Committed model entry must be an object")
        m_id = str(act_m.get("model_id", ""))
        w_sha = act_m.get("weights_sha256")
        w_reason = act_m.get("weights_sha256_unavailable_reason")
        if w_sha is not None:
            if not is_valid_sha256_hex(w_sha) or w_reason is not None:
                raise ArtifactError("Invalid weights_sha256 pin in commitments")
            pinned_by_model[m_id] = str(w_sha)
            act_m["weights_sha256"] = None
            act_m["weights_sha256_unavailable_reason"] = exp_m["weights_sha256_unavailable_reason"]
        else:
            pinned_by_model[m_id] = None

    if actual_normalized != expected:
        raise ArtifactError(
            "Pre-replay commitments do not match frozen dataset, policy, method, or pilot rule"
        )

    if require_pinned_model is not None:
        if require_pinned_model not in pinned_by_model:
            raise ArtifactError(
                f"Model {require_pinned_model!r} is not in pre-registered commitments"
            )
        if pinned_by_model[require_pinned_model] is None:
            raise ArtifactError(
                f"Pre-registered commitments have unpinned weights_sha256 (null) for "
                f"{require_pinned_model!r}; pin weight-file SHA-256 before GPU pilot/replay"
            )

    return actual
