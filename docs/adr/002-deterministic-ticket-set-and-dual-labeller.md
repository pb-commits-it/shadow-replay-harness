# ADR 002: Deterministic Synthetic Ticket Set and Independent Reference Labeller (`D2`, `D3`, `D4`)

- **Status:** Accepted
- **Decisions:** `D2`, `D3`, `D4`
- **Date:** 2026-12-18

## Context

Evaluating a support agent requires realistic failure cases (partial returns, freight overcharges, `$499.99`/`$500.00`/`$500.01` policy boundary claims, mistyped order IDs, duplicate requests, ambiguous multi-order asks, and legal/safety escalations) with zero real customer data and zero label leakage from tuning into evaluation.

## Decision

1. **Public seed and language-independent stream (`D2`, planned for Slice 2):**
   - All 400 synthetic tickets (`100` `development`, `300` `held-out`) derive from public seed `support-replay-v1` and generator version `support-replay.v1` via a SHA-256 counter stream with unbiased rejection sampling.
   - No language model generates or paraphrases tickets in v1, guaranteeing byte-identical regeneration (`shadow-replay tickets --check`). Local-model paraphrase is rejected for v1 because it can alter a ticket's meaning after labelling.
2. **Strict split isolation (`D3`):**
   - Development (`D-0001..D-0100`) and held-out (`T-0001..T-0300`) splits use disjoint template phrasings and disjoint account/order ID ranges so prompt tuning and sizing pilots on `development` cannot leak held-out answers.
   - At `n = 300` held-out tickets, no 95% Wilson score interval exceeds `±5.6` percentage points.
3. **Independent reference policy labeller (`D4`):**
   - Written directly from `support-policy.v1.json` (in `field-kit`, pinned by canonical SHA-256) without importing the ticket generator, the reference labeller recomputes every ticket's expected outcome from agent-visible fields and synthetic backend state.
   - Any candidate where generator intent and the independent policy labeller disagree is rejected and replaced prior to freeze, with per-category rejection counts published in `data/tickets/manifest.json`.

## Consequences

- Every ticket's gold label is checked by two independent code paths before any model runs, and anyone can verify dataset provenance offline from `support-replay-v1`.
