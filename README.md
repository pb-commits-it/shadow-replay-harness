# Shadow replay harness

**Demo · fictional client · synthetic data.**

Before a support agent touches real customer tickets, replay 300 synthetic tickets from **Cotter & Key** (a fictional industrial parts distributor) through three open-weights language models on one 12 GB RTX 5070, score every proposed credit, return, lookup, and escalation against a deterministic reference policy, and publish content-addressed bundles anyone can re-verify offline.

## Status

In development, built in reviewed slices. This first slice (`slice/01-skeleton`) establishes the standalone repository skeleton: the pinned CPython 3.12 / 3.13 toolchain, `uv.lock`, repository guardrails and hooks installed from `field-kit` (`4c93048830f04846f525746f1b6e765e60431bca`), GitHub Actions CI with commit-pinned actions and clean-clone checks, canonical JSON primitives, and architectural decision records D1–D10 in [`docs/adr/`](docs/adr/README.md).

- **Planned for upcoming slices:** the synthetic 400-ticket generator and independent reference labeller (Slice 2), `support.ticket-score.v1` tool-only scorer and negative controls (Slice 3), loopback replay runner and hash-chained journal (Slice 4), content-addressed bundle exporter and `field-kit` method plugin (Slice 5), static Preact/Vite viewer (Slice 6), host safety guard and sizing pilot tooling (Slice 7), and case-study draft (Slice 8).
- **Model results:** **to be measured** on one 12 GB RTX 5070 across `Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, and `Qwen3-14B` once the pre-replay slices land. Nothing is deployed.

## Run the checks

```sh
scripts/setup.sh python
scripts/verify.sh
```

## Architecture decisions (D1–D10)

Detailed records live in [`docs/adr/`](docs/adr/README.md):

- **D1 (`001`):** Loopback-only OpenAI-compatible replay runner, write-once content-addressed attempt records, and an append-only hash-chained journal pausing cleanly at ticket boundaries.
- **D2–D4 (`002`):** Deterministic 400-ticket synthetic generator (`100` development, `300` held-out) from public seed `support-replay-v1` with no language model in v1, dual-checked against an independent reference policy labeller.
- **D5–D6 (`003`):** Tool-only scoring (`support.ticket-score.v1`) over a fixed denominator of `300` with `wrong_action` precedence, Wilson + cluster-bootstrap intervals, and three mandatory negative controls (`always_hand_off`, `always_grant`, `do_nothing`).
- **D7–D8 (`004`):** Pre-registered three-model comparison (`Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, `Qwen3-14B`) under identical prompts, tools, `Q4_K_M` quantization, and `temperature = 0` decoding, paired cluster-bootstrap intervals, dev-only sizing pilot, and host safety guards.
- **D9 (`005`):** Content-addressed bundles organized by role subdirectory and re-derived end to end by `field-kit` via the `fieldkit.recorded_methods` entry-point plugin.
- **D10 (`006`):** Static TypeScript, Preact, and Vite replay viewer consuming `@field-kit/design`, rendering untrusted text strictly as text nodes, checking raw body SHA-256 digests in the browser, and marking every unmeasured slot `to be measured`.

## Repository guardrails

`.githooks/`, `scripts/guardrails.py`, `python/fieldkit/` support modules, and `.github/workflows/` are installed from `field-kit` commit `4c93048830f04846f525746f1b6e765e60431bca` and checked against pinned SHA-256 digests in `src/shadow_replay/kit_pin.py`. Local hooks and CI run the same commit-history, attribution, binary-manifest, and secret checks on every pull request.

## Licence

The code is MIT-licensed (`LICENSE`). Third-party files vendored into later slices keep their own licences alongside them.
