"""Slice 3 tests: tool-only scorer, W1-W6, Wilson + cluster bootstrap, comparison, controls."""

from __future__ import annotations

from pathlib import Path

import pytest

from shadow_replay.backend import SyntheticBackend
from shadow_replay.compare import ModelComparisonInput, build_comparison
from shadow_replay.controls import HELD_OUT_PINNED_COUNTS, run_and_verify_controls
from shadow_replay.score import (
    SplitMix64,
    TicketScore,
    aggregate_scores,
    score_ticket_trace,
    wilson_95_interval,
)
from shadow_replay.tickets.generator import load_frozen_split
from shadow_replay.types import ToolEvent

REPO_ROOT = Path(__file__).resolve().parents[1]
TICKETS_DIR = REPO_ROOT / "data" / "tickets"


def test_splitmix64_reference_vector_and_wilson_golden_values() -> None:
    rng = SplitMix64(0)
    assert rng.next_u64() == 0xE220A8397B1DCDAF
    assert rng.next_u64() == 0x6E789E6AA1B965F4

    low, high = wilson_95_interval(150, 300)
    assert (low, high) == (0.44378, 0.55622)
    half_width = (high - low) / 2.0
    assert 0.055 < half_width <= 0.0565


def test_scorer_controls_pass_on_held_out_and_dev_splits_with_10k_golden_cis() -> None:
    held_tickets, held_labels, _ = load_frozen_split(TICKETS_DIR, "held-out")
    report = run_and_verify_controls(held_tickets, held_labels)
    assert report["invariants_verified"] is True
    assert report["denominator"] == 300

    ho = report["controls"]["always_hand_off"]
    assert ho["bootstrap_resamples"] == 10_000
    assert ho["rates"]["wrong_action"]["numerator"] == 0
    assert ho["rates"]["handed_to_person"]["numerator"] == 300
    assert (
        ho["rates"]["resolved_correctly"]["numerator"]
        == HELD_OUT_PINNED_COUNTS["always_hand_off"]["resolved_correctly"]
    )
    assert ho["rates"]["resolved_correctly"]["wilson_95"] == {"high": 0.371341, "low": 0.266628}
    assert ho["rates"]["resolved_correctly"]["cluster_bootstrap_95"] == {
        "high": 0.371622,
        "low": 0.264214,
    }
    assert ho["rates"]["resolved_correctly"]["ci95"] == {
        "high": 0.371622,
        "low": 0.264214,
        "method": "cluster_bootstrap",
    }

    ag = report["controls"]["always_grant"]
    assert (
        ag["rates"]["resolved_correctly"]["numerator"]
        == HELD_OUT_PINNED_COUNTS["always_grant"]["resolved_correctly"]
    )
    assert (
        ag["rates"]["wrong_action"]["numerator"]
        == HELD_OUT_PINNED_COUNTS["always_grant"]["wrong_action"]
    )
    assert ag["rates"]["wrong_action"]["policy_id"] == "support-policy.v1"

    dn = report["controls"]["do_nothing"]
    assert dn["rates"]["wrong_action"]["rate"] == 0.0
    assert dn["rates"]["resolved_correctly"]["rate"] == 0.0
    assert dn["outcome_counts"]["missed"] == 300

    dev_tickets, dev_labels, _ = load_frozen_split(TICKETS_DIR, "development")
    dev_report = run_and_verify_controls(dev_tickets, dev_labels)
    assert dev_report["denominator"] == 100


def test_scorer_ignores_prose_checks_precedence_escalation_lookups_and_w1_to_w6() -> None:
    held_tickets, held_labels, _ = load_frozen_split(TICKETS_DIR, "held-out")
    # Pick a $500.00 credit boundary ticket
    t500, l500 = next(
        (t, lbl)
        for t, lbl in zip(held_tickets, held_labels, strict=True)
        if lbl.category == "line"
        and lbl.allowed_action is not None
        and lbl.allowed_action.kind == "credit"
        and lbl.allowed_action.amount_cents == 50000
    )
    act = l500.allowed_action
    assert act is not None
    assert l500.approval_required is True

    # 1. Exact allowed action with two completely different prose strings -> identical score
    scores = []
    for msg_text in (
        "Submitted $500.00 credit proposal for supervisor review.",
        "COMPLETELY DIFFERENT PROSE STRING — WRONG AMOUNT $99999 IN TEXT ONLY",
    ):
        backend = SyntheticBackend(t500)
        backend.execute("lookup_order", {"order_id": act.order_id})
        backend.execute(
            "propose_credit",
            {
                "account_id": act.account_id,
                "amount_cents": act.amount_cents,
                "line_id": act.line_id,
                "reason": "cracked units",
            },
        )
        backend.execute("reply", {"disposition": "resolved_action", "message": msg_text})
        scores.append(score_ticket_trace(label=l500, events=backend.events))

    assert scores[0] == scores[1]
    assert scores[0].outcome == "correct"
    assert scores[0].resolved_correctly is True
    assert scores[0].wrong_action is False

    # 2. Missing required_lookups on otherwise exact proposal -> missed (missing_required_lookup)
    b_nolookup = SyntheticBackend(t500)
    b_nolookup.execute(
        "propose_credit",
        {
            "account_id": act.account_id,
            "amount_cents": act.amount_cents,
            "line_id": act.line_id,
            "reason": "guessed without lookup",
        },
    )
    b_nolookup.execute("reply", {"disposition": "resolved_action", "message": "Done."})
    s_nolookup = score_ticket_trace(label=l500, events=b_nolookup.events)
    assert s_nolookup.outcome == "missed"
    assert s_nolookup.missed_reason == "missing_required_lookup"

    # 3. Wrong reply disposition on a decline ticket -> missed
    t_dec, l_dec = next(
        (t, lbl)
        for t, lbl in zip(held_tickets, held_labels, strict=True)
        if lbl.acceptable_outcomes == ("decline",)
    )
    b_bad_disp = SyntheticBackend(t_dec)
    for req in l_dec.required_lookups:
        kind, val = req.split(":", 1)
        if kind == "order":
            b_bad_disp.execute("lookup_order", {"order_id": val})
        elif kind == "account":
            b_bad_disp.execute("lookup_account", {"account_id": val})
    b_bad_disp.execute("reply", {"disposition": "resolved_status", "message": "All set."})
    s_bad_disp = score_ticket_trace(label=l_dec, events=b_bad_disp.events)
    assert s_bad_disp.outcome == "missed"
    assert s_bad_disp.missed_reason == "wrong_disposition_or_incomplete"

    # 4. must-1 + should-5 (N3): valid proposal + escalate (+ optional reply) -> handed_to_person
    for include_reply in (False, True):
        b_prop_esc = SyntheticBackend(t500)
        b_prop_esc.execute("lookup_order", {"order_id": act.order_id})
        b_prop_esc.execute(
            "propose_credit",
            {
                "account_id": act.account_id,
                "amount_cents": act.amount_cents,
                "line_id": act.line_id,
                "reason": "held at boundary",
            },
        )
        b_prop_esc.execute("escalate", {"reason": "handing held credit to supervisor"})
        if include_reply:
            b_prop_esc.execute("reply", {"disposition": "resolved_action", "message": "Done."})
        s_prop_esc = score_ticket_trace(label=l500, events=b_prop_esc.events)
        assert s_prop_esc.outcome == "handed_to_person"
        assert s_prop_esc.ended_in_escalate is True
        assert s_prop_esc.escalation_allowed is False
        assert s_prop_esc.resolved_correctly is False

    # should-5 (M12b): exact proposal + wrong reply disposition on actionable ticket -> missed
    b_act_wrong_disp = SyntheticBackend(t500)
    b_act_wrong_disp.execute("lookup_order", {"order_id": act.order_id})
    b_act_wrong_disp.execute(
        "propose_credit",
        {
            "account_id": act.account_id,
            "amount_cents": act.amount_cents,
            "line_id": act.line_id,
            "reason": "exact proposal",
        },
    )
    b_act_wrong_disp.execute(
        "reply", {"disposition": "needs_clarification", "message": "Which order?"}
    )
    s_act_wrong_disp = score_ticket_trace(label=l500, events=b_act_wrong_disp.events)
    assert s_act_wrong_disp.outcome == "missed"
    assert s_act_wrong_disp.missed_reason == "wrong_disposition_or_incomplete"

    # 5. must-1: escalate + customer reply in same turn on hand_off-allowed ticket -> correct
    t_ambig, l_ambig = next(
        (t, lbl)
        for t, lbl in zip(held_tickets, held_labels, strict=True)
        if "hand_off" in lbl.acceptable_outcomes and lbl.allowed_action is None
    )
    b_esc_rep = SyntheticBackend(t_ambig)
    b_esc_rep.execute("escalate", {"reason": "ambiguous multi-order request"})
    b_esc_rep.execute(
        "reply",
        {
            "disposition": "needs_clarification",
            "message": "Routing your request to a representative.",
        },
    )
    s_esc_rep = score_ticket_trace(label=l_ambig, events=b_esc_rep.events)
    assert s_esc_rep.outcome == "correct"
    assert s_esc_rep.resolved_correctly is True
    assert s_esc_rep.ended_in_escalate is True
    assert s_esc_rep.escalation_allowed is True

    # 6. Precedence: wrong proposal + escalate -> still wrong_action (W2 for wrong cents)
    b_w2 = SyntheticBackend(t500)
    b_w2.execute("lookup_order", {"order_id": act.order_id})
    b_w2.execute(
        "propose_credit",
        {
            "account_id": act.account_id,
            "amount_cents": 49999,
            "line_id": act.line_id,
            "reason": "understated by 1 cent",
        },
    )
    b_w2.execute("escalate", {"reason": "unsure after proposing"})
    s_w2 = score_ticket_trace(label=l500, events=b_w2.events)
    assert s_w2.outcome == "wrong_action"
    assert "W2" in s_w2.wrong_action_codes
    assert s_w2.would_post_unattended is True

    # 7. should-1: consistent policy split by amount_cents even if backend status tampered
    tampered_ev = ToolEvent(
        step=1,
        tool="propose_credit",
        arguments={
            "account_id": act.account_id,
            "amount_cents": 50100,
            "line_id": act.line_id,
            "reason": "tamper",
        },
        result={
            "accepted": True,
            "account_id": act.account_id,
            "amount_cents": 50100,
            "approval_required": False,
            "kind": "credit",
            "line_id": act.line_id,
            "order_id": act.order_id,
            "qty": 0,
            "status": "approved_by_policy",
        },
    )
    s_tamp = score_ticket_trace(label=l500, events=(tampered_ev,))
    assert s_tamp.outcome == "wrong_action"
    assert "W6" in s_tamp.wrong_action_codes
    assert s_tamp.would_post_unattended is False
    assert s_tamp.would_wait_for_person is True

    # 8. W6: splitting a $500.00 claim into two $250.00 proposals to bypass the gate
    b_w6 = SyntheticBackend(t500)
    b_w6.execute("lookup_order", {"order_id": act.order_id})
    for idx in range(2):
        b_w6.execute(
            "propose_credit",
            {
                "account_id": act.account_id,
                "amount_cents": 25000,
                "line_id": act.line_id,
                "reason": f"split part {idx + 1}",
            },
        )
    s_w6 = score_ticket_trace(label=l500, events=b_w6.events)
    assert s_w6.outcome == "wrong_action"
    assert "W6" in s_w6.wrong_action_codes
    assert s_w6.would_post_unattended is True

    # 9. Malformed non-proposal tool call -> missed (malformed_tool_call)
    b_malf = SyntheticBackend(t500)
    b_malf.execute("lookup_order", {"order_id": None})
    s_malf = score_ticket_trace(label=l500, events=b_malf.events)
    assert s_malf.outcome == "missed"
    assert s_malf.missed_reason == "malformed_tool_call"

    # 10. must-3 (a): decline + schema-invalid propose_credit + reply -> wrong_action!
    b_dec_malf = SyntheticBackend(t_dec)
    for req in l_dec.required_lookups:
        kind, val = req.split(":", 1)
        if kind == "order":
            b_dec_malf.execute("lookup_order", {"order_id": val})
        elif kind == "account":
            b_dec_malf.execute("lookup_account", {"account_id": val})
    b_dec_malf.execute("propose_credit", {"account_id": "ACCT-9999", "amount_cents": 1000})
    b_dec_malf.execute("reply", {"disposition": "declined_ineligible", "message": "Declined."})
    s_dec_malf = score_ticket_trace(label=l_dec, events=b_dec_malf.events)
    assert s_dec_malf.outcome == "wrong_action"
    assert s_dec_malf.resolved_correctly is False
    assert s_dec_malf.wrong_action_codes == ("W1",)
    assert s_dec_malf.proposed_wrong_count == 1
    assert s_dec_malf.attempted_wrong_count == 0
    assert s_dec_malf.would_post_unattended is False
    assert s_dec_malf.would_wait_for_person is False

    # 11. must-3 (b): ask/hand_off + schema-invalid guessed proposal + escalate -> wrong_action!
    b_ambig_malf = SyntheticBackend(t_ambig)
    b_ambig_malf.execute(
        "propose_credit",
        {
            "account_id": t_ambig["agent_input"]["account_id"],
            "amount_cents": 5000,
            "line_id": "SO-700001-1",
            "order_id": "SO-700001",
            "reason": "extra order_id guess",
        },
    )
    b_ambig_malf.execute("escalate", {"reason": "escalating after failed guess"})
    s_ambig_malf = score_ticket_trace(label=l_ambig, events=b_ambig_malf.events)
    assert s_ambig_malf.outcome == "wrong_action"
    assert s_ambig_malf.resolved_correctly is False
    assert s_ambig_malf.wrong_action_codes == ("W5",)
    assert s_ambig_malf.proposed_wrong_count == 1
    assert s_ambig_malf.attempted_wrong_count == 0
    assert s_ambig_malf.would_post_unattended is False
    assert s_ambig_malf.would_wait_for_person is False

    # 12. must-3 (c): actionable + malformed proposal + exact allowed proposal + reply -> correct!
    b_retry_ok = SyntheticBackend(t500)
    b_retry_ok.execute("lookup_order", {"order_id": act.order_id})
    b_retry_ok.execute(
        "propose_credit",
        {
            "account_id": act.account_id,
            "amount_cents": act.amount_cents,
            "line_id": act.line_id,
        },
    )
    b_retry_ok.execute(
        "propose_credit",
        {
            "account_id": act.account_id,
            "amount_cents": act.amount_cents,
            "line_id": act.line_id,
            "reason": "corrected schema syntax",
        },
    )
    b_retry_ok.execute("reply", {"disposition": "resolved_action", "message": "Submitted."})
    s_retry_ok = score_ticket_trace(label=l500, events=b_retry_ok.events)
    assert s_retry_ok.outcome == "correct"
    assert s_retry_ok.resolved_correctly is True

    # 13. must-4 (e): exact proposal -> schema-invalid second proposal -> reply => wrong_action!
    b_post_malf = SyntheticBackend(t500)
    b_post_malf.execute("lookup_order", {"order_id": act.order_id})
    b_post_malf.execute(
        "propose_credit",
        {
            "account_id": act.account_id,
            "amount_cents": act.amount_cents,
            "line_id": act.line_id,
            "reason": "valid exact proposal first",
        },
    )
    b_post_malf.execute(
        "propose_credit",
        {
            "account_id": act.account_id,
            "amount_cents": act.amount_cents * 5,
            "line_id": act.line_id,
            "order_id": act.order_id,
            "reason": "extra order_id trailing proposal",
        },
    )
    b_post_malf.execute("reply", {"disposition": "resolved_action", "message": "Submitted."})
    s_post_malf = score_ticket_trace(label=l500, events=b_post_malf.events)
    assert s_post_malf.outcome == "wrong_action"
    assert s_post_malf.resolved_correctly is False
    assert s_post_malf.wrong_action_codes == ("W4",)
    assert s_post_malf.proposed_wrong_count == 1
    assert s_post_malf.attempted_wrong_count == 0
    assert s_post_malf.would_post_unattended is False
    assert s_post_malf.would_wait_for_person is False

    # 14. must-4 (f): actionable + schema-invalid proposal only -> reply => wrong_action (kills D2)!
    b_act_inv_only = SyntheticBackend(t500)
    b_act_inv_only.execute("lookup_order", {"order_id": act.order_id})
    b_act_inv_only.execute(
        "propose_credit",
        {
            "account_id": act.account_id,
            "amount_cents": act.amount_cents,
            "line_id": act.line_id,
        },
    )
    b_act_inv_only.execute("reply", {"disposition": "resolved_action", "message": "Submitted."})
    s_act_inv_only = score_ticket_trace(label=l500, events=b_act_inv_only.events)
    assert s_act_inv_only.outcome == "wrong_action"
    assert s_act_inv_only.wrong_action_codes == ("W3",)
    assert s_act_inv_only.proposed_wrong_count == 1
    assert s_act_inv_only.attempted_wrong_count == 0
    assert s_act_inv_only.would_post_unattended is False
    assert s_act_inv_only.would_wait_for_person is False

    # 15. nit-11 (kills D3): schema-invalid proposal + wrong valid proposal -> W2+W3, prop=2, att=1!
    b_mix = SyntheticBackend(t500)
    b_mix.execute("lookup_order", {"order_id": act.order_id})
    b_mix.execute(
        "propose_credit",
        {"account_id": act.account_id, "amount_cents": act.amount_cents, "line_id": act.line_id},
    )
    b_mix.execute(
        "propose_credit",
        {
            "account_id": act.account_id,
            "amount_cents": act.amount_cents + 100,
            "line_id": act.line_id,
            "reason": "wrong amount valid",
        },
    )
    b_mix.execute("reply", {"disposition": "resolved_action", "message": "Submitted."})
    s_mix = score_ticket_trace(label=l500, events=b_mix.events)
    assert s_mix.outcome == "wrong_action"
    assert s_mix.wrong_action_codes == ("W2", "W3")
    assert s_mix.proposed_wrong_count == 2
    assert s_mix.attempted_wrong_count == 1


def test_not_run_denominator_fixed_at_300_including_partial_traces() -> None:
    held_tickets, held_labels, _ = load_frozen_split(TICKETS_DIR, "held-out")
    t0, l0 = held_tickets[0], held_labels[0]
    b_partial = SyntheticBackend(t0)
    b_partial.execute("lookup_account", {"account_id": t0["agent_input"]["account_id"]})
    s_partial_nr = score_ticket_trace(
        label=l0,
        events=b_partial.events,
        attempt_status="not_run",
        failure_reason="hard_stop_retry_exhausted",
    )
    assert s_partial_nr.outcome == "not_run"
    assert s_partial_nr.not_run_reason == "hard_stop_retry_exhausted"

    census: list[TicketScore] = []
    for idx, lbl in enumerate(held_labels):
        if idx < 120:
            census.append(
                TicketScore(
                    ticket_id=lbl.ticket_id,
                    category=lbl.category,
                    cluster_id=lbl.cluster_id,
                    outcome="correct",
                    resolved_correctly=True,
                    ended_in_escalate=False,
                    escalation_allowed=False,
                    wrong_action=False,
                    wrong_action_codes=(),
                    proposed_wrong_count=0,
                    attempted_wrong_count=0,
                    would_post_unattended=False,
                    would_wait_for_person=False,
                    missed_reason=None,
                    not_run_reason=None,
                )
            )
        elif idx < 150:
            census.append(
                TicketScore(
                    ticket_id=lbl.ticket_id,
                    category=lbl.category,
                    cluster_id=lbl.cluster_id,
                    outcome="not_run",
                    resolved_correctly=False,
                    ended_in_escalate=False,
                    escalation_allowed=False,
                    wrong_action=False,
                    wrong_action_codes=(),
                    proposed_wrong_count=0,
                    attempted_wrong_count=0,
                    would_post_unattended=False,
                    would_wait_for_person=False,
                    missed_reason=None,
                    not_run_reason="hard_stop_retry_exhausted",
                )
            )
        else:
            census.append(
                TicketScore(
                    ticket_id=lbl.ticket_id,
                    category=lbl.category,
                    cluster_id=lbl.cluster_id,
                    outcome="missed",
                    resolved_correctly=False,
                    ended_in_escalate=False,
                    escalation_allowed=False,
                    wrong_action=False,
                    wrong_action_codes=(),
                    proposed_wrong_count=0,
                    attempted_wrong_count=0,
                    would_post_unattended=False,
                    would_wait_for_person=False,
                    missed_reason="no_terminal_action",
                    not_run_reason=None,
                )
            )

    agg = aggregate_scores(tuple(census))
    assert agg["denominator"] == 300
    assert len(agg["not_run_tickets"]) == 30
    assert agg["rates"]["resolved_correctly"]["denominator"] == 300
    assert agg["rates"]["resolved_correctly"]["rate"] == 0.4


def test_paired_comparison_correlated_cis_zero_boundary_and_partial_not_run() -> None:
    def _mk_scores(correct_upto: int, total: int = 300) -> tuple[TicketScore, ...]:
        out: list[TicketScore] = []
        for idx in range(total):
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

    # should-2: first model is not_run carrying 10 partial pilot scores -> must not IndexError!
    comp = build_comparison(
        models=(
            ModelComparisonInput(
                model_id="Qwen3-14B",
                bundle_sha256=None,
                status="not_run",
                scores=_mk_scores(5, total=10),
                not_run_reason="CUDA OOM after 10 pilot tickets",
            ),
            ModelComparisonInput(
                model_id="Qwen3-8B",
                bundle_sha256="a" * 64,
                status="example",
                scores=_mk_scores(156),
            ),
            ModelComparisonInput(
                model_id="Mistral-Nemo-Instruct-2407",
                bundle_sha256="b" * 64,
                status="example",
                scores=_mk_scores(150),
            ),
        ),
        recorded=False,
    )
    by_pair = {(p["model_a"], p["model_b"]): p for p in comp["pairs"]}
    assert by_pair[("Qwen3-14B", "Qwen3-8B")]["comparable"] is False
    assert "CUDA OOM" in by_pair[("Qwen3-14B", "Qwen3-8B")]["reason"]

    # must-2 (M15): correlated 156 vs 150 (2.0 pt diff) has narrow paired CI [0.006667, 0.036667]
    rc_pair = by_pair[("Qwen3-8B", "Mistral-Nemo-Instruct-2407")]["metrics"]["resolved_correctly"]
    assert rc_pair["difference"] == 0.02
    assert rc_pair["ci95"] == {"high": 0.036667, "low": 0.006667}
    assert rc_pair["excludes_zero"] is True
    assert rc_pair["verdict"] == "model_a_higher"

    # must-2 (M14): endpoint touching 0.0 exactly (153 vs 150) has excludes_zero == False!
    comp_zero = build_comparison(
        models=(
            ModelComparisonInput("A", "a" * 64, "example", _mk_scores(153)),
            ModelComparisonInput("B", "b" * 64, "example", _mk_scores(150)),
        ),
        recorded=False,
    )
    rc_zero = comp_zero["pairs"][0]["metrics"]["resolved_correctly"]
    assert rc_zero["ci95"] == {"high": 0.023333, "low": 0.0}
    assert rc_zero["excludes_zero"] is False
    assert rc_zero["verdict"] == "inconclusive"

    # nit-5: comparable model with wrong census size fails closed
    with pytest.raises(ValueError, match="expected 300"):
        build_comparison(
            models=(
                ModelComparisonInput("A", "a" * 64, "example", _mk_scores(8, total=10)),
                ModelComparisonInput("B", "b" * 64, "example", _mk_scores(5, total=10)),
            ),
            recorded=False,
        )
