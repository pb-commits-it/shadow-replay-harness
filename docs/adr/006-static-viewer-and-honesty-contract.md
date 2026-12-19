# ADR 006: Static Replay Viewer, `@field-kit/design`, and Pre-Replay Honesty Contract (`D10`)

- **Status:** Accepted
- **Decisions:** `D10`
- **Date:** 2026-12-18

## Context

Visitors need to inspect the three-model comparison, filter all 300 held-out tickets, step through individual tool-call traces, and read the scoring method without running any backend service or risking misleading claims before the GPU replay executes.

## Decision

1. **Static multi-page viewer (`D10`, planned for Slice 6):**
   - Built with TypeScript, Preact, and Vite into static HTML/CSS/JS (`dist/index.html`, `report.html`, `tickets.html`, `trace.html`, `method.html`). Node.js is used strictly at build and check time; no runtime daemon exists.
   - Consumes shared fonts, colour tokens, `Demo · fictional client` plate, Vernier mark, and Cotter & Key brand marks directly from `@field-kit/design` without vendoring separate font copies.
   - Publishes content-addressed bundles at versioned URLs so downstream consumers can read them by SHA with their own fallbacks.
2. **Untrusted text safety and browser digest checks:**
   - All ticket messages, tool arguments, tool results, and assistant strings render exclusively as Preact text nodes (`innerHTML` is never invoked on model or ticket data).
   - Opening the raw-bodies drawer on `trace.html` fetches `bodies/<sha256>.json` and `bodies/<sha256>.sse` from the bundle and checks `crypto.subtle.digest("SHA-256", bytes) === stem` in the browser.
3. **Pre-replay honesty contract:**
   - Until `field.recorded-run.v1` bundles (`recorded: true`) are exported in Slice 9, every unmeasured model rate, latency, token count, and VRAM figure renders as `to be measured` / `Not run yet`.
   - `trace.html` displays an explicit `Example · not a model run` banner when rendering `field.example-run.v1` walkthrough traces.
   - Automated browser checks enforce zero `axe-core` violations, zero horizontal overflow at `1440x900` and `390x844`, `prefers-reduced-motion: reduce` compliance, real `Set digest` parity on `method.html`, and absence of premature `verified`, `live`, `measured`, or `recorded` claims.

## Consequences

- The viewer deploys to any static file server (nginx), works offline over immutable content-addressed bundles, and automatically transitions from pre-replay `to be measured` slots to recorded results once Slice 9 bundles are staged.
