# ADR 001: Loopback Replay Runner, Write-Once Records, and Hash-Chained Journal (`D1`)

- **Status:** Accepted
- **Decisions:** `D1`
- **Date:** 2026-12-18

## Context

`shadow-replay-harness` replays synthetic support tickets through open-weights models served locally on one 12 GB RTX 5070. Runs take hours across three models, share a machine with nightly backups and memory limits, and must produce audit-grade evidence that cannot be silently rewritten or contaminated by external network services.

## Decision

1. **Loopback-only OpenAI-compatible client (planned for Slice 4):**
   - Connects exclusively over plain HTTP to `127.0.0.1` or `::1` (`/v1/chat/completions` with `"stream": true`).
   - Rejects non-loopback hosts, URL credentials, HTTP redirects, and environment proxy settings.
   - Records exact request bytes, exact Server-Sent Events (`text/event-stream`) response bytes, monotonic nanosecond timestamps (`received_ns`, `first_chunk_ns`, `completed_ns`), finish reasons, and structured tool calls.
2. **Write-once content-addressed record store:**
   - Stores raw bodies and canonical JSON records (`chat.request.v1`, `replay.attempt.v1`) by their SHA-256 digest using exclusive creation (`xb`), `os.fsync` on the file, and `os.fsync` on the parent directory.
   - Writing identical bytes to an existing digest is a no-op; divergent bytes fail closed.
3. **Append-only hash-chained journal:**
   - `replay.journal.v1` links every event (`run_opened`, `model_started`, `ticket_started`, `ticket_recorded`, `ticket_interrupted`, `paused`, `resumed`, `model_finished`, `run_closed`) via `prev_sha256` and `entry_sha256`.
   - On restart, the runner verifies the full journal chain, skips completed tickets, retries an interrupted ticket at most once while retaining partial evidence, and pauses cleanly at ticket boundaries on server faults or host guard signals.

## Consequences

- Re-recording requires only Python's standard library, published weights, and an OpenAI-compatible loopback server (`llama-server`).
- Any edited, truncated, or reordered journal line or record file is caught deterministically before bundle export.
