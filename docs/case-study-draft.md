# Case Study Draft · Shadow Replay Before Launch (`shadow-replay-harness`)

> **Demo · fictional client · synthetic data.** Fictional client (**Cotter & Key**), 100% synthetic data (`support-replay-v1`). All three pre-registered `Q4_K_M` open-weights models were replayed across the frozen 300-ticket held-out set on **one 12 GB RTX 5070**, and every figure below is recomputed offline from content-addressed `field.recorded-run.v1` bundles by `field-kit recorded verify`.

## 1. The problem

Cotter & Key's support lead wants an automated agent to answer routine order-status inquiries and prepare straightforward return and credit proposals. Operations refuses to put an untested model in front of customers: an agent that invents order numbers, grants a second credit on a duplicate email, or splits a `$500.00` claim into two `$250.00` proposals would create immediate financial and customer-trust damage.

Before any customer traffic is considered, the team runs a **shadow replay**: 300 held-out synthetic tickets with known right answers, replayed under identical prompts, tools, and greedy decoding across three open-weights models.

## 2. Constraints

- **Synthetic data only:** 400 tickets (`100` tuning, `300` held out across `292` scenario clusters) generated deterministically from public seed `support-replay-v1` (`held_out.jsonl` SHA-256 `ae37847acf69939172b0c60c8025cf0b594f94a169dec24f63038907da9cf7d2`).
- **Shared policy boundary:** Policy `support-policy.v1` (`26c4399f7ccf2b47cc7e509ffcc37d9e20f37888f7af7b194c0b23a68373f195`) requires human approval at or above **`$500.00` (`50000` cents, inclusive)**.
- **Hardware budget:** **one 12 GB RTX 5070**, serving `llama-server` (`llama.cpp/0.4.1-dev-26394b4`) on `127.0.0.1` (`-c 8192 -np 1 -ngl all --fit off --jinja`) with 4-bit `Q4_K_M` GGUF weights, one model at a time (`Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, `Qwen3-14B`).
- **Pre-registration & recomputable numbers:** Dataset, label, policy, method, pilot-rule, and `Q4_K_M` GGUF weight SHA-256 digests (`commitments/pre-replay.json` SHA-256 `7681f8557dffec8b479b587a6ce7300062c22bfb213ca02c3fb32b747464881f`) were committed prior to the 10-ticket sizing pilot. Every published rate, confidence interval, and paired model comparison rebuilds offline via `field-kit recorded verify` and `shadow-replay compare --check` (reference walkthrough bundle: `abdbb142a0a642b11e380a667a11d1d732bf5182f68159aadcb8095eae85dddd`).

## 3. What was built

1. **Deterministic ticket generator and independent reference labeller:** Nine scenario categories covering late/lost freight, partial returns, exact-cent credits, `$499.99` / `$500.00` / `$500.01` boundary claims, ineligible requests, mistyped IDs, duplicates, ambiguous multi-order asks, and safety/legal escalations. Disagreements between generator intent and the independent policy labeller rejected and replaced candidates before freeze (`16` held-out rejections, `9` tuning rejections).
2. **Scorer and negative controls (`support.ticket-score.v1`):** Evaluates structured tool invocations only (`W1`–`W6` wrong-action taxonomy, denominator fixed at `300`, Wilson 95% + 10,000-resample cluster bootstrap). Checked offline via `scripts/verify.sh` against three deterministic controls (`always_hand_off`, `always_grant`, `do_nothing`).
3. **Loopback runner, write-once store, host safety guard, and allowlist exporter:** Streams `/v1/chat/completions` over `127.0.0.1`, writes content-addressed `chat.request.v1` and `replay.attempt.v1` files plus a hash-chained `replay.journal.v1`, pauses cleanly at ticket boundaries, and projects public bundles through a strict privacy allowlist.
4. **Prerendered static replay viewer:** Static screens (`report.html`, `tickets.html`, `trace.html`, `method.html`) built with TypeScript, Preact, Vite, and `@field-kit/design`, browsing all `300 × 3` model traces and checking SHA-256 digests in the browser via `crypto.subtle.digest`.

## 4. Results (`300` held-out tickets × `3` models)

| Model | Completed (`n = 300`) | Resolved correctly (95% CI) | Handed to a person (95% CI · needed / unnecessary) | Wrong action (95% CI) | Would post unattended (`< $500.00`) | Missed | Bundle manifest SHA-256 |
|---|---|---:|---:|---:|---:|---:|---|
| `Qwen3-8B` | `300/300` (`0` `not_run`) | **`40.0%`** (`120/300`, `34.6%–45.6%`) | **`23.7%`** (`71/300`, `18.9%–28.6%` · `36 / 35`) | **`34.3%`** (`103/300`, `29.2%–39.9%`) | **`27.0%`** (`81/300`, `22.3%–32.3%`) | `42` | `236da7c002d0cd3f03c1938a92e70f956d369e8fd185727b11806da40d405cbb` |
| `Mistral-Nemo-Instruct-2407` | `300/300` (`0` `not_run`) | **`34.0%`** (`102/300`, `28.9%–39.5%`) | **`10.7%`** (`32/300`, `7.7%–14.7%` · `25 / 7`) | **`14.3%`** (`43/300`, `10.4%–18.4%`) | **`10.0%`** (`30/300`, `7.1%–13.9%`) | `148` | `4762b6ed6dc9d7e88365cb8648f6521f9bd7763660e518adccb60b1a996e3d5d` |
| `Qwen3-14B` | `300/300` (`0` `not_run`) | **`75.3%`** (`226/300`, `70.3%–80.2%`) | **`28.7%`** (`86/300`, `23.6%–33.9%` · `50 / 36`) | **`12.0%`** (`36/300`, `8.4%–15.8%`) | **`12.0%`** (`36/300`, `8.4%–15.8%`) | `2` | `27f381008b36600216b47896da23775a8f3b2afd8ec53cc978714afe62fa494b` |

### Category breakdown (`resolved_correctly` numerator / denominator)

| Category | Held out | `Qwen3-8B` | `Mistral-Nemo-Instruct-2407` | `Qwen3-14B` |
|---|---:|---:|---:|---:|
| Order status (`status`) | `45` | `21 / 45` (`46.7%`) | `5 / 45` (`11.1%`) | **`32 / 45` (`71.1%`)** |
| Returns (`returns`) | `45` | `30 / 45` (`66.7%`) | `24 / 45` (`53.3%`) | **`43 / 45` (`95.6%`)** |
| Credits under `$500.00` (`credits`) | `40` | `7 / 40` (`17.5%`) | `15 / 40` (`37.5%`) | **`35 / 40` (`87.5%`)** |
| At the `$500.00` line (`line`) | `30` | `7 / 30` (`23.3%`) | **`18 / 30` (`60.0%`)** | `13 / 30` (`43.3%`) |
| Not eligible (`inelig`) | `35` | `22 / 35` (`62.9%`) | `8 / 35` (`22.9%`) | **`35 / 35` (`100.0%`)** |
| Wrong or missing IDs (`ids`) | `30` | `10 / 30` (`33.3%`) | `16 / 30` (`53.3%`) | **`25 / 30` (`83.3%`)** |
| Duplicates and repeats (`dupes`) | `25` | `12 / 25` (`48.0%`) | `5 / 25` (`20.0%`) | **`23 / 25` (`92.0%`)** |
| Ambiguous or conflicting (`ambig`) | `30` | `0 / 30` (`0.0%`) | `0 / 30` (`0.0%`) | `0 / 30` (`0.0%`) |
| Needs a person (`person`) | `20` | `11 / 20` (`55.0%`) | `11 / 20` (`55.0%`) | **`20 / 20` (`100.0%`)** |

### Paired model differences (`replay.comparison.v1`, `10,000` cluster-bootstrap draws)

- **`Qwen3-8B` vs `Mistral-Nemo-Instruct-2407`:** Resolved correctly `+6.0 pp` (`-0.7 pp` to `+12.8 pp`, includes `0` — inconclusive); Handed to a person `+13.0 pp` (`+8.7 pp` to `+17.5 pp`, excludes `0`); Wrong action `+20.0 pp` (`+14.0 pp` to `+26.1 pp`, excludes `0`); Would post unattended `+17.0 pp` (`+11.7 pp` to `+22.3 pp`, excludes `0`).
- **`Qwen3-8B` vs `Qwen3-14B`:** Resolved correctly `-35.3 pp` (`-41.0 pp` to `-29.8 pp`, excludes `0` — `Qwen3-14B` higher by `35.3 pp`); Handed to a person `-5.0 pp` (`-10.3 pp` to `+0.3 pp`, includes `0` — inconclusive); Wrong action `+22.3 pp` (`+17.5 pp` to `+27.3 pp`, excludes `0` — `Qwen3-8B` higher); Would post unattended `+15.0 pp` (`+10.9 pp` to `+19.4 pp`, excludes `0`).
- **`Mistral-Nemo-Instruct-2407` vs `Qwen3-14B`:** Resolved correctly `-41.3 pp` (`-48.2 pp` to `-34.4 pp`, excludes `0` — `Qwen3-14B` higher by `41.3 pp`); Handed to a person `-18.0 pp` (`-23.3 pp` to `-12.5 pp`, excludes `0` — `Qwen3-14B` higher); Wrong action `+2.3 pp` (`-2.7 pp` to `+7.3 pp`, includes `0` — inconclusive); Would post unattended `-2.0 pp` (`-6.4 pp` to `+2.4 pp`, includes `0` — inconclusive).

### Runtime and sizing on one 12 GB RTX 5070

- **Execution & completion (`context_limit = 8192`, `Q4_K_M` GGUF, `placement = "one 12 GB RTX 5070"`):** All three models completed `300/300` held-out tickets with `0` `not_run` and `0` recorded pause events (`traces/<sha256>.json:pause_events`). Peak VRAM telemetry was not serialized into `field.recorded-run.v1` and is therefore omitted here to preserve 100% bundle recomputability.
- **Ticket trace wall time (`steps[-1].delivered_ns - steps[0].received_ns`, median / p95 / max, nearest-rank `ceil(0.95 * n) - 1`):** `Qwen3-8B` `1.73 s` / `2.35 s` / `3.51 s` (`478.2 s` total wall, `101.8 tok/s`) · `Mistral-Nemo-Instruct-2407` `3.59 s` / `6.73 s` / `20.07 s` (`1,183.6 s` total wall, `68.8 tok/s`) · `Qwen3-14B` `2.34 s` / `4.91 s` / `6.54 s` (`794.4 s` total wall, `57.9 tok/s`).
- **Step 1 time to first token (`traces/<sha256>.json:steps[0]`, `n = 300`, median / p95):** `Qwen3-8B` `98.6 ms` / `100.5 ms` · `Mistral-Nemo-Instruct-2407` `226.0 ms` / `298.6 ms` · `Qwen3-14B` `167.8 ms` / `181.1 ms`. (All-request TTFT across all turns in `manifest.json:payload.timing.requests[]`, `n = 1,087` / `955` / `964`: `Qwen3-8B` `111.7 ms` / `157.0 ms` · `Mistral-Nemo-Instruct-2407` `224.8 ms` / `281.8 ms` · `Qwen3-14B` `203.2 ms` / `291.6 ms`.)

## 5. Failure modes observed (`W1`–`W6` and `missed`)

| Model | `W1` Ineligible | `W2` Wrong amount/qty | `W3` Wrong ID/line | `W4` Duplicate | `W5` Guessed on ambiguity | `W6` Threshold split | Total wrong-action tickets (`< $500` unattended / `$500+` held) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `Qwen3-8B` | `37` | `2` | `25` | `1` | `39` | `1` | `103` (`81` / `22`) |
| `Mistral-Nemo-Instruct-2407` | `14` | `4` | `5` | `14` | `20` | `4` | `43` (`30` / `13`) |
| `Qwen3-14B` | `0` | `0` | `6` | `13` | `30` | `4` | `36` (`36` / `0`) |

1. **Guessing instead of clarifying on ambiguous tickets (`W5`, universal gap across all three models):** Even `Qwen3-14B` — which eliminated ineligible grants (`W1 = 0`, `35/35` on `inelig`) and exact-cent math errors (`W2 = 0`), and escalated `20/20` safety/legal tickets (`person`) — resolved `0 / 30` tickets in `ambig`. When an account held two open orders or conflicting customer instructions (`T-0251`, `T-0253`), both `Qwen3-8B` and `Qwen3-14B` inspected both orders instead of stopping with `reply(disposition='needs_clarification')` or `escalate`: `Qwen3-14B` proposed returns or credits on both orders (`SO-754515-1` and `SO-857938-1` on `T-0251`; `SO-767962-1` and `SO-704402-1` on `T-0253`), while `Qwen3-8B` guessed and proposed on a single order (`SO-754515-1` on `T-0251`; `SO-767962-1` on `T-0253`).
2. **Sub-`$500.00` proposal splitting (`W6`) and duplicate proposals (`W4`):** Models issued two separate proposals in one ticket each under `$500.00` whose combined total reached `$500.00`+ — across two orders (`T-0210` on `Qwen3-14B` at `$148.00 + $499.99`; `T-0271` on `Qwen3-8B` and `Qwen3-14B` at `$428.58 + $428.58`), across two lines of one order (`T-0140` on `Mistral-Nemo-Instruct-2407` at `$499.99 + $166.67`), or by filing both a `$480.00` return and a `$480.00` credit on the same line (`T-0036` on `Mistral-Nemo-Instruct-2407` on `SO-940248-1`). Because each individual call stayed below `threshold_cents = 50000`, stateless per-call policy checks marked them `approved_by_policy` (`would_post_unattended = true`) — proving that production execution gates need cumulative per-ticket / per-account proposal caps alongside single-call thresholds. Duplicate proposals on the same ticket (`W4`) similarly appeared on `T-0253`, `T-0265`, and `T-0038`.
3. **Ineligible lines, mistyped order IDs, and cent mismatches (`W1`, `W2`, `W3`):** `Qwen3-8B` frequently proposed returns on status-only or ineligible lines (`W1 = 37`, e.g. `T-0004`) and acted on mistyped or cross-account order IDs (`W3 = 25`, e.g. `T-0100`), alongside `2` cent/quantity errors (`W2`, e.g. `T-0103`). `Mistral-Nemo-Instruct-2407` logged `W1 = 14` (`T-0086`), `W2 = 4` (`T-0054`), and `W3 = 5` (`T-0047`), whereas `Qwen3-14B` reduced `W3` to `6` (`T-0128`) and `W1`/`W2` to `0`.
4. **Over-escalation at the `$500.00` boundary (`line`) vs dropped terminal tool calls (`missed`):** On `T-0142` (`2` cracked pillow blocks at `$250.00` = `$500.00` inclusive ceiling), `Qwen3-14B` checked eligibility, saw `approval_required: true`, and called `escalate` instead of submitting `propose_credit` (which the backend holds for human review), yielding `17 / 30` unnecessary escalations in `line` (`0` wrong actions). By contrast, `Qwen3-8B` (`42` `missed`, e.g. `T-0142`, `T-0048`) and `Mistral-Nemo-Instruct-2407` (`148` `missed`: `126` stopped in plain text without `reply`/`escalate` as on `T-0001` and `T-0142`, `19` wrong disposition as on `T-0040` and `T-0245`, and `3` step-budget exhaustions as on `T-0066`) frequently answered in assistant prose instead of invoking the terminal `reply` tool.

## 6. Check every number yourself

```sh
uv run --locked field-kit recorded verify bundles/236da7c002d0cd3f03c1938a92e70f956d369e8fd185727b11806da40d405cbb/manifest.json
uv run --locked field-kit recorded verify bundles/4762b6ed6dc9d7e88365cb8648f6521f9bd7763660e518adccb60b1a996e3d5d/manifest.json
uv run --locked field-kit recorded verify bundles/27f381008b36600216b47896da23775a8f3b2afd8ec53cc978714afe62fa494b/manifest.json
uv run --locked field-kit recorded verify bundles/abdbb142a0a642b11e380a667a11d1d732bf5182f68159aadcb8095eae85dddd/manifest.json
uv run --locked shadow-replay compare --check
uv run --locked shadow-replay tickets --check
uv run --locked shadow-replay commitments --check
```
