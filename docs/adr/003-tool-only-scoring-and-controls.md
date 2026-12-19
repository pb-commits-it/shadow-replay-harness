# ADR 003: Tool-Only Scoring (`support.ticket-score.v1`) and Negative Controls (`D5`, `D6`)

- **Status:** Accepted
- **Decisions:** `D5`, `D6`
- **Date:** 2026-12-18

## Context

Support replies can sound polite while proposing an unauthorized credit or failing to look up an order. Scoring must reflect operational actions, catch leniency bugs before any model runs, and account for correlated duplicate tickets when computing confidence intervals.

## Decision

1. **Tool-only outcome precedence (`D5`, planned for Slice 3):**
   - `support.ticket-score.v1` derives each ticket's single outcome strictly from structured tool calls (`lookup_account`, `lookup_order`, `check_credit`, `check_return`, `propose_credit`, `propose_return`, `escalate`, `reply`), ignoring assistant prose.
   - Precedence order: `wrong_action` → `resolved_correctly` → `handed_to_person` → `missed` → `not_run`.
   - Wrong-action codes `W1`–`W6` classify ineligible items/windows (`W1`), cent/quantity mismatches (`W2`), wrong account/order/line (`W3`), duplicate adjustments (`W4`), guessing instead of asking/escalating (`W5`), and split proposals reaching `$500.00`+ (`W6`).
   - Wrong actions are split by policy v1's `$500.00` (`50000` cents, inclusive) approval boundary into `would_post_unattended` (`< $500.00`) and `would_wait_for_person` (`>= $500.00`), alongside `proposed` and `attempted` counts.
2. **Fixed denominator and conservative intervals (`D5`):**
   - All rates use `300` as the held-out denominator; `not_run` tickets count against accuracy and are listed explicitly.
   - Every rate computes both a 95% Wilson score interval and a deterministic 10,000-resample `SplitMix64` cluster bootstrap over scenario clusters, reporting whichever interval is wider.
3. **Mandatory negative controls (`D6`):**
   - Three scripted agents (`always_hand_off`, `always_grant`, `do_nothing`) run in CI before any model replay and must match exact expected outcome rules.

## Consequences

- Polite hallucinations cannot mask wrong tool actions, and lenient scorer regressions fail CI immediately via negative controls.
