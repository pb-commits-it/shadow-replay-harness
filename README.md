# `shadow-replay-harness`

> **Demo · fictional client · synthetic data.** Cotter & Key is a fictional industrial parts distributor. Every ticket, account, order, dollar amount, and policy record in this repository is synthetic and deterministically generated from public seed `support-replay-v1`.

Before putting a support agent in front of customers, `shadow-replay-harness` replays **300 held-out synthetic support tickets** with known right outcomes across **three open-weights models** (`Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, and `Qwen3-14B`) on **one 12 GB RTX 5070** under policy `support-policy.v1` (`$500.00` inclusive approval ceiling), reporting three headline rates with 95% confidence intervals:

1. **Resolved correctly** — final structured tool outcome matches the dual-checked label with zero wrong actions.
2. **Handed to a person** — ended in `escalate`, split into needed vs unnecessary hand-offs.
3. **Wrong action** — any forbidden credit or return (`W1`–`W6`), split into proposals under `$500.00` (would post unattended) vs `$500.00` and up (waits for a person).

![Architecture diagram](docs/architecture.svg)

## Current status

- **Dataset, dual labeller, scorer controls, pre-registration commitments, walkthrough example bundle, and prerendered static viewer:** built and checked in CI.
- **Model replay on one 12 GB RTX 5070:** **not run yet**. Pre-replay subject bundles in `bundles/` use `field.example-run.v1` (`example: true`), and every model rate in the viewer, [`README.md`](#pre-replay-results-slots), and [`docs/case-study-draft.md`](docs/case-study-draft.md) reads **`to be measured`**.

## Pre-replay results slots

| Model | Fit on one 12 GB RTX 5070 | Resolved correctly (95% CI) | Handed to a person (95% CI) | Wrong action (95% CI) | Would post unattended (`< $500.00`) |
|---|---|---|---|---|---|
| `Qwen3-8B` | `to be measured` | `to be measured` | `to be measured` | `to be measured` | `to be measured` |
| `Mistral-Nemo-Instruct-2407` | `to be measured` | `to be measured` | `to be measured` | `to be measured` | `to be measured` |
| `Qwen3-14B` | `to be measured` | `to be measured` | `to be measured` | `to be measured` | `to be measured` |

## Live vs static surface

| Surface | What runs on the public host |
|---|---|
| **Live** | Nothing. No model server, no API, and no background daemon run on the public host. |
| **Bundles** | Content-addressed `bundles/<manifest-sha256>/` directories (`field.example-run.v1` pre-replay; `field.recorded-run.v1` after the GPU replay on one 12 GB RTX 5070), re-checked offline by `field-kit recorded verify`. |
| **Static viewer** | Prerendered HTML + Preact hydration in `dist/` (`report.html`, `tickets.html`, `trace.html`, `method.html`), checking manifest and raw body SHA-256 digests in the browser. |

## Architecture decisions (`D1`–`D10`)

Full architecture specification in [`docs/architecture.md`](docs/architecture.md) and ADRs in [`docs/adr/`](docs/adr/README.md):

- **D1 (`001`):** Loopback-only (`127.0.0.1`) HTTP SSE replay runner, write-once content-addressed attempt records, and an append-only hash-chained journal pausing cleanly at ticket boundaries.
- **D2–D4 (`002`):** Deterministic 400-ticket synthetic generator (`100` development, `300` held-out) from public seed `support-replay-v1` with no language model in v1, dual-checked against an independent reference policy labeller (`16` held-out and `9` tuning disagreements rejected before freeze).
- **D5–D6 (`003`):** Tool-only scoring (`support.ticket-score.v1`) over a fixed denominator of `300` with `wrong_action` precedence, Wilson 95% + 10,000-resample cluster-bootstrap intervals, and three mandatory negative controls (`always_hand_off`, `always_grant`, `do_nothing`).
- **D7–D8 (`004`):** Pre-registered three-model comparison (`Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, `Qwen3-14B`) under identical prompts, tools, `Q4_K_M` quantization, and `temperature = 0` decoding, with a held-out start gate requiring verified `commitments/pre-replay.json`.
- **D9 (`005`):** Content-addressed bundles organized by role subdirectory and re-derived from raw request/SSE wire bodies by `field-kit recorded verify` via the `fieldkit.recorded_methods` entry-point plugin.
- **D10 (`006`):** Prerendered TypeScript, Preact, and Vite static viewer consuming `@field-kit/design`, rendering untrusted text strictly as text nodes, and marking every unmeasured slot `to be measured`.

## Quick checks (standalone, no GPU or model server needed)

```sh
scripts/setup.sh fullstack
scripts/verify.sh

# Individual checks run by scripts/verify.sh:
uv run --locked shadow-replay tickets --check
uv run --locked shadow-replay label --check
uv run --locked shadow-replay controls --check
uv run --locked shadow-replay commitments --check
uv run --locked shadow-replay verify
uv run --locked field-kit recorded verify bundles/abdbb142a0a642b11e380a667a11d1d732bf5182f68159aadcb8095eae85dddd/manifest.json
uv run --locked shadow-replay compare --check
uv run --locked shadow-replay pilot --dry-run --pilot-dir /tmp/p10-pilot-dryrun
npm run check
```

## Re-running against a loopback model server on one 12 GB RTX 5070

```sh
# 1. Pin GGUF weight SHA-256s in commitments/pre-replay.json and check before Run 1 pilot
uv run --locked shadow-replay commitments --pin-weights Qwen3-8B=<sha256>
uv run --locked shadow-replay commitments --check

# 2. 10-ticket development-split sizing pilot (longest prompts only; never touches held-out)
uv run --locked shadow-replay pilot \
  --endpoint http://127.0.0.1:8080 \
  --model Qwen3-8B \
  --weights-file /path/to/qwen3-8b-q4_k_m.gguf \
  --pilot-dir /path/to/private-pilot-qwen3-8b

# 3. Full 300-ticket held-out replay with pause/resume journal and host safety guard
uv run --locked shadow-replay run \
  --split held-out \
  --endpoint http://127.0.0.1:8080 \
  --model Qwen3-8B \
  --weights-file /path/to/qwen3-8b-q4_k_m.gguf \
  --handback-file /path/to/pause-gpu.signal \
  --max-ticket-seconds 30 \
  --run-dir /path/to/private-run-qwen3-8b

# 4. Allowlist export into bundles/<manifest-sha256>/ and immediate verification
uv run --locked shadow-replay export \
  --run-dir /path/to/private-run-qwen3-8b \
  --recorded \
  --recorded-at 2026-12-18T12:00:00Z
```

## Documentation & licence

- Architecture overview and diagram: [`docs/architecture.md`](docs/architecture.md), [`docs/architecture.svg`](docs/architecture.svg)
- Architecture Decision Records: [`docs/adr/`](docs/adr/README.md)
- Pre-replay case study draft: [`docs/case-study-draft.md`](docs/case-study-draft.md)
- Licence: MIT (`LICENSE`); subset OFL-1.1 fonts in `web/vendor/field-kit-design/fonts/` carry their licences alongside them and are bound in `.field/binaries.json`.
