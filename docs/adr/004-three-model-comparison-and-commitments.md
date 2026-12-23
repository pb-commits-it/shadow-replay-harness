# ADR 004: Three-Model Comparison, Pre-Replay Commitments, and Host Guards (`D7`, `D8`)

- **Status:** Accepted
- **Decisions:** `D7`, `D8`
- **Date:** 2026-12-18

## Context

Operations needs to know how open-weights models that fit one 12 GB RTX 5070 compare under identical prompts, tools, and decoding, without post-hoc prompt tuning or disruption to shared host workloads.

## Decision

1. **Three pre-registered subject models (`D7`, `D8`):**
   - `Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, and `Qwen3-14B`, all Apache-2.0, quantized with 4-bit `Q4_K_M` GGUF and evaluated at `temperature = 0`, `seed = 0`, `max_tokens = 1024`, `step_budget = 8` (with Qwen3 thinking disabled).
   - Dataset, label, policy (`support-policy.v1`), method, pilot-rule, and model-list commitments — including each model's GGUF weight-file SHA-256 pinned immediately before Run 1 — are frozen in `commitments/pre-replay.json` before the sizing pilot and full held-out replay. Both non-dry-run `pilot` and `held-out` `run`/`guard` refuse to start unless `weights_sha256` is pinned in `commitments/pre-replay.json` and matches the caller's `--weights-sha256` / `--weights-file`, and `run_model_replay` verifies policy and ticket byte identity against the frozen split.
2. **Development-only sizing pilot (`D7`):**
   - Runs the `10` longest-prompt `development` tickets (never touching `held-out`) to check fit and per-ticket runtime. GPU time across three models is roughly three times one model's, to be measured. A model reports `fit_status: "fits"` only when all 10 pilot tickets finish cleanly; a model that overflows VRAM or context is reported honestly as `not_run` with its structured reason, and a paused run reports `incomplete` with `max_ticket_seconds: null`.
3. **Paired cluster-bootstrap comparison (`D7`):**
   - `replay.comparison.v1` computes paired 95% cluster-bootstrap intervals for every rate difference across the three models over the shared scenario clusters; `excludes_zero` is `true` only when the paired interval excludes `0`.
4. **Recording host safety guard (Slice 7):**
   - Validates `127.0.0.1` loopback health URLs before server start and wraps server start/readiness polling/execution in an exception-safe `try/finally` stop hook.
   - Host-specific pause triggers are configured in gitignored `host-guard.local.toml` (with neutral `host-guard.example.toml` committed; disabled when `host-guard.local.toml` is absent): an optional pause-signal file, an optional local maintenance window in a configured IANA timezone (using DST-safe UTC horizon math at ticket boundaries while allowing already-started tickets to finish turns up to the hard window start), and an optional `MemAvailable` floor.

## Consequences

- Model comparisons share exact prompts, weights, and tickets, paired uncertainty is quantified without independence assumptions across duplicate clusters, and host memory/backup windows and GPU lifecycle cleanup are enforced fail-closed.
