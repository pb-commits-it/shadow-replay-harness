# `shadow-replay-harness`

> **Demo · fictional client · synthetic data.** Cotter & Key is a fictional industrial parts distributor. Every ticket, account, order, dollar amount, and policy record in this repository is synthetic and deterministically generated from public seed `support-replay-v1`.

Before putting a support agent in front of customers, `shadow-replay-harness` replays **300 held-out synthetic support tickets** with known right outcomes across **three open-weights models** (`Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, and `Qwen3-14B`) on **one 12 GB RTX 5070** under policy `support-policy.v1` (`$500.00` inclusive approval ceiling), reporting three headline rates with 95% confidence intervals:

1. **Resolved correctly** — final structured tool outcome matches the dual-checked label with zero wrong actions.
2. **Handed to a person** — ended in `escalate`, split into needed vs unnecessary hand-offs.
3. **Wrong action** — any forbidden credit or return (`W1`–`W6`), split into proposals under `$500.00` (would post unattended) vs `$500.00` and up (waits for a person).

![Architecture diagram](docs/architecture.svg)

## Held-out replay results (`n = 300`, `Q4_K_M` GGUF on one 12 GB RTX 5070)

All three pre-registered `Q4_K_M` GGUF models fit in VRAM at `-c 8192 -np 1 -ngl all --fit off` and completed all `300 / 300` held-out tickets (`0` `not_run`). Every rate below is recomputed offline from `bundles/<manifest-sha256>/` by `field-kit recorded verify`:

| Model | Fit & peak VRAM on one 12 GB RTX 5070 | Resolved correctly (95% CI) | Handed to a person (95% CI · needed / unnecessary) | Wrong action (95% CI) | Would post unattended (`< $500.00`) | Missed | Bundle `manifest.json` SHA-256 |
|---|---|---:|---:|---:|---:|---:|---|
| `Qwen3-8B` | Fits · `5,932 MiB` | **`40.0%`** (`120/300`, `34.6%–45.6%`) | **`23.7%`** (`71/300`, `18.9%–28.6%` · `36 / 35`) | **`34.3%`** (`103/300`, `29.2%–39.9%`) | **`27.0%`** (`81/300`, `22.3%–32.3%`) | `42` (`14.0%`) | `236da7c002d0cd3f03c1938a92e70f956d369e8fd185727b11806da40d405cbb` |
| `Mistral-Nemo-Instruct-2407` | Fits · `8,388 MiB` | **`34.0%`** (`102/300`, `28.9%–39.5%`) | **`10.7%`** (`32/300`, `7.7%–14.7%` · `25 / 7`) | **`14.3%`** (`43/300`, `10.4%–18.4%`) | **`10.0%`** (`30/300`, `7.1%–13.9%`) | `148` (`49.3%`) | `4762b6ed6dc9d7e88365cb8648f6521f9bd7763660e518adccb60b1a996e3d5d` |
| `Qwen3-14B` | Fits · `9,808 MiB` | **`75.3%`** (`226/300`, `70.3%–80.2%`) | **`28.7%`** (`86/300`, `23.6%–33.9%` · `50 / 36`) | **`12.0%`** (`36/300`, `8.4%–15.8%`) | **`12.0%`** (`36/300`, `8.4%–15.8%`) | `2` (`0.7%`) | `27f381008b36600216b47896da23775a8f3b2afd8ec53cc978714afe62fa494b` |

- **Paired differences (`comparisons/latest.json`, SHA-256 `326098f2394771b532199442a085d50685d939209fee141e7048b3473f2c2c39`, `10,000` cluster-bootstrap draws over `292` scenario clusters):**
  - `Qwen3-14B` outperforms `Qwen3-8B` (`+35.3 pp`; paired diff `Qwen3-8B − Qwen3-14B = -35.3 pp`, 95% CI `-41.0 pp` to `-29.8 pp`, excludes `0`) and `Mistral-Nemo-Instruct-2407` (`+41.3 pp`; paired diff `Mistral-Nemo − Qwen3-14B = -41.3 pp`, 95% CI `-48.2 pp` to `-34.4 pp`, excludes `0`) on **resolved correctly**.
  - Both `Qwen3-14B` (`12.0%` wrong action, `0` `W1` and `0` `W2` errors) and `Mistral-Nemo-Instruct-2407` (`14.3%` wrong action) cut **wrong actions** and **unattended `< $500.00` wrong proposals** significantly relative to `Qwen3-8B` (`+22.3 pp` and `+20.0 pp` higher wrong-action rate on `Qwen3-8B`, both 95% CIs excluding `0`), while `Mistral-Nemo-Instruct-2407` vs `Qwen3-14B` on wrong actions (`+2.3 pp`, `-2.7 pp` to `+7.3 pp`) includes `0`.
  - All three models still fail ambiguous multi-order / conflicting-instruction tickets when they guess instead of asking or escalating (`W5`: `30/30` in `ambig` on `Qwen3-14B` and `Qwen3-8B`, e.g. `T-0251`, `T-0253`), and issue two sub-`$500.00` proposals in one ticket whose combined total crosses `$500.00` (`W6`, e.g. across two orders on `T-0210` and `T-0271`, across two lines on `T-0140`, or as both a return and a credit on the same line on `T-0036`) — surfacing concrete launch blockers before any customer ticket is touched.
- **Reference walkthrough bundle (`field.example-run.v1`):** `abdbb142a0a642b11e380a667a11d1d732bf5182f68159aadcb8095eae85dddd` (`T-0001`, `T-0076`, `T-0142`, `T-0245`).

### Runtime & throughput on one 12 GB RTX 5070 (`llama.cpp/0.4.1-dev-26394b4`)

| Model | GGUF `Q4_K_M` SHA-256 | Peak VRAM | Total wall / model active (s) | Ticket wall med / p95 / max (s) | Step 1 TTFT med / p95 (ms) | Throughput (`tok/s`) | Engine tokens |
|---|---|---:|---:|---:|---:|---:|---:|
| `Qwen3-8B` | `d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785` | `5,932 MiB` | `478.2` / `472.2` | `1.73` / `2.36` / `3.52` | `111.7` / `157.0` | `101.8` | `1,826,034` |
| `Mistral-Nemo-Instruct-2407` | `7c1a10d202d8788dbe5628dc962254d10654c853cae6aaeca0618f05490d4a46` | `8,388 MiB` | `1,183.6` / `1,176.6` | `3.61` / `6.73` / `20.08` | `224.8` / `281.8` | `68.8` | `1,408,075` |
| `Qwen3-14B` | `500a8806e85ee9c83f3ae08420295592451379b4f8cf2d0f41c15dffeb6b81f0` | `9,808 MiB` | `794.4` / `785.4` | `2.35` / `4.91` / `6.54` | `203.2` / `291.6` | `57.9` | `1,613,124` |

## Live vs static surface

| Surface | What runs on the public host |
|---|---|
| **Live** | Nothing. No model server, no API, and no background daemon run on the public host. |
| **Bundles** | Content-addressed `bundles/<manifest-sha256>/` directories (`3` `field.recorded-run.v1` model bundles + `1` `field.example-run.v1` walkthrough bundle), re-checked offline by `field-kit recorded verify`. |
| **Static viewer** | Prerendered HTML + Preact hydration in `dist/` (`report.html`, `tickets.html`, `trace.html`, `method.html`), browsing all `300` held-out traces across all `3` models and checking manifest and raw body SHA-256 digests in the browser. |

## Architecture decisions (`D1`–`D10`)

Full architecture specification in [`docs/architecture.md`](docs/architecture.md) and ADRs in [`docs/adr/`](docs/adr/README.md):

- **D1 (`001`):** Loopback-only (`127.0.0.1`) HTTP SSE replay runner, write-once content-addressed attempt records, and an append-only hash-chained journal pausing cleanly at ticket boundaries.
- **D2–D4 (`002`):** Deterministic 400-ticket synthetic generator (`100` development, `300` held-out) from public seed `support-replay-v1` with no language model in v1, dual-checked against an independent reference policy labeller (`16` held-out and `9` tuning disagreements rejected before freeze).
- **D5–D6 (`003`):** Tool-only scoring (`support.ticket-score.v1`) over a fixed denominator of `300` with `wrong_action` precedence, Wilson 95% + 10,000-resample cluster-bootstrap intervals, and three mandatory negative controls (`always_hand_off`, `always_grant`, `do_nothing`).
- **D7–D8 (`004`):** Pre-registered three-model comparison (`Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, `Qwen3-14B`) under identical prompts, tools, `Q4_K_M` quantization, and `temperature = 0` decoding, with a held-out start gate requiring `commitments/pre-replay.json`.
- **D9 (`005`):** Content-addressed bundles organized by role subdirectory and re-derived from raw request/SSE wire bodies by `field-kit recorded verify` via the `fieldkit.recorded_methods` entry-point plugin.
- **D10 (`006`):** Prerendered TypeScript, Preact, and Vite static viewer consuming `@field-kit/design` and rendering untrusted model text strictly through Preact text nodes.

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
uv run --locked field-kit recorded verify bundles/236da7c002d0cd3f03c1938a92e70f956d369e8fd185727b11806da40d405cbb/manifest.json
uv run --locked field-kit recorded verify bundles/4762b6ed6dc9d7e88365cb8648f6521f9bd7763660e518adccb60b1a996e3d5d/manifest.json
uv run --locked field-kit recorded verify bundles/27f381008b36600216b47896da23775a8f3b2afd8ec53cc978714afe62fa494b/manifest.json
uv run --locked field-kit recorded verify bundles/abdbb142a0a642b11e380a667a11d1d732bf5182f68159aadcb8095eae85dddd/manifest.json
uv run --locked shadow-replay compare --check
npm run check
```

## Re-running against a loopback model server on one 12 GB RTX 5070

Each model is served sequentially over loopback (`127.0.0.1`) with `llama-server` (`llama.cpp/0.4.1-dev-26394b4`):

```sh
# 1. Start llama-server bound strictly to 127.0.0.1, 100% on GPU (-ngl all --fit off)
llama-server \
  --host 127.0.0.1 \
  --port 18080 \
  -m models/Qwen3-8B-Q4_K_M.gguf \
  -a Qwen3-8B \
  -c 8192 \
  -np 1 \
  -ngl all \
  --fit off \
  --jinja
```

> **Template note for `Mistral-Nemo-Instruct-2407`:** `llama-server` (`0.4.1-dev-26394b4`) synthesizes 32-character alphanumeric `tool_calls[].id` values, whereas `Mistral-Nemo-Instruct-2407`'s embedded Tekken v3 Jinja `chat_template` raises an exception unless `tool_call.id|length == 9`. Pass `--chat-template-file` after `--jinja` with the model's Tekken v3 template slicing `tool_call.id[:9]` and `message.tool_call_id[:9]` (`length >= 9`), keeping wire `messages`, `commitments/pre-replay.json`, and bundle verification unchanged.

```sh
# 2. Check pre-registered weight SHA-256s in commitments/pre-replay.json
uv run --locked shadow-replay commitments --check

# 3. 10-ticket development-split sizing pilot (longest prompts only; never touches held-out)
uv run --locked shadow-replay pilot \
  --endpoint http://127.0.0.1:18080 \
  --model Qwen3-8B \
  --weights-file models/Qwen3-8B-Q4_K_M.gguf \
  --pilot-dir runs/pilot-qwen3-8b

# 4. Full 300-ticket held-out replay with pause/resume journal and host safety guard
uv run --locked shadow-replay guard \
  --split held-out \
  --endpoint http://127.0.0.1:18080 \
  --model Qwen3-8B \
  --weights-file models/Qwen3-8B-Q4_K_M.gguf \
  --server-build "llama.cpp/0.4.1-dev-26394b4" \
  --handback-file runs/pause-gpu.signal \
  --max-ticket-seconds 6 \
  --run-dir runs/held-out-qwen3-8b

# 5. Allowlist export into bundles/<manifest-sha256>/ and immediate verification
uv run --locked shadow-replay export \
  --run-dir runs/held-out-qwen3-8b \
  --recorded \
  --recorded-at 2026-12-19T16:40:30Z
```

## Documentation & licence

- Architecture overview and diagram: [`docs/architecture.md`](docs/architecture.md), [`docs/architecture.svg`](docs/architecture.svg)
- Architecture Decision Records: [`docs/adr/`](docs/adr/README.md)
- Post-replay case study: [`docs/case-study-draft.md`](docs/case-study-draft.md)
- Licence: MIT (`LICENSE`); subset OFL-1.1 fonts in `web/vendor/field-kit-design/fonts/` carry their licences alongside them and are bound in `.field/binaries.json`.
