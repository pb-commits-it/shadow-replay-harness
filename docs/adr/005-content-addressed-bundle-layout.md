# ADR 005: Content-Addressed Bundle Layout and `support.ticket-score.v1` Verifier Plugin (`D9`)

- **Status:** Accepted
- **Decisions:** `D9`
- **Date:** 2026-12-18

## Context

`field-kit`'s recorded-run verifier (`fieldkit.recorded.verify`) enforces strict content addressing (`Path(entry["path"]).stem == entry["sha256"]`), acyclic file references, base private-field rejection, and pluggable evaluation verification via Python entry-point group `fieldkit.recorded_methods`. Project 10 layers stricter host-path, private-key, oracle-key, and decoding-parameter checks in `export.py` and `verify_plugin.py`.

## Decision

1. **Exact role-subdirectory paths and atomic staging (`D9`):**
   Every exported bundle is staged in a temporary directory under `bundles/`, verified end-to-end before rename (removing the staging directory on any failure), and published under `bundles/<manifest-sha256>/`:
   - `manifest.json` — `field.recorded-run.v1` (real model runs, requiring `weights` and `server_build` provenance) or `field.example-run.v1` (`recorded: false`, `example: true` pre-replay and walkthrough bundles, with unmeasured timing/token slots marked unavailable), carrying `llm.chat.v1` (`trace.projection` omitted per standalone trace rules; `provenance.public_seed` set to `"support-replay-v1"`).
   - `release.json` — `field.recorded-release.v1` recording `manifest.json`'s byte length and SHA-256 plus every listed file.
   - `tickets/<sha256>.json` (`role: "fixture"`) — canonical split tickets, pinned by JSONL SHA-256 in the plugin.
   - `labels/<sha256>.json` (`role: "fixture"`) — canonical gold labels, pinned by JSONL SHA-256 and re-checked against `labeller.py`.
   - `traces/<sha256>.json` (`role: "trace"`) — `support.traces-collection.v1` referencing `bodies/` plus recorded `pause_events`.
   - `scores/<sha256>.json` (`role: "scoring"`) — `support.scores-collection.v1` per-ticket scores.
   - `report/<sha256>.json` (`role: "scoring"`) — aggregate rates, splits, and 10,000-resample Wilson + cluster-bootstrap intervals.
   - `method/<sha256>.json` (`role: "scoring"`) — `support-policy.v1` and `support.method-spec.v1` (or `support.commitments.v1`).
   - `scoring/<sha256>.json` (`role: "scoring"`) — `support.bundle-index.v1` referenced by `manifest.evaluation.raw.file`.
   - `bodies/<sha256>.json` (`role: "request"` or `"delivered"`, `application/json`), `bodies/<sha256>.sse` (`role: "response"`, `text/event-stream`), and `bodies/<sha256>.txt` (`role: "response"`, `text/plain` for HTTP 4xx errors).
2. **Privacy, oracle, and wire-replay verifier plugin (`D9`):**
   - Registered in `pyproject.toml` under `[project.entry-points."fieldkit.recorded_methods"]` as `"support.ticket-score.v1" = "shadow_replay.verify_plugin:verify_support_ticket_score_v1"`.
   - Both `export.py` and `verify_plugin.py` enforce `reject_bundle_private` (blocking `/Users`, `/home`, `/private`, `/var`, `/tmp`, `/mnt`, `/Volumes`, `/opt`, `/srv`, `/data`, `/root`, `/etc`, `[A-Za-z]:\`, `file://`, credentialed URIs, and `cwd`/`hostname`/`host`/`ip`/`pid`/`user`/`username`/`env`/`launch_env` keys) and `reject_bundle_oracle` across all `agent_input` and `request` files.
   - The plugin verifies frozen ticket/label SHA-256s, closed request decoding settings, LF-exact `choices[0]` SSE replay (`call_{index}` default IDs, turn-atomic protocol failure, HTTP 4xx handling), trace termination, `payload.output.responses` / `tokens` cross-checks, and 10,000-resample cluster-bootstrap intervals.

## Consequences

- Failed exports never leave unverified files in `bundles/`; `field-kit recorded verify` catches forged scores, truncated traces, relabelled HTTP 4xx steps, leaked host paths, and altered decoding settings offline per bundle, while `shadow-replay verify` and `compare --check` catch swapped model indices or tampered comparison digests across `bundles/latest.json`.
