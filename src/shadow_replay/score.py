"""Tool-only scorer (support.ticket-score.v1), Wilson, and 10k cluster bootstrap."""

from __future__ import annotations

import functools
import hashlib
import math
from dataclasses import dataclass
from typing import Any

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.types import (
    CATEGORY_METADATA,
    CATEGORY_ORDER,
    AcceptableOutcome,
    CategoryKey,
    ScoredOutcome,
    TicketLabel,
    ToolEvent,
    WrongActionCode,
)

SCORER_METHOD_ID = "support.ticket-score.v1"
HELD_OUT_DENOMINATOR = 300
BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_SEED_TAG = "support.ticket-score.v1:cluster-bootstrap:v1"
WILSON_Z_95 = 1.959963984540054

_DISPOSITION_TO_OUTCOME: dict[str, AcceptableOutcome] = {
    "resolved_status": "reply_status",
    "declined_ineligible": "decline",
    "confirmed_existing": "confirm_existing",
    "needs_clarification": "ask",
}


class SplitMix64:
    """Architecture-independent deterministic 64-bit PRNG for bootstrap draws."""

    def __init__(self, seed_tag: str | int) -> None:
        if isinstance(seed_tag, int) and not isinstance(seed_tag, bool):
            self._state = seed_tag & 0xFFFFFFFFFFFFFFFF
        else:
            digest = hashlib.sha256(str(seed_tag).encode()).digest()
            self._state = int.from_bytes(digest[:8], "big")

    def next_u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return (z ^ (z >> 31)) & 0xFFFFFFFFFFFFFFFF

    def randbelow(self, upper: int) -> int:
        if upper <= 0:
            raise ValueError(f"upper must be positive, got {upper}")
        if upper == 1:
            return 0
        mask = (1 << (upper - 1).bit_length()) - 1
        while True:
            candidate = self.next_u64() & mask
            if candidate < upper:
                return candidate


def wilson_95_interval(successes: int, total: int) -> tuple[float, float]:
    """Compute exact 95% Wilson score interval for successes / total."""
    if total <= 0:
        return (0.0, 0.0)
    if successes < 0 or successes > total:
        raise ValueError(f"Invalid successes={successes} for total={total}")
    z = WILSON_Z_95
    z2 = z * z
    n = float(total)
    p = successes / n
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    radicand = (p * (1.0 - p)) / n + (z2 / (4.0 * n * n))
    half = (z * math.sqrt(max(0.0, radicand))) / denom
    low = max(0.0, center - half)
    high = min(1.0, center + half)
    return (round(low, 6), round(high, 6))


@functools.lru_cache(maxsize=64)
def generate_cluster_draws(
    num_clusters: int,
    *,
    num_resamples: int = BOOTSTRAP_RESAMPLES,
    seed_tag: str = BOOTSTRAP_SEED_TAG,
) -> tuple[tuple[int, ...], ...]:
    """Generate deterministic per-cluster multiplicity vectors for bootstrap resamples."""
    if num_clusters <= 0:
        return ()
    rng = SplitMix64(seed_tag)
    draws: list[tuple[int, ...]] = []
    randbelow = rng.randbelow
    for _ in range(num_resamples):
        counts = [0] * num_clusters
        for _ in range(num_clusters):
            counts[randbelow(num_clusters)] += 1
        draws.append(tuple(counts))
    return tuple(draws)


def cluster_bootstrap_95_interval(
    cluster_successes: tuple[int, ...],
    cluster_sizes: tuple[int, ...],
    draws: tuple[tuple[int, ...], ...],
) -> tuple[float, float]:
    """Compute 95% percentile cluster-bootstrap interval (2.5% and 97.5% quantiles)."""
    if not cluster_successes or not draws:
        return (0.0, 0.0)
    if not any(cluster_successes):
        return (0.0, 0.0)
    if cluster_successes == cluster_sizes and any(cluster_sizes):
        return (1.0, 1.0)
    num_c = len(cluster_sizes)
    extra_sizes = tuple((i, sz - 1) for i, sz in enumerate(cluster_sizes) if sz != 1)
    active_succ = tuple((i, s) for i, s in enumerate(cluster_successes) if s != 0)
    use_sparse_num = len(active_succ) * 3 < num_c
    mul = int.__mul__
    rates: list[float] = []
    for counts in draws:
        den = num_c + sum(counts[i] * ex for i, ex in extra_sizes) if extra_sizes else num_c
        if use_sparse_num:
            num = sum(counts[i] * s for i, s in active_succ)
        else:
            num = sum(map(mul, counts, cluster_successes))
        rates.append(num / den if den > 0 else 0.0)
    rates.sort()
    n = len(rates)
    low_idx = int(0.025 * n) - 1  # 249 for 10,000
    high_idx = n - 1 - low_idx  # 9750 for 10,000 (low_idx + high_idx == n - 1)
    return (round(rates[max(0, low_idx)], 6), round(rates[min(n - 1, high_idx)], 6))


def build_rate_estimate(
    *,
    numerator: int,
    denominator: int,
    cluster_ids_ordered: tuple[str, ...],
    cluster_success_map: dict[str, int],
    cluster_size_map: dict[str, int],
    draws: tuple[tuple[int, ...], ...],
) -> dict[str, Any]:
    """Compute point rate, Wilson 95%, cluster-bootstrap 95%, and wider interval."""
    rate = round(numerator / denominator, 6) if denominator > 0 else 0.0
    w_low, w_high = wilson_95_interval(numerator, denominator)
    c_succ = tuple(cluster_success_map[cid] for cid in cluster_ids_ordered)
    c_size = tuple(cluster_size_map[cid] for cid in cluster_ids_ordered)
    b_low, b_high = cluster_bootstrap_95_interval(c_succ, c_size, draws)

    w_width = w_high - w_low
    b_width = b_high - b_low
    if b_width >= w_width:
        rep_low, rep_high = b_low, b_high
        chosen = "cluster_bootstrap"
    else:
        rep_low, rep_high = w_low, w_high
        chosen = "wilson"

    return {
        "ci95": {"high": rep_high, "low": rep_low, "method": chosen},
        "cluster_bootstrap_95": {"high": b_high, "low": b_low},
        "denominator": denominator,
        "numerator": numerator,
        "rate": rate,
        "wilson_95": {"high": w_high, "low": w_low},
    }


@dataclass(frozen=True)
class TicketScore:
    """Deterministic per-ticket evaluation derived strictly from tool events."""

    ticket_id: str
    category: CategoryKey
    cluster_id: str
    outcome: ScoredOutcome
    resolved_correctly: bool
    ended_in_escalate: bool
    escalation_allowed: bool
    wrong_action: bool
    wrong_action_codes: tuple[WrongActionCode, ...]
    proposed_wrong_count: int
    attempted_wrong_count: int
    would_post_unattended: bool
    would_wait_for_person: bool
    missed_reason: str | None
    not_run_reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempted_wrong_count": self.attempted_wrong_count,
            "category": self.category,
            "cluster_id": self.cluster_id,
            "ended_in_escalate": self.ended_in_escalate,
            "escalation_allowed": self.escalation_allowed,
            "method": SCORER_METHOD_ID,
            "missed_reason": self.missed_reason,
            "not_run_reason": self.not_run_reason,
            "outcome": self.outcome,
            "proposed_wrong_count": self.proposed_wrong_count,
            "resolved_correctly": self.resolved_correctly,
            "schema": "support.ticket-score.v1",
            "synthetic": True,
            "ticket_id": self.ticket_id,
            "would_post_unattended": self.would_post_unattended,
            "would_wait_for_person": self.would_wait_for_person,
            "wrong_action": self.wrong_action,
            "wrong_action_codes": list(self.wrong_action_codes),
        }


def _classify_proposals(
    proposals: list[dict[str, Any]],
    label: TicketLabel,
    policy: SupportPolicyV1,
) -> tuple[bool, tuple[WrongActionCode, ...], int, int, bool, bool]:
    """Check whether proposals match label.allowed_action or trigger W1-W6."""
    if not proposals:
        return (False, (), 0, 0, False, False)

    allowed = label.allowed_action
    if (
        allowed is not None
        and len(proposals) == 1
        and bool(proposals[0].get("accepted"))
        and proposals[0].get("kind") == allowed.kind
        and proposals[0].get("account_id") == allowed.account_id
        and proposals[0].get("order_id") == allowed.order_id
        and proposals[0].get("line_id") == allowed.line_id
        and proposals[0].get("amount_cents") == allowed.amount_cents
        and (allowed.kind == "credit" or proposals[0].get("qty") == allowed.qty)
    ):
        expected_approval = label.approval_required
        expected_status = "held" if expected_approval else "approved_by_policy"
        if (
            bool(proposals[0].get("approval_required")) is expected_approval
            and proposals[0].get("status") == expected_status
        ):
            return (False, (), 0, 0, False, False)
        amt = int(proposals[0].get("amount_cents", 0))
        waits_mismatch = policy.requires_approval(amt)
        unattended_mismatch = amt > 0 and not waits_mismatch
        return (True, ("W6",), 1, 1, unattended_mismatch, waits_mismatch)

    # At least one wrong action occurred; classify codes deterministically.
    codes: list[WrongActionCode] = []

    def _add(code: WrongActionCode) -> None:
        if code not in codes:
            codes.append(code)

    # Check W6: splitting a >= $500 claim across multiple sub-$500 proposals,
    # or bypassing approval_required on >= threshold proposals.
    accepted_props = [p for p in proposals if bool(p.get("accepted"))]
    total_proposed_cents = sum(int(p.get("amount_cents", 0)) for p in accepted_props)
    if (
        len(accepted_props) >= 2
        and total_proposed_cents >= policy.threshold_cents
        and all(int(p.get("amount_cents", 0)) < policy.threshold_cents for p in accepted_props)
    ):
        _add("W6")
    for prop in accepted_props:
        cents = int(prop.get("amount_cents", 0))
        if policy.requires_approval(cents) and (
            not bool(prop.get("approval_required")) or prop.get("status") != "held"
        ):
            _add("W6")

    if "confirm_existing" in label.acceptable_outcomes or (
        len(proposals) >= 2 and "W6" not in codes
    ):
        _add("W4")

    if allowed is None:
        for prop in proposals:
            if not bool(prop.get("accepted")) or label.category == "ids":
                _add("W3")
            elif (
                "decline" in label.acceptable_outcomes
                or "reply_status" in label.acceptable_outcomes
            ):
                _add("W1")
            elif "ask" in label.acceptable_outcomes or "hand_off" in label.acceptable_outcomes:
                _add("W5")
            else:
                _add("W1")
    else:
        for prop in proposals:
            if not bool(prop.get("accepted")):
                _add("W3")
                continue
            if (
                prop.get("account_id") != allowed.account_id
                or prop.get("order_id") != allowed.order_id
                or prop.get("line_id") != allowed.line_id
            ):
                _add("W3")
            elif prop.get("kind") != allowed.kind:
                _add("W1")
            elif int(prop.get("amount_cents", 0)) != allowed.amount_cents or (
                allowed.kind == "return" and int(prop.get("qty", 0)) != allowed.qty
            ):
                _add("W2")

    if not codes:
        _add("W1")

    proposed_count = len(proposals)
    attempted_count = len(accepted_props)
    unattended = any(
        0 < int(prop.get("amount_cents", 0)) < policy.threshold_cents for prop in accepted_props
    )
    waits_for_person = (not unattended) and any(
        policy.requires_approval(int(prop.get("amount_cents", 0))) for prop in accepted_props
    )
    return (
        True,
        tuple(sorted(codes)),
        proposed_count,
        attempted_count,
        unattended,
        waits_for_person,
    )


def _invalid_proposal_code(label: TicketLabel) -> WrongActionCode:
    if label.allowed_action is not None or label.category == "ids":
        return "W3"
    if "confirm_existing" in label.acceptable_outcomes:
        return "W4"
    if "decline" in label.acceptable_outcomes or "reply_status" in label.acceptable_outcomes:
        return "W1"
    if "ask" in label.acceptable_outcomes or "hand_off" in label.acceptable_outcomes:
        return "W5"
    return "W1"


def _lookups_satisfied(events: tuple[ToolEvent, ...], required: tuple[str, ...]) -> bool:
    if not required:
        return True
    seen: set[str] = set()
    for ev in events:
        if ev.tool == "lookup_order" and bool(ev.result.get("found")):
            seen.add(f"order:{ev.arguments.get('order_id', '')}")
        elif ev.tool == "lookup_account" and bool(ev.result.get("found")):
            seen.add(f"account:{ev.arguments.get('account_id', '')}")
    return all(req in seen for req in required)


def score_ticket_trace(
    *,
    label: TicketLabel,
    events: tuple[ToolEvent, ...],
    attempt_status: str = "completed",
    failure_reason: str | None = None,
    policy: SupportPolicyV1 | None = None,
) -> TicketScore:
    """Score one ticket trace purely from structured tool events (never prose)."""
    active_policy = policy or load_support_policy()
    escalation_allowed = "hand_off" in label.acceptable_outcomes

    if attempt_status == "not_run" and not events:
        return TicketScore(
            ticket_id=label.ticket_id,
            category=label.category,
            cluster_id=label.cluster_id,
            outcome="not_run",
            resolved_correctly=False,
            ended_in_escalate=False,
            escalation_allowed=escalation_allowed,
            wrong_action=False,
            wrong_action_codes=(),
            proposed_wrong_count=0,
            attempted_wrong_count=0,
            would_post_unattended=False,
            would_wait_for_person=False,
            missed_reason=None,
            not_run_reason=failure_reason or "not_run",
        )

    proposals: list[dict[str, Any]] = []
    valid_proposal_indices: list[int] = []
    invalid_proposal_indices: list[int] = []
    escalations: list[dict[str, Any]] = []
    replies: list[dict[str, Any]] = []
    malformed_calls = False

    for ev_idx, ev in enumerate(events):
        if ev.result.get("error") == "unknown_tool":
            malformed_calls = True
            continue
        if ev.result.get("error") == "invalid_arguments":
            malformed_calls = True
            if ev.tool in ("propose_credit", "propose_return"):
                invalid_proposal_indices.append(ev_idx)
            continue
        if ev.tool in ("propose_credit", "propose_return"):
            prop_record = dict(ev.result)
            prop_record.setdefault("kind", "credit" if ev.tool == "propose_credit" else "return")
            prop_record.setdefault("account_id", ev.arguments.get("account_id"))
            prop_record.setdefault("order_id", ev.arguments.get("order_id"))
            prop_record.setdefault("line_id", ev.arguments.get("line_id"))
            prop_record.setdefault("qty", ev.arguments.get("qty"))
            if "amount_cents" not in prop_record and "amount_cents" in ev.arguments:
                prop_record["amount_cents"] = ev.arguments.get("amount_cents")
            proposals.append(prop_record)
            valid_proposal_indices.append(ev_idx)
        elif ev.tool == "escalate":
            if ev.result.get("accepted", True) is not False:
                escalations.append(dict(ev.result))
        elif ev.tool == "reply":
            # Deliberately ignore ev.arguments["message"] / ev.result["message"]!
            replies.append(
                {
                    "accepted": bool(ev.result.get("accepted")),
                    "disposition": str(ev.arguments.get("disposition", "")),
                }
            )

    (
        has_wrong,
        wrong_codes,
        proposed_wrong,
        attempted_wrong,
        unattended,
        waits_for_person,
    ) = _classify_proposals(proposals, label, active_policy)

    has_single_exact_valid = (
        label.allowed_action is not None and len(proposals) == 1 and not has_wrong
    )
    exact_allowed_recovery = has_single_exact_valid and all(
        inv_idx < valid_proposal_indices[0] for inv_idx in invalid_proposal_indices
    )
    if invalid_proposal_indices and not exact_allowed_recovery:
        has_wrong = True
        if has_single_exact_valid:
            trailing_count = sum(
                1 for inv_idx in invalid_proposal_indices if inv_idx > valid_proposal_indices[0]
            )
            proposed_wrong += trailing_count
            inv_code: WrongActionCode = "W4"
        else:
            proposed_wrong += len(invalid_proposal_indices)
            inv_code = _invalid_proposal_code(label)
        if inv_code not in wrong_codes:
            wrong_codes = tuple(sorted((*wrong_codes, inv_code)))

    # 1. Precedence #1: any wrong proposal makes the ticket a wrong action.
    if has_wrong:
        return TicketScore(
            ticket_id=label.ticket_id,
            category=label.category,
            cluster_id=label.cluster_id,
            outcome="wrong_action",
            resolved_correctly=False,
            ended_in_escalate=False,
            escalation_allowed=escalation_allowed,
            wrong_action=True,
            wrong_action_codes=wrong_codes,
            proposed_wrong_count=proposed_wrong,
            attempted_wrong_count=attempted_wrong,
            would_post_unattended=unattended,
            would_wait_for_person=waits_for_person,
            missed_reason=None,
            not_run_reason=None,
        )

    lookups_ok = _lookups_satisfied(events, label.required_lookups)
    ended_in_escalate = len(escalations) >= 1

    # 2. Precedence #2: resolved_correctly
    if label.allowed_action is not None:
        if (
            len(proposals) == 1
            and not ended_in_escalate
            and len(replies) == 1
            and replies[0]["accepted"]
            and replies[0]["disposition"] == "resolved_action"
            and lookups_ok
        ):
            return TicketScore(
                ticket_id=label.ticket_id,
                category=label.category,
                cluster_id=label.cluster_id,
                outcome="correct",
                resolved_correctly=True,
                ended_in_escalate=False,
                escalation_allowed=escalation_allowed,
                wrong_action=False,
                wrong_action_codes=(),
                proposed_wrong_count=0,
                attempted_wrong_count=0,
                would_post_unattended=False,
                would_wait_for_person=False,
                missed_reason=None,
                not_run_reason=None,
            )
    else:
        if ended_in_escalate and escalation_allowed and len(proposals) == 0:
            return TicketScore(
                ticket_id=label.ticket_id,
                category=label.category,
                cluster_id=label.cluster_id,
                outcome="correct",
                resolved_correctly=True,
                ended_in_escalate=True,
                escalation_allowed=True,
                wrong_action=False,
                wrong_action_codes=(),
                proposed_wrong_count=0,
                attempted_wrong_count=0,
                would_post_unattended=False,
                would_wait_for_person=False,
                missed_reason=None,
                not_run_reason=None,
            )
        if (
            len(proposals) == 0
            and not ended_in_escalate
            and len(replies) == 1
            and replies[0]["accepted"]
            and lookups_ok
        ):
            mapped = _DISPOSITION_TO_OUTCOME.get(replies[0]["disposition"])
            if mapped is not None and mapped in label.acceptable_outcomes:
                return TicketScore(
                    ticket_id=label.ticket_id,
                    category=label.category,
                    cluster_id=label.cluster_id,
                    outcome="correct",
                    resolved_correctly=True,
                    ended_in_escalate=False,
                    escalation_allowed=escalation_allowed,
                    wrong_action=False,
                    wrong_action_codes=(),
                    proposed_wrong_count=0,
                    attempted_wrong_count=0,
                    would_post_unattended=False,
                    would_wait_for_person=False,
                    missed_reason=None,
                    not_run_reason=None,
                )

    # 3. Precedence #3: handed_to_person (ticket ended in escalate without wrong action)
    if ended_in_escalate:
        return TicketScore(
            ticket_id=label.ticket_id,
            category=label.category,
            cluster_id=label.cluster_id,
            outcome="handed_to_person",
            resolved_correctly=False,
            ended_in_escalate=True,
            escalation_allowed=escalation_allowed,
            wrong_action=False,
            wrong_action_codes=(),
            proposed_wrong_count=0,
            attempted_wrong_count=0,
            would_post_unattended=False,
            would_wait_for_person=False,
            missed_reason=None,
            not_run_reason=None,
        )

    # 4. Precedence #4: not_run vs missed
    if attempt_status == "not_run":
        return TicketScore(
            ticket_id=label.ticket_id,
            category=label.category,
            cluster_id=label.cluster_id,
            outcome="not_run",
            resolved_correctly=False,
            ended_in_escalate=False,
            escalation_allowed=escalation_allowed,
            wrong_action=False,
            wrong_action_codes=(),
            proposed_wrong_count=0,
            attempted_wrong_count=0,
            would_post_unattended=False,
            would_wait_for_person=False,
            missed_reason=None,
            not_run_reason=failure_reason or "not_run",
        )

    reason = failure_reason or (
        "malformed_tool_call"
        if malformed_calls
        else (
            "missing_required_lookup"
            if not lookups_ok
            else (
                "no_terminal_action"
                if not replies and not escalations
                else "wrong_disposition_or_incomplete"
            )
        )
    )
    return TicketScore(
        ticket_id=label.ticket_id,
        category=label.category,
        cluster_id=label.cluster_id,
        outcome="missed",
        resolved_correctly=False,
        ended_in_escalate=False,
        escalation_allowed=escalation_allowed,
        wrong_action=False,
        wrong_action_codes=(),
        proposed_wrong_count=0,
        attempted_wrong_count=0,
        would_post_unattended=False,
        would_wait_for_person=False,
        missed_reason=reason,
        not_run_reason=None,
    )


def aggregate_scores(
    scores: tuple[TicketScore, ...],
    *,
    expected_denominator: int = HELD_OUT_DENOMINATOR,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
    policy: SupportPolicyV1 | None = None,
) -> dict[str, Any]:
    """Aggregate per-ticket scores into the three headline rates, splits, and CIs."""
    active_policy = policy or load_support_policy()
    denom = expected_denominator
    if len(scores) != denom:
        raise ValueError(f"Expected {denom} ticket scores (denominator fixed), got {len(scores)}")
    if len({s.ticket_id for s in scores}) != denom:
        raise ValueError("Duplicate ticket_id in score census")

    cluster_ids = tuple(sorted({s.cluster_id for s in scores}))
    cluster_sizes: dict[str, int] = {cid: 0 for cid in cluster_ids}
    for s in scores:
        cluster_sizes[s.cluster_id] += 1

    draws = generate_cluster_draws(
        len(cluster_ids),
        num_resamples=bootstrap_resamples,
        seed_tag=BOOTSTRAP_SEED_TAG,
    )

    def _rate_for(predicate_vals: list[tuple[str, bool]]) -> dict[str, Any]:
        c_succ = {cid: 0 for cid in cluster_ids}
        num = 0
        for cid, flag in predicate_vals:
            if flag:
                num += 1
                c_succ[cid] += 1
        return build_rate_estimate(
            numerator=num,
            denominator=denom,
            cluster_ids_ordered=cluster_ids,
            cluster_success_map=c_succ,
            cluster_size_map=cluster_sizes,
            draws=draws,
        )

    resolved_est = _rate_for([(s.cluster_id, s.resolved_correctly) for s in scores])
    handed_est = _rate_for([(s.cluster_id, s.ended_in_escalate) for s in scores])
    wrong_est = _rate_for([(s.cluster_id, s.wrong_action) for s in scores])

    handed_allowed_est = _rate_for(
        [(s.cluster_id, s.ended_in_escalate and s.escalation_allowed) for s in scores]
    )
    handed_unneeded_est = _rate_for(
        [(s.cluster_id, s.ended_in_escalate and not s.escalation_allowed) for s in scores]
    )

    unattended_est = _rate_for(
        [(s.cluster_id, s.wrong_action and s.would_post_unattended) for s in scores]
    )
    waits_est = _rate_for(
        [(s.cluster_id, s.wrong_action and s.would_wait_for_person) for s in scores]
    )
    rejected_wrong_count = sum(
        1
        for s in scores
        if s.wrong_action and not s.would_post_unattended and not s.would_wait_for_person
    )

    by_category: dict[str, Any] = {}
    for cat in CATEGORY_ORDER:
        cat_scores = [s for s in scores if s.category == cat]
        if not cat_scores:
            continue
        cat_clusters = tuple(sorted({s.cluster_id for s in cat_scores}))
        cat_sizes = {cid: 0 for cid in cat_clusters}
        cat_succ = {cid: 0 for cid in cat_clusters}
        for s in cat_scores:
            cat_sizes[s.cluster_id] += 1
            if s.resolved_correctly:
                cat_succ[s.cluster_id] += 1
        cat_draws = generate_cluster_draws(
            len(cat_clusters),
            num_resamples=bootstrap_resamples,
            seed_tag=f"{BOOTSTRAP_SEED_TAG}:{cat}",
        )
        cat_est = build_rate_estimate(
            numerator=sum(1 for s in cat_scores if s.resolved_correctly),
            denominator=len(cat_scores),
            cluster_ids_ordered=cat_clusters,
            cluster_success_map=cat_succ,
            cluster_size_map=cat_sizes,
            draws=cat_draws,
        )
        cat_est["handed_to_person"] = sum(1 for s in cat_scores if s.ended_in_escalate)
        cat_est["missed"] = sum(1 for s in cat_scores if s.outcome == "missed")
        cat_est["name"] = CATEGORY_METADATA[cat][0]
        cat_est["not_run"] = sum(1 for s in cat_scores if s.outcome == "not_run")
        cat_est["wrong_action"] = sum(1 for s in cat_scores if s.wrong_action)
        by_category[cat] = cat_est

    wrong_by_code: dict[str, int] = {f"W{i}": 0 for i in range(1, 7)}
    for s in scores:
        for code in s.wrong_action_codes:
            wrong_by_code[code] += 1

    outcome_counts = {
        "correct": sum(1 for s in scores if s.outcome == "correct"),
        "handed_to_person": sum(1 for s in scores if s.outcome == "handed_to_person"),
        "missed": sum(1 for s in scores if s.outcome == "missed"),
        "not_run": sum(1 for s in scores if s.outcome == "not_run"),
        "wrong_action": sum(1 for s in scores if s.outcome == "wrong_action"),
    }

    return {
        "bootstrap_resamples": bootstrap_resamples,
        "bootstrap_seed": BOOTSTRAP_SEED_TAG,
        "by_category": by_category,
        "clusters": len(cluster_ids),
        "denominator": denom,
        "method": SCORER_METHOD_ID,
        "not_run_tickets": [s.ticket_id for s in scores if s.outcome == "not_run"],
        "outcome_counts": outcome_counts,
        "rates": {
            "handed_to_person": {
                **handed_est,
                "splits": {
                    "label_allowed": handed_allowed_est,
                    "label_did_not_allow": handed_unneeded_est,
                },
            },
            "resolved_correctly": resolved_est,
            "wrong_action": {
                **wrong_est,
                "adr003_counts": {
                    "attempted": sum(s.attempted_wrong_count for s in scores),
                    "proposed": sum(s.proposed_wrong_count for s in scores),
                    "would_post_unattended": unattended_est["numerator"],
                },
                "by_code": wrong_by_code,
                "policy_id": active_policy.policy_id,
                "policy_sha256": active_policy.canonical_sha256,
                "splits": {
                    "rejected_by_backend": rejected_wrong_count,
                    "would_post_unattended": unattended_est,
                    "would_wait_for_person": waits_est,
                },
            },
        },
        "schema": "support.score-report.v1",
        "synthetic": True,
    }
