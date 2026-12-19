"""Paired 3-model bootstrap comparison (replay.comparison.v1)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from shadow_replay.score import (
    BOOTSTRAP_RESAMPLES,
    HELD_OUT_DENOMINATOR,
    SCORER_METHOD_ID,
    TicketScore,
    generate_cluster_draws,
)

COMPARISON_SEED_TAG = "replay.comparison.v1:paired-cluster-bootstrap:v1"


@dataclass(frozen=True)
class ModelComparisonInput:
    """One model's bundle input or explicit not-run record for comparison."""

    model_id: str
    bundle_sha256: str | None
    status: str  # "recorded" | "example" | "not_run"
    scores: tuple[TicketScore, ...] | None = None
    not_run_reason: str | None = None


def _paired_rate_diff(
    scores_a: tuple[TicketScore, ...],
    scores_b: tuple[TicketScore, ...],
    metric_name: str,
    *,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
) -> dict[str, Any]:
    if len(scores_a) != len(scores_b):
        raise ValueError("Paired comparison requires identical ticket counts")

    by_id_a = {s.ticket_id: s for s in scores_a}
    by_id_b = {s.ticket_id: s for s in scores_b}
    if len(by_id_a) != len(scores_a) or len(by_id_b) != len(scores_b):
        raise ValueError("Duplicate ticket_id in comparison input")
    if set(by_id_a) != set(by_id_b):
        raise ValueError("Paired comparison requires identical ticket IDs")

    ordered_ids = sorted(by_id_a)

    def _flag(s: TicketScore) -> int:
        if metric_name == "resolved_correctly":
            return int(s.resolved_correctly)
        if metric_name == "handed_to_person":
            return int(s.ended_in_escalate)
        if metric_name == "wrong_action":
            return int(s.wrong_action)
        if metric_name == "would_post_unattended":
            return int(s.wrong_action and s.would_post_unattended)
        raise ValueError(f"Unknown comparison metric: {metric_name!r}")

    cluster_ids = tuple(sorted({by_id_a[tid].cluster_id for tid in ordered_ids}))
    c_size = {cid: 0 for cid in cluster_ids}
    c_a = {cid: 0 for cid in cluster_ids}
    c_b = {cid: 0 for cid in cluster_ids}

    for tid in ordered_ids:
        sa = by_id_a[tid]
        sb = by_id_b[tid]
        if sa.cluster_id != sb.cluster_id:
            raise ValueError(f"Cluster mismatch on {tid}")
        cid = sa.cluster_id
        c_size[cid] += 1
        c_a[cid] += _flag(sa)
        c_b[cid] += _flag(sb)

    denom = len(ordered_ids)
    rate_a = sum(c_a.values()) / denom if denom > 0 else 0.0
    rate_b = sum(c_b.values()) / denom if denom > 0 else 0.0
    point_diff = round(rate_a - rate_b, 6)

    arr_size = tuple(c_size[cid] for cid in cluster_ids)
    arr_diff = tuple(c_a[cid] - c_b[cid] for cid in cluster_ids)
    num_c = len(cluster_ids)
    draws = generate_cluster_draws(
        num_c,
        num_resamples=bootstrap_resamples,
        seed_tag=COMPARISON_SEED_TAG,
    )
    extra_sizes = tuple((i, sz - 1) for i, sz in enumerate(arr_size) if sz != 1)
    mul = int.__mul__

    deltas: list[float] = []
    if not any(arr_diff):
        deltas = [0.0] * len(draws)
    else:
        for counts in draws:
            sum_diff = sum(map(mul, counts, arr_diff))
            sum_n = num_c + sum(counts[i] * ex for i, ex in extra_sizes) if extra_sizes else num_c
            deltas.append(sum_diff / sum_n if sum_n > 0 else 0.0)

    deltas.sort()
    n = len(deltas)
    low_idx = int(0.025 * n) - 1
    high_idx = n - 1 - low_idx
    low = round(deltas[max(0, low_idx)], 6) if n > 0 else 0.0
    high = round(deltas[min(n - 1, high_idx)], 6) if n > 0 else 0.0

    excludes_zero = low > 0.0 or high < 0.0
    if low > 0.0:
        verdict = "model_a_higher"
    elif high < 0.0:
        verdict = "model_b_higher"
    else:
        verdict = "inconclusive"

    return {
        "ci95": {"high": high, "low": low},
        "difference": point_diff,
        "excludes_zero": excludes_zero,
        "model_a_rate": round(rate_a, 6),
        "model_b_rate": round(rate_b, 6),
        "verdict": verdict,
    }


def build_comparison(
    models: tuple[ModelComparisonInput, ...],
    *,
    recorded: bool,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
    expected_denominator: int = HELD_OUT_DENOMINATOR,
) -> dict[str, Any]:
    """Build a replay.comparison.v1 artifact across the subject models."""
    if not models:
        raise ValueError("Comparison requires at least one model entry")

    comparable_ids: set[str] | None = None
    model_entries: list[dict[str, Any]] = []
    for m in models:
        is_not_run = m.status == "not_run" or m.scores is None
        if not is_not_run:
            assert m.scores is not None
            if len(m.scores) != expected_denominator:
                raise ValueError(
                    f"Model {m.model_id!r} has {len(m.scores)} scores, "
                    f"expected {expected_denominator}"
                )
            ids = {s.ticket_id for s in m.scores}
            if len(ids) != expected_denominator:
                raise ValueError(f"Duplicate ticket_id in {m.model_id!r} scores")
            if comparable_ids is None:
                comparable_ids = ids
            elif ids != comparable_ids:
                raise ValueError("Comparable models do not cover the identical 300-ticket census")
        model_entries.append(
            {
                "bundle_sha256": m.bundle_sha256,
                "model_id": m.model_id,
                "not_run_reason": m.not_run_reason,
                "status": m.status,
                "ticket_count": (
                    len(m.scores) if (m.scores is not None and m.status != "not_run") else None
                ),
            }
        )

    pairs: list[dict[str, Any]] = []
    for idx_a in range(len(models)):
        for idx_b in range(idx_a + 1, len(models)):
            ma = models[idx_a]
            mb = models[idx_b]
            if (
                ma.scores is None
                or mb.scores is None
                or ma.status == "not_run"
                or mb.status == "not_run"
            ):
                reasons = [
                    f"{x.model_id}: {x.not_run_reason or 'not_run'}"
                    for x in (ma, mb)
                    if x.scores is None or x.status == "not_run"
                ]
                pairs.append(
                    {
                        "comparable": False,
                        "metrics": None,
                        "model_a": ma.model_id,
                        "model_b": mb.model_id,
                        "reason": "; ".join(reasons),
                    }
                )
            else:
                metrics = {
                    metric: _paired_rate_diff(
                        ma.scores,
                        mb.scores,
                        metric,
                        bootstrap_resamples=bootstrap_resamples,
                    )
                    for metric in (
                        "resolved_correctly",
                        "handed_to_person",
                        "wrong_action",
                        "would_post_unattended",
                    )
                }
                pairs.append(
                    {
                        "comparable": True,
                        "metrics": metrics,
                        "model_a": ma.model_id,
                        "model_b": mb.model_id,
                        "reason": None,
                    }
                )

    return {
        "bootstrap_resamples": bootstrap_resamples,
        "bootstrap_seed": COMPARISON_SEED_TAG,
        "denominator": expected_denominator,
        "example": not recorded,
        "fictional_client": "Cotter & Key",
        "method": SCORER_METHOD_ID,
        "models": model_entries,
        "pairs": pairs,
        "recorded": recorded,
        "schema": "replay.comparison.v1",
        "synthetic": True,
    }
