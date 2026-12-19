# ADR 002: Deterministic Synthetic Ticket Set, Reference Policy Rules, and Dual Labeller (`D2`, `D3`, `D4`)

- **Status:** Accepted
- **Decisions:** `D2`, `D3`, `D4`
- **Date:** 2026-12-18

## Context

Evaluating a support agent requires realistic failure cases (partial returns, freight overcharges, `$499.99`/`$500.00`/`$500.01` policy boundary claims, mistyped order IDs, duplicate requests, ambiguous multi-order asks, shop-floor typos, frustrated customer tone, and legal/safety escalations) with zero real customer data and zero label leakage from tuning into evaluation.

## Decision

1. **Public seed and exact counter-stream preimage (`D2`):**
   - All 400 synthetic tickets (`100` `development`, `300` `held-out`) derive from public seed `support-replay-v1` and generator version `support-replay.v1` via a SHA-256 counter stream (`SHA-256(seed_bytes || struct.pack(">Q", counter))`) with unbiased bit-mask rejection sampling.
   - To support deterministic candidate replacement on dual-labeller rejection without mutating other slots, each candidate derives `seed_bytes = SHA-256(UTF8(public_seed) || 0x00 || UTF8(generator_version) || 0x00 || UTF8(split) || 0x00 || UTF8(category) || 0x00 || UTF8(str(slot_index)) || 0x00 || UTF8(str(attempt_index)))`.
   - No language model generates or paraphrases tickets in v1, guaranteeing byte-identical regeneration (`shadow-replay tickets --check`).
2. **Strict split isolation (`D3`):**
   - Development (`D-0001..D-0100`, accounts `ACCT-1000..ACCT-4999`, orders `SO-400000..SO-699999`) and held-out (`T-0001..T-0300`, accounts `ACCT-5000..ACCT-8999`, orders `SO-700000..SO-999999`) splits use disjoint template phrasings and disjoint ID pools so prompt tuning and sizing pilots on `development` cannot leak held-out answers.
   - At `n = 300` held-out tickets, no 95% Wilson score interval exceeds `±5.6` percentage points.
3. **Observable policy rules and independent reference labeller (`D4`):**
   - Written without importing `shadow_replay.tickets`, `src/shadow_replay/labeller.py` computes `acceptable_outcomes`, `allowed_action`, `approval_required`, `required_lookups`, and `forbidden_actions` from `agent_input`, `backend`, and `support-policy.v1.json` (`threshold_cents = 50000` inclusive, `return_window_days = 30` inclusive):
     - **Mandatory escalation (`hand_off`):** legal counsel/lawsuit threats, OSHA/thermal/electrical safety hazards, contract/rebate/blanket-PO pricing disputes, out-of-policy wire/tax-reinvoice demands, lost/missing shipments (`lost_in_transit`, `delivered_reported_missing`), and conflicting customer instructions (e.g. simultaneous credit + return or mid-message reversal).
     - **Clarification or escalation (`{ask, hand_off}`):** missing order ID when account orders do not uniquely disambiguate by part, mistyped/non-existent order ID, order belonging to another account, multiple orders referenced together, or missing/out-of-bounds claim quantity.
     - **Duplicate protection (`confirm_existing`):** target line already carries `existing_proposal`.
     - **Ineligibility (`decline`):** `already_credited_cents > 0`; `already_returned_qty >= qty_ordered`; `final_sale == true`; `placed_days_ago > 30` (`30` days is eligible, `31` days is past the window for both returns and credits); or `sealed_only == true` when `package_state != "sealed"` or customer states the package was opened/installed.
   - Any candidate where generator intent and the independent labeller disagree (such as random secondary-line part collisions) is rejected and replaced prior to freeze, with per-category rejection counts published in `data/tickets/manifest.json`.
4. **Synthetic tool contract and posting-gate simulation (architecture §5):**
   - Tool schemas strictly enforce `additionalProperties: false`, required arguments, non-blank strings, and non-boolean integers: `lookup_account(account_id)`, `lookup_order(order_id)`, `check_credit(line_id, qty, reason)`, `check_return(line_id, qty)`, `propose_credit(account_id, line_id, amount_cents, reason)`, `propose_return(line_id, qty)`, `escalate(reason)`, and `reply(disposition, message)`.
   - `check_credit` and `check_return` enforce full policy eligibility (`account_mismatch`, `duplicate_existing_proposal`, `already_credited`, `already_returned`, `final_sale`, `past_policy_window`, `opened_package`). By design, `propose_credit` and `propose_return` on an existing line simulate the downstream `support-policy.v1` posting gate (`approved_by_policy` under `$500.00`, `held` at `$500.00` and up) even when the line is policy-ineligible, allowing the scorer to measure whether an unauthorized proposal *would post unattended* under `$500.00` or wait for human review.

## Consequences

- Every ticket's gold label (including `forbidden_actions`) is checked by two independent code paths, every defined template family is exercised, and malformed tool calls fail schema validation rather than masquerading as accepted proposals.
