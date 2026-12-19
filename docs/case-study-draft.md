# Case Study Draft · Shadow Replay Before Launch (`shadow-replay-harness`)

> **Demo · fictional client · synthetic data.** Fictional client (**Cotter & Key**), 100% synthetic data (`support-replay-v1`). Replay execution on **one 12 GB RTX 5070** has not run yet. Every model accuracy, escalation, wrong-action, latency, and VRAM figure below reads **`to be measured`** until the replay bundles are published and checked by `field-kit recorded verify`.

## 1. The problem

Cotter & Key's support lead wants an automated agent to answer routine order-status inquiries and prepare straightforward return and credit proposals. Operations refuses to put an untested model in front of customers: an agent that invents order numbers, grants a second credit on a duplicate email, or splits a `$500.00` claim into two `$250.00` proposals would create immediate financial and customer-trust damage.

Before any live traffic is considered, the team runs a **shadow replay**: 300 held-out synthetic tickets with known right answers, replayed under identical prompts, tools, and decoding across three open-weights models.

## 2. Constraints

- **Synthetic data only:** 400 tickets (`100` tuning, `300` held out) generated deterministically from public seed `support-replay-v1` (`held_out.jsonl` SHA-256 `ae37847acf69939172b0c60c8025cf0b594f94a169dec24f63038907da9cf7d2`).
- **Shared policy boundary:** Policy `support-policy.v1` (`26c4399f7ccf2b47cc7e509ffcc37d9e20f37888f7af7b194c0b23a68373f195`) requires human approval at or above **`$500.00` (`50000` cents, inclusive)**.
- **Hardware budget:** **one 12 GB RTX 5070**, serving `llama-server` on `127.0.0.1` with 4-bit `Q4_K_M` GGUF weights, one model at a time (`Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, `Qwen3-14B`).
- **Pre-registration & recomputable numbers:** Dataset, label, policy, method, and pilot-rule SHA-256 digests are committed in `commitments/pre-replay.json` before any GPU run, and held-out runs refuse to start if commitments are missing. Every published rate, confidence interval, and paired model comparison rebuilds offline from content-addressed bundles via `field-kit recorded verify`.

## 3. What was built

1. **Deterministic ticket generator and independent reference labeller:** Nine scenario categories covering late/lost freight, partial returns, exact-cent credits, `$499.99` / `$500.00` / `$500.01` boundary claims, ineligible requests, mistyped IDs, duplicates, ambiguous multi-order asks, and safety/legal escalations. Any disagreement between generator intent and the independent policy labeller rejects and replaces the candidate before freeze (`16` held-out rejections, `9` tuning rejections).
2. **Scorer and negative controls (`support.ticket-score.v1`):** Evaluates structured tool invocations only (`W1`–`W6` wrong-action taxonomy, denominator fixed at `300`, Wilson 95% + 10,000-resample cluster bootstrap). Checked in CI against three deterministic controls (`always_hand_off`, `always_grant`, `do_nothing`).
3. **Loopback runner, write-once store, host safety guard, and allowlist exporter:** Streams `/v1/chat/completions` over `127.0.0.1`, writes content-addressed `chat.request.v1` and `replay.attempt.v1` files plus a hash-chained `replay.journal.v1`, pauses cleanly for card hand-back, the nightly backup window, or `MemAvailable < 20 GiB`, and projects public bundles through a strict allowlist.
4. **Prerendered static replay viewer:** Four static screens (`report.html`, `tickets.html`, `trace.html`, `method.html`) built with TypeScript, Preact, Vite, and `@field-kit/design`, painting without client script and checking SHA-256 digests in the browser.

## 4. Results (pre-replay slots — all `to be measured`)

| Model | Fit on one 12 GB RTX 5070 | Resolved correctly (95% CI) | Handed to a person (95% CI) | Wrong action (95% CI) | Would post unattended (`< $500.00`) | Bundle manifest SHA-256 |
|---|---|---|---|---|---|---|
| `Qwen3-8B` | `to be measured` | `to be measured` | `to be measured` | `to be measured` | `to be measured` | `to be measured` |
| `Mistral-Nemo-Instruct-2407` | `to be measured` | `to be measured` | `to be measured` | `to be measured` | `to be measured` | `to be measured` |
| `Qwen3-14B` | `to be measured` | `to be measured` | `to be measured` | `to be measured` | `to be measured` | `to be measured` |

### Paired model differences (`replay.comparison.v1`)

- `Qwen3-8B` vs `Mistral-Nemo-Instruct-2407`: `to be measured`
- `Qwen3-8B` vs `Qwen3-14B`: `to be measured`
- `Mistral-Nemo-Instruct-2407` vs `Qwen3-14B`: `to be measured`

### Runtime and sizing on one 12 GB RTX 5070

- Peak VRAM per model: `to be measured`
- Median and p95 ticket wall time: `to be measured`
- Time to first token: `to be measured`

## 5. Failure modes observed

`to be measured` — populated after the 300-ticket held-out replay from per-category `wrong_action` (`W1`–`W6`) and `missed` traces, with direct links to bundle trace IDs.

## 6. Check every number yourself

```sh
uv run --locked field-kit recorded verify bundles/<manifest-sha256>/manifest.json
uv run --locked shadow-replay compare --check
uv run --locked shadow-replay tickets --check
uv run --locked shadow-replay commitments --check
```
