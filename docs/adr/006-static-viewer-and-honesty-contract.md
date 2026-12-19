# ADR 006: Static Replay Viewer, `@field-kit/design` Pin, and Pre-Replay Honesty Contract (`D10`)

- **Status:** Accepted
- **Decisions:** `D10`
- **Date:** 2026-12-18

## Context

Visitors need to inspect the three-model comparison (with paired 95% cluster-bootstrap intervals), filter all 300 held-out tickets, step through individual tool-call traces, and read the scoring method without running any backend service or risking misleading claims before the GPU replay executes.

## Decision

1. **Prerendered static multi-page viewer (`D10`):**
   - Built with TypeScript, Preact, and Vite into static HTML/CSS/JS (`dist/index.html`, `report.html`, `tickets.html`, `trace.html`, `trace-T-0001.html`..`trace-T-0245.html`, and `method.html`), using relative asset paths (`base: './'`) served at `/support/shadow-replay-harness/` (with a trailing-slash redirect from `/support/shadow-replay-harness` in nginx). Node.js is used strictly at build and check time; no runtime daemon exists.
   - Because npm cannot install a subdirectory (`packages/design`) directly from a git URL in an offline clean clone, `web/vendor/field-kit-design/` vendors the exact `@field-kit/design` package from `pb-commits-it/field-kit` commit `4c93048830f04846f525746f1b6e765e60431bca` (`dist/` compiled reproducibly from upstream `tsconfig.build.json` with TypeScript `5.9.3`), binding every file's SHA-256 and upstream git blob SHA-1 in `VENDORED.json` and binding the five subset OFL-1.1 fonts in `.field/binaries.json`.
   - `prerender.mjs` renders every entry HTML page at build time using function replacement callbacks (preventing `$`-pattern template expansion) and injects build-time SHA-256 trust-root meta tags (`bundles/latest.json`, `comparisons/latest.json`, `data/tickets-manifest.json`).
2. **Manifest-backed browser SHA-256 checks and untrusted text boundary:**
   - No unverified derived dataset file is served. Both build-time prerendering and browser hydration (`load-dataset.ts`) verify `bundles/latest.json` and `comparisons/latest.json` against build-pinned SHA-256s, verify every bundle's `manifest.json` + `release.json`, and verify the SHA-256 and byte length of every manifest-listed payload file (`scoring/`, `method/`, `tickets/`, `labels/`, `report/`, `scores/`, `traces/`) via `crypto.subtle.digest("SHA-256", ...)` before parsing or rendering. When `crypto.subtle` is unavailable, a visible banner notes that browser hashing did not run, and any interactive load error preserves the prerendered shell and demo plates.
   - All ticket messages, tool arguments, tool results, and assistant strings render exclusively as Preact text nodes (`eslint` and Vitest forbid `dangerouslySetInnerHTML` and `innerHTML` outside `chrome.tsx`).
   - Opening the raw-bodies drawer on `trace.html` validates `bodies/<64-hex>.(json|sse|txt)` against the walkthrough manifest's `files[]`, hashes the raw bytes in the browser, and withholds the preview on any SHA-256 mismatch or missing `crypto.subtle`.
3. **Pre-replay honesty contract and automated gates:**
   - Until `field.recorded-run.v1` bundles (`recorded: true`) are exported in Slice 9, every unmeasured model rate and paired difference renders as `to be measured` alongside each model's `not_run_reason`. Scripted walkthrough traces on `trace.html` carry `Example · not a model run`, label turns `Agent turn (scripted)`, and mark model-only timing/token slots `not applicable · example`.
   - `npm run check` (`eslint` + `tsc` + `vitest` + `build`, run in `scripts/verify.sh` and `clean-clone` CI) enforces bundle tamper rejection, raw-body fail-closed withholding, `$`-pattern safety, per-ticket trace prerendering, honesty text checks, and XSS prohibitions; `web/tools/verify-ui.mjs` (wired into hosted CI `ui-verify`) enforces headless `axe-core`, zero horizontal overflow at `1440x900` and `390x844`, `prefers-reduced-motion: reduce`, and a serial mobile Lighthouse pass.

## Consequences

- The viewer deploys to any static file server, paints every page without client script, verifies every rendered number directly against content-addressed bundle manifests in the browser, and transitions cleanly to recorded results in Slice 9.
