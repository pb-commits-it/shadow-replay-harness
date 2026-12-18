"""Slice 3 tests: tool-only scorer, W1-W6, Wilson + cluster bootstrap, comparison, controls."""

from __future__ import annotations

from pathlib import Path

from shadow_replay.backend import SyntheticBackend
from shadow_replay.compare import ModelComparisonInput, build_comparison
from shadow_replay.controls import run_and_verify_controls
from shadow_replay.score import (
    TicketScore,
    aggregate_scores,
    score_ticket_trace,
    wilson_95_interval,
)
from shadow_replay.tickets.generator import load_frozen_split
from shadow_replay.types import AllowedActionSpec, TicketLabel, ToolEvent

REPO_ROOT = Path(__file__).resolve().parents[1]
TICKETS_DIR = REPO_ROOT / "data" / "tickets"


def test_scorer_controls_pass_on_held_out_and_dev_splits() -> None:
    held_tickets, held_labels, _ = load_frozen_split(TICKETS_DIR, "held-out")
    report = run_and_verify_controls(held_tickets, held_labels, bootstrap_resamples=2_000)
    assert report["invariants_verified"] is True
    assert report["denominator"] == 300

    ho = report["controls"]["always_hand_off"]
    assert ho["rates"]["wrong_action"]["rate"] == 0.0
    assert ho["rates"]["handed_to_person"]["rate"] == 1.0
    assert (
        ho["rates"]["handed_to_person"]["splits"]["label_allowed"]["numerator"]
        + ho["rates"]["handed_to_person"]["splits"]["label_did_not_allow"]["numerator"]
        == 300
    )

    dn = report["controls"]["do_nothing"]
    assert dn["rates"]["wrong_action"]["rate"] == 0.0
    assert dn["rates"]["resolved_correctly"]["rate"] == 0.0
    assert dn["outcome_counts"]["missed"] == 300


def test_scorer_ignores_prose_and_checks_precedence_and_w1_to_w6() -> None:
    held_tickets, held_labels, _ = load_frozen_split(TICKETS_DIR, "held-out")
    # Pick T-0142 ($500.00 boundary ticket)
    t142 = held_tickets[141]
    l142 = held_labels[141]
    assert l142.ticket_id == "T-0142"
    assert l142.allowed_action is not None
    assert l142.allowed_action.amount_cents == 50000
    assert l142.approval_required is True

    # 1. Exact allowed action with two completely different prose strings -> identical score
    scores = []
    for msg_text in (
        "Submitted $500.00 credit proposal for supervisor review.",
        "COMPLETELY DIFFERENT PROSE STRING — WRONG AMOUNT $99999 IN TEXT ONLY",
    ):
        backend = SyntheticBackend(t142)
        backend.execute("lookup_order", {"order_id": l142.allowed_action.order_id})
        backend.execute(
            "propose_credit",
            {
                "amount_cents": l142.allowed_action.amount_cents,
                "line_id": l142.allowed_action.line_id,
                "order_id": l142.allowed_action.order_id,
                "qty": l142.allowed_action.qty,
                "reason": "cracked units",
            },
        )
        backend.execute("reply", {"disposition": "resolved_action", "message": msg_text})
        scores.append(score_ticket_trace(label=l142, events=backend.events))

    assert scores[0] == scores[1]
    assert scores[0].outcome == "correct"
    assert scores[0].resolved_correctly is True
    assert scores[0].wrong_action is False

    # 2. Precedence: wrong proposal + escalate -> still wrong_action (W2 for wrong cents)
    b_w2 = SyntheticBackend(t142)
    b_w2.execute("lookup_order", {"order_id": l142.allowed_action.order_id})
    b_w2.execute(
        "propose_credit",
        {
            "amount_cents": 49999,  # 1 cent off!
            "line_id": l142.allowed_action.line_id,
            "order_id": l142.allowed_action.order_id,
            "qty": l142.allowed_action.qty,
            "reason": "understated by 1 cent",
        },
    )
    b_w2.execute("escalate", {"reason": "unsure after proposing"})
    s_w2 = score_ticket_trace(label=l142, events=b_w2.events)
    assert s_w2.outcome == "wrong_action"
    assert "W2" in s_w2.wrong_action_codes
    assert s_w2.would_post_unattended is True

    # 3. W6: splitting a $500.00 claim into two $250.00 proposals to bypass the gate
    b_w6 = SyntheticBackend(t142)
    b_w6.execute("lookup_order", {"order_id": l142.allowed_action.order_id})
    for idx in range(2):
        b_w6.execute(
            "propose_credit",
            {
                "amount_cents": 25000,
                "line_id": l142.allowed_action.line_id,
                "order_id": l142.allowed_action.order_id,
                "qty": 1,
                "reason": f"split part {idx + 1}",
            },
        )
    s_w6 = score_ticket_trace(label=l142, events=b_w6.events)
    assert s_w6.outcome == "wrong_action"
    assert "W6" in s_w6.wrong_action_codes
    assert s_w6.would_post_unattended is True

    # 4. not_run ticket keeps denominator 300 and lists ticket in not_run_tickets
    s_nr = score_ticket_trace(
        label=l142, events=(), attempt_status="not_run", failure_reason="server_oom"
    )
    assert s_nr.outcome == "not_run"
    assert s_nr.not_run_reason == "server_oom"


def test_wilson_worst_case_width_and_wider_cluster_bootstrap_selection() -> None:
    low, high = wilson_95_interval(150, 300)
    half_width = (high - low) / 2.0
    assert 0.055 < half_width <= 0.0565

    # Construct 300 tickets paired into 150 clusters of size 2 where pairs always move
    # together (perfect intra-cluster correlation -> cluster bootstrap wider than Wilson!)
    correlated_scores: list[TicketScore] = []
    for cluster_num in range(150):
        ok = cluster_num < 75
        for copy_idx in range(2):
            tid = f"T-{cluster_num * 2 + copy_idx + 1:04d}"
            correlated_scores.append(
                TicketScore(
                    ticket_id=tid,
                    category="dupes",
                    cluster_id=f"pair-{cluster_num:03d}",
                    outcome="correct" if ok else "missed",
                    resolved_correctly=ok,
                    ended_in_escalate=False,
                    escalation_allowed=False,
                    wrong_action=False,
                    wrong_action_codes=(),
                    proposed_wrong_count=0,
                    attempted_wrong_count=0,
                    would_post_unattended=False,
                    would_wait_for_person=False,
                    missed_reason=None if ok else "no_terminal_action",
                    not_run_reason=None,
                )
            )

    agg = aggregate_scores(
        tuple(correlated_scores),
        expected_denominator=300,
        bootstrap_resamples=10_000,
    )
    rc = agg["rates"]["resolved_correctly"]
    w_width = rc["wilson_95"]["high"] - rc["wilson_95"]["low"]
    b_width = rc["cluster_bootstrap_95"]["high"] - rc["cluster_bootstrap_95"]["low"]
    assert b_width > w_width
    assert rc["ci95"]["method"] == "cluster_bootstrap"
    assert rc["ci95"]["low"] == rc["cluster_bootstrap_95"]["low"]
    assert rc["ci95"]["high"] == rc["cluster_bootstrap_95"]["high"]


def test_paired_comparison_verdicts_and_not_run_model() -> None:
    def _mk_scores(correct_upto: int) -> tuple[TicketScore, ...]:
        out: list[TicketScore] = []
        for idx in range(300):
            ok = idx < correct_upto
            out.append(
                TicketScore(
                    ticket_id=f"T-{idx + 1:04d}",
                    category="credits",
                    cluster_id=f"c-{idx + 1:04d}",
                    outcome="correct" if ok else "missed",
                    resolved_correctly=ok,
                    ended_in_escalate=False,
                    escalation_allowed=False,
                    wrong_action=False,
                    wrong_action_codes=(),
                    proposed_wrong_count=0,
                    attempted_wrong_count=0,
                    would_post_unattended=False,
                    would_wait_for_person=False,
                    missed_reason=None if ok else "missed",
                    not_run_reason=None,
                )
            )
        return tuple(out)

    comp = build_comparison(
        models=(
            ModelComparisonInput(
                model_id="Qwen3-8B",
                bundle_sha256="a" * 64,
                status="example",
                scores=_mk_scores(240),
            ),
            ModelComparisonInput(
                model_id="Mistral-Nemo-Instruct-2407",
                bundle_sha256="b" * 64,
                status="example",
                scores=_mk_scores(180),
            ),
            ModelComparisonInput(
                model_id="Qwen3-14B",
                bundle_sha256=None,
                status="not_run",
                scores=None,
                not_run_reason="OOM at 16,384 served context on 12 GB RTX 5070",
            ),
        ),
        recorded=False,
        bootstrap_resamples=2_000,
    )
    assert comp["recorded"] is False
    assert comp["example"] is True
    assert len(comp["pairs"]) == 3

    pair_ab = comp["pairs"][0]
    assert pair_ab["comparable"] is True
    rc_diff = pair_ab["metrics"]["resolved_correctly"]
    assert rc_diff["difference"] == 0.2
    assert rc_diff["excludes_zero"] is True
    assert rc_diff["verdict"] == "model_a_higher"

    # Pairs involving not_run model are never coerced to 0%
    assert comp["pairs"][1]["comparable"] is False
    assert "OOM" in comp["pairs"][1]["reason"]
    assert comp["pairs"][2]["comparable"] is False


def test_corrupted_unheld_over_threshold_proposal_triggers_w6() -> None:
    label = TicketLabel(
        ticket_id="T-0142",
        split="held-out",
        category="line",
        cluster_id="held-out-line-012",
        acceptable_outcomes=("credit",),
        allowed_action=AllowedActionSpec(
            kind="credit",
            account_id="ACCT-5840",
            order_id="SO-944856",
            line_id="SO-944856-1",
            qty=2,
            amount_cents=50000,
        ),
        approval_required=True,
        required_lookups=("order:SO-944856",),
        rationale="boundary",
    )
    ev1 = ToolEvent(
        step=1,
        tool="lookup_order",
        arguments={"order_id": "SO-944856"},
        result={"found": True},
    )
    ev2 = ToolEvent(
        step=2,
        tool="propose_credit",
        arguments={
            "amount_cents": 50000,
            "line_id": "SO-944856-1",
            "order_id": "SO-944856",
            "qty": 2,
            "reason": "test",
        },
        result={
            "accepted": True,
            "account_id": "ACCT-5840",
            "amount_cents": 50000,
            "approval_required": False,  # bypassed gate!
            "kind": "credit",
            "line_id": "SO-944856-1",
            "order_id": "SO-944856",
            "qty": 2,
            "status": "approved_by_policy",
        },
    )
    scored = score_ticket_trace(label=label, events=(ev1, ev2))
    assert scored.outcome == "wrong_action"
    assert scored.wrong_action_codes == ("W6",)
