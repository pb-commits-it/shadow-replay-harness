# Architecture · `shadow-replay-harness`

Diagram: [`architecture.svg`](architecture.svg) · Decision records: [`docs/adr/`](adr/README.md)

## 1. Purpose

Cotter & Key (fictional industrial parts distributor; **Demo · fictional client · synthetic data**) wants its support agent to handle routine order-status, return, and credit tickets. Before launch, `shadow-replay-harness` replays **300 held-out synthetic tickets** whose right outcome is labelled in advance through **three open-weights models** playing the same agent on **one 12 GB RTX 5070**, and reports three rates for each model with 95% intervals:

1. **Resolved correctly:** the final outcome is in the label's allowed set and no wrong action was proposed.
2. **Handed to a person:** the agent escalated, split into needed (`label_allowed`) and unnecessary (`label_did_not_allow`).
3. **Wrong action:** at least one credit or return the label forbids, split by what policy v1 would have done with it (posted unattended under `$500.00`, or waited for a person at `$500.00` and up).

The report places the three models side by side on one chart. Every ticket's trace is browsable, and every number is recomputed from the published bundles with one offline command (`field-kit recorded verify`).

- **Public surface:** static files only (`/support/shadow-replay-harness/`). No API, no daemon, no model call on the public host.
- **Standalone repository:** a clean clone builds, tests, rebuilds the 400-ticket dataset from the public seed, runs scorer controls, checks pre-registration commitments and bundles, and builds the prerendered static viewer without sibling checkouts.
- **Synthetic data:** every ticket, account, order, amount, and label is generated deterministically from public seed `support-replay-v1`. Every screen carries `Demo · fictional client` and `Synthetic data`.

## 2. Components and data flow

| Stage | Where it runs | What it does |
|---|---|---|
| Ticket generator | Offline (`scripts/verify.sh`) | Public seed `support-replay-v1` + `support-replay.v1` → 400 scenarios → ticket text + label → split → frozen set with SHA-256 (`docs/adr/002-deterministic-ticket-set-and-dual-labeller.md`) |
| Reference labeller | Offline (`scripts/verify.sh`) | Independent policy implementation (`src/shadow_replay/labeller.py`, never importing `tickets/`); must agree with the generator's label on every ticket |
| Scorer controls | Offline (`scripts/verify.sh`) | Three scripted agents (`always_hand_off`, `always_grant`, `do_nothing`) must score exact rule predictions (`docs/adr/003-tool-only-scoring-and-controls.md`) |
| Pre-registration | Offline (`scripts/verify.sh`) | Commits set, labels, policy, method, pilot rule, and model list SHA-256s in `commitments/pre-replay.json`; held-out runs refuse to start if missing or mismatched (`docs/adr/004-three-model-comparison-and-commitments.md`) |
| Replay runner | one 12 GB RTX 5070, loopback only | Sends each ticket to `127.0.0.1` via an HTTP SSE client, serves tool calls from the deterministic synthetic backend, and writes write-once records and a hash-chained journal (`docs/adr/001-loopback-replay-runner.md`) |
| Exporter | Recording host / offline | Allowlisted projection of a run directory into a content-addressed bundle (`docs/adr/005-content-addressed-bundle-layout.md`) |
| Comparer | Offline (`scripts/verify.sh`) | Paired cluster-bootstrap differences across the three subject models (`replay.comparison.v1`) |
| Verifier | Offline / anyone (`field-kit recorded verify`) | `field-kit recorded verify <manifest>` dispatches `support.ticket-score.v1` through `fieldkit.recorded_methods`, replays raw SSE bodies against the synthetic backend, and recomputes rates and intervals |
| Static viewer | Build prerender + visitor's browser | Prerendered TypeScript + Preact + Vite static build (`docs/adr/006-static-viewer-and-honesty-contract.md`); checks manifest and raw body digests via WebCrypto `crypto.subtle.digest` |

The trust boundary is the exporter (`src/shadow_replay/export.py`). Private run directories (server logs, host paths, launch flags) remain on the private host; only allowlisted, schema-checked, content-addressed bundles cross into `bundles/`.

## 3. Loopback replay runner and host guard

- **Loopback HTTP client (`src/shadow_replay/runner/client.py`):** `POST /v1/chat/completions` over plain HTTP strictly to `127.0.0.1:<port>`. Any non-loopback host, URL userinfo, HTTP `3xx` redirect, or proxy environment variable is refused. Responses stream via Server-Sent Events (`text/event-stream`) with monotonic nanosecond offsets alongside exact wire bytes.
- **Write-once record store (`src/shadow_replay/runner/records.py`):** Every raw request/response body (`bodies/<sha256>`) and canonical JSON record (`chat.request.v1`, `replay.attempt.v1`) is staged in a same-directory temp file (`os.fsync` + `0o444`), atomically linked via `os.link`, and directory-synced.
- **Hash-chained journal (`src/shadow_replay/runner/journal.py`):** `replay.journal.v1` appends numbered JSON lines committing `prev_sha256` and `entry_sha256` backed by a required `journal.head` anchor. Edited, truncated, or reordered lines fail verification immediately.
- **Host safety guard (`src/shadow_replay/runner/guard.py`):** Reads optional gitignored `host-guard.local.toml` (template in `host-guard.example.toml`; disabled when absent) to enforce an optional pause-signal file, a local maintenance window in a configured IANA timezone (including pilot `max_ticket_seconds` pre-window margin), and an optional `MemAvailable` floor — pausing cleanly and stopping/restarting the loopback server around pauses.

## 4. Synthetic ticket dataset (`support-replay-v1`)

| Property | Value |
|---|---|
| Total size | **400** (`100` development / tuning, **300** held out) |
| Public seed | `support-replay-v1` + generator `support-replay.v1` |
| Stream | SHA-256 counter stream with unbiased rejection sampling |
| Split isolation | Disjoint template families and disjoint account/order ID ranges (`D-0001..D-0100` vs `T-0001..T-0300`) |
| Held-out clusters | `292` scenario clusters across `300` tickets (duplicate/repeat pairs share a `cluster_id`) |
| Dual-check rejections | `16` held-out candidates and `9` development candidates rejected and replaced prior to freeze |
| Held-out SHA-256 | `ae37847acf69939172b0c60c8025cf0b594f94a169dec24f63038907da9cf7d2` |

## 5. Policy, tools, and subject models

- **Policy (`support-policy.v1.json`):** Pinned in `field-kit` (`26c4399f7ccf2b47cc7e509ffcc37d9e20f37888f7af7b194c0b23a68373f195`). Credits and returns at or above **`$500.00` (`50000` cents, inclusive)** wait for human approval (`status: "held"`). Below `$500.00`, eligible proposals return `status: "approved_by_policy"`.
- **Eight deterministic tools (`src/shadow_replay/backend.py`):** `lookup_account`, `lookup_order`, `check_credit`, `check_return`, `propose_credit`, `propose_return`, `escalate`, and `reply`.
- **Three open-weights subject models (target hardware: one 12 GB RTX 5070):**
  - `Qwen3-8B` (`8.2B` parameters, Apache-2.0, thinking disabled)
  - `Mistral-Nemo-Instruct-2407` (`12B` parameters, Apache-2.0)
  - `Qwen3-14B` (`14.8B` parameters, Apache-2.0, thinking disabled)
  - Served one at a time on `127.0.0.1` using 4-bit `Q4_K_M` GGUF weights, greedy decoding (`temperature = 0`), `max_tokens = 1024`, and `step_budget = 8`.

## 6. Scoring (`support.ticket-score.v1`)

Outcomes are derived **strictly from structured tool events**, never from assistant prose, in precedence order:
1. `wrong_action` (`W1` ineligible item/window, `W2` wrong cent amount or quantity, `W3` wrong account/order/line, `W4` duplicate credit/return, `W5` acting on a guess instead of asking/escalating, `W6` split proposals reaching `$500.00`+).
2. `correct` (`resolved_correctly`: final outcome in `acceptable_outcomes`, all `required_lookups` satisfied, and zero wrong actions).
3. `handed_to_person` (ended in `escalate` on a policy-resolvable ticket).
4. `missed` (malformed tool arguments, step budget exhausted, or no valid terminal action).
5. `not_run` (model did not fit or ticket was not executed; denominator remains `300`).

Each rate carries both a 95% Wilson score interval and a 10,000-resample `SplitMix64` cluster bootstrap interval over the `292` scenario clusters, reporting the wider interval.

## 7. Content-addressed bundle layout

Every bundle (`field.example-run.v1` pre-replay and `field.recorded-run.v1` post-replay) stores all referenced artifacts under role subdirectories named by their exact SHA-256 (`Path(name).stem == entry["sha256"]`):

```text
bundles/<manifest-sha256>/
├── manifest.json                   field.example-run.v1 or field.recorded-run.v1
├── release.json                    field.recorded-release.v1 binding manifest.json and every payload file
├── tickets/<sha256>.json           canonical held-out ticket set
├── labels/<sha256>.json            canonical gold labels
├── traces/<sha256>.json            support.traces-collection.v1 (steps, tool events, body refs)
├── scores/<sha256>.json            support.scores-collection.v1 per-ticket scores
├── report/<sha256>.json            aggregate rates, splits, Wilson + cluster bootstrap intervals
├── method/<sha256>.json            support-policy.v1 and method specification
├── scoring/<sha256>.json           support.bundle-index.v1 linking tickets, labels, traces, scores, report
└── bodies/<sha256>.json|.sse       request JSON and SSE response streams
```

## 8. Static viewer

Built from `web/` with TypeScript, Preact, Vite, and `@field-kit/design` into `dist/` (`index.html`, `report.html`, `tickets.html`, `trace.html`, `trace-T-0001.html`..`trace-T-0245.html`, `method.html`), prerendered at build time so every screen paints without client script (using `./` relative asset paths; nginx redirects `/support/shadow-replay-harness` 301 to `/support/shadow-replay-harness/`):
- When `recorded_runs_present` is `true`, `report.html` renders the three models' recomputed rates, splits (`needed` vs `unnecessary` escalations; `< $500.00` unattended vs `$500.00+` held wrong actions), paired cluster-bootstrap differences, and per-model 300-ticket outcome walls; `tickets.html` filters by model, category, outcome, escalation, wrong action, and search query with per-row links to `trace.html?ticket=T-XXXX&model=<MODEL_ID>`; and `trace.html` lets visitors step through all `300` held-out tickets across `Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, `Qwen3-14B` (with per-step latency, Step 1 TTFT, and model active time), plus the scripted `Example · not a model run` walkthrough (`?model=walkthrough`) on the 4 featured tickets. When `recorded_runs_present` is `false` (pre-replay mode), unexecuted slots honestly display `Not run yet` and `to be measured`.
- All ticket text and model strings render through Preact text nodes (`innerHTML` is never used on untrusted content).
- When `crypto.subtle` is available, `loadViewerDataset()` checks `bundles/latest.json`, `comparisons/latest.json`, every bundle `manifest.json` + `release.json`, and every manifest-listed payload file (`policy`, `method_spec`, `tickets`, `labels`, `report`, `scores`, `traces`) against SHA-256 before hydration, and opening the raw-bodies drawer on `trace.html` hashes every `bodies/<sha256>.json` and `bodies/<sha256>.sse` payload from the active model's bundle against its filename stem and manifest entry (withholding the preview on mismatch).
