# ADR 004: Three-Model Comparison, Pre-Replay Commitments, and Host Guards (`D7`, `D8`)

- **Status:** Accepted
- **Decisions:** `D7`, `D8`
- **Date:** 2026-12-18

## Context

Operations needs to know how open-weights models that fit one 12 GB RTX 5070 compare under identical prompts, tools, and decoding, without post-hoc prompt tuning or disruption to shared host workloads.

## Decision

1. **Three pre-registered subject models (`D7`, `D8`, planned for Slices 4–7):**
   - `Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, and `Qwen3-14B`, all Apache-2.0, quantized with 4-bit `Q4_K_M` GGUF and evaluated at `temperature = 0`, `max_tokens = 1024`, `step_budget = 8` (with Qwen3 thinking disabled).
   - Dataset, label, policy (`support-policy.v1`), method, and model-list commitments (including weight-file SHA-256s prior to GPU replay) are frozen in `commitments/pre-replay.json` before the sizing pilot or full replay.
2. **Development-only sizing pilot (`D7`):**
   - Runs the `10` longest-prompt `development` tickets (never touching `held-out`) to check fit and per-ticket runtime. GPU time across three models is roughly three times one model's, to be measured. A model that overflows VRAM or context is reported honestly as `not_run` with its reason.
3. **Paired cluster-bootstrap comparison (`D7`):**
   - `replay.comparison.v1` computes paired 95% cluster-bootstrap intervals for every rate difference across the three models over the shared scenario clusters; `excludes_zero` is `true` only when the paired interval excludes `0`.
4. **Recording host safety guard (Slice 7):**
   - Enforces loopback-only server health checks, pauses before the `02:45–05:20 America/Chicago` backup window when the worst-case ticket duration will not fit, pauses when `MemAvailable < 20 GiB`, and pauses when a card hand-back signal file is present.

## Consequences

- Model comparisons share exact prompts and tickets, paired uncertainty is quantified without independence assumptions across duplicate clusters, and host memory/backup windows are respected cleanly.
