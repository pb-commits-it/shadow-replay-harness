# ADR 001: Loopback Replay Runner, Write-Once Records, and Hash-Chained Journal (`D1`)

- **Status:** Accepted
- **Decisions:** `D1`
- **Date:** 2026-12-18

## Context

`shadow-replay-harness` replays synthetic support tickets through open-weights models served locally on one 12 GB RTX 5070. Runs take hours across three models, share a machine with nightly backups and memory limits, and must produce audit-grade evidence that cannot be silently rewritten or contaminated by external network services.

## Decision

1. **Loopback-only HTTP SSE client (`src/shadow_replay/runner/client.py`):**
   - Connects exclusively over plain HTTP to `127.0.0.1:<port>` (`/v1/chat/completions` with `"stream": true`, `"temperature": 0`, and `"seed": 0`; `::1`, `localhost`, queries, fragments, control characters, URL credentials, HTTP redirects, and environment proxy settings are rejected).
   - Reads the HTTP-decoded stream (`Transfer-Encoding: chunked` or `Content-Length`/EOF) through EOF, recording exact request bytes, exact decoded Server-Sent Events (`text/event-stream`) bytes (including bytes after `data: [DONE]`), monotonic nanosecond timestamps (`started_ns`, `first_chunk_ns` on first content/tool delta, `completed_ns`, `chunk_offsets_ns`), finish reasons, and reassembled multi-chunk tool calls.
2. **Write-once content-addressed record store (`src/shadow_replay/runner/records.py`):**
   - Stores raw bodies (`bodies/<sha256>`) and canonical JSON records (`requests/<sha256>.json` for `chat.request.v1` and `attempts/<sha256>.json` for `replay.attempt.v1`) crash-atomically via same-directory temp files (`fsync` + `0o444` + `os.link`) and `os.fsync` on the parent directory; leftover `.tmp` files from hard stops are swept at startup.
   - Writing identical bytes to an existing digest is idempotent; divergent or edited bytes fail closed (`RecordIntegrityError`).
3. **Append-only hash-chained journal (`src/shadow_replay/runner/journal.py`):**
   - `replay.journal.v1` links every canonical JSON line (`run_opened`, `model_started`, `ticket_started`, `ticket_recorded`, `ticket_interrupted`, `paused`, `resumed`, `model_finished`, `run_closed`) via `prev_sha256` and `entry_sha256`, backed by a required `journal.head` anchor (allowing lag-by-1 crash healing if killed between journal `fsync` and anchor replace) and startup store-vs-journal cross-verification.
   - Any edited or reordered journal line, missing `journal.head`, or unreferenced record is caught at startup, while crash-interrupted writes (`K1`–`K5`) recover deterministically on restart.
   - Resume verifies `run_meta.json` identity (`model_id`, `dataset_manifest_sha256`, `ticket_ids_sha256`, `policy_sha256`, `step_budget`, `max_tokens`, `seed`).
   - Server faults (`ServerFaultError`: connection refused, timeout, HTTP `5xx`, truncated stream) pause immediately (`exit 3` in CLI; `exit 2` for boundary guard pause; `exit 0` when finished) without retrying against the dead server or burning tickets.
   - Hard stops (unclosed `ticket_started` on crash/kill) retain partial request digests as interrupted evidence and retry once; a second hard stop records a content-addressed `replay.attempt.v1` (`status: "not_run"`, `failure_reason: "hard_stop_retry_exhausted"`) and journals `ticket_recorded`.

## Consequences

- Re-recording requires only Python's standard library, published weights, and a `127.0.0.1` loopback server (`llama-server`).
- Any edited, truncated, or reordered journal line, unreferenced record, or mismatched resume argument is caught deterministically at startup and before bundle export.
