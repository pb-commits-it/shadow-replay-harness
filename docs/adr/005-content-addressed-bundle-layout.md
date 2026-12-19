# ADR 005: Content-Addressed Bundle Layout and `support.ticket-score.v1` Verifier Plugin (`D9`)

- **Status:** Accepted
- **Decisions:** `D9`
- **Date:** 2026-12-18

## Context

`field-kit`'s recorded-run verifier (`fieldkit.recorded.verify`) enforces strict content addressing (`Path(entry["path"]).stem == entry["sha256"]`), acyclic file references, private-field rejection (`host`, `hostname`, `ip`, `cwd`, `env`, `pid`, `user`, `username`, absolute paths, URLs with query/userinfo), and pluggable evaluation verification via Python entry-point group `fieldkit.recorded_methods`.

## Decision

1. **Exact role-subdirectory paths (`D9`, planned for Slice 5):**
   Every exported bundle under `bundles/<manifest-sha256>/` uses content-addressed filenames organized by role subdirectory:
   - `manifest.json` — `field.recorded-run.v1` (real model runs) or `field.example-run.v1` (`recorded: false`, `example: true` pre-replay and walkthrough bundles), with `llm.chat.v1` payload (`trace.projection` omitted per standalone trace rules; `provenance.public_seed` set to `"support-replay-v1"`).
   - `release.json` — `field.release-receipt.v1` recording `manifest.json`'s byte length and SHA-256 plus every listed file.
   - `tickets/<sha256>.json` (`role: "input"`) — canonical split tickets.
   - `labels/<sha256>.json` (`role: "oracle"`) — canonical gold labels.
   - `traces/<sha256>.json` (`role: "trace"`) — `support.traces-collection.v1` referencing `bodies/<sha256>.json` and `bodies/<sha256>.sse`.
   - `scores/<sha256>.json` (`role: "scoring"`) — `support.scores-collection.v1` per-ticket scores.
   - `report/<sha256>.json` (`role: "scoring"`) — aggregate rates, splits, and Wilson + cluster-bootstrap intervals.
   - `method/<sha256>.json` (`role: "method"`) — `support-policy.v1` and `commitments/pre-replay.json`.
   - `scoring/<sha256>.json` (`role: "scoring"`) — `support.bundle-index.v1` referenced by `manifest.evaluation.raw.file`.
   - `bodies/<sha256>.json` (`role: "request"`, `application/json`) and `bodies/<sha256>.sse` (`role: "response"`, `text/event-stream`) — exact OpenAI chat request payloads and SSE response streams.
2. **Entry-point verifier plugin (`D9`):**
   - Registered in `pyproject.toml` under `[project.entry-points."fieldkit.recorded_methods"]` as `"support.ticket-score.v1" = "shadow_replay.verify_plugin:verify_support_ticket_score_v1"`.
   - During `field-kit recorded verify`, the plugin reloads `tickets/`, `labels/`, `traces/`, `scores/`, and `report/`, re-parses every SSE response body, checks tool-call parity, re-derives every ticket score from tool traces, and recomputes all rates and 10,000-resample cluster-bootstrap intervals byte-for-byte.

## Consequences

- `field-kit` stays completely agnostic of project-specific scoring schemas while `field-kit recorded verify <manifest>` independently recomputes every score and interval in `shadow-replay-harness` without a GPU or model server.
