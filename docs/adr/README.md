# Architecture Decision Records (`D1`–`D10`)

| ADR | Decisions | Summary |
|---|---|---|
| [`001-loopback-replay-runner.md`](001-loopback-replay-runner.md) | `D1` | Loopback-only OpenAI-compatible replay client, write-once content-addressed records, and append-only hash-chained resume journal |
| [`002-deterministic-ticket-set-and-dual-labeller.md`](002-deterministic-ticket-set-and-dual-labeller.md) | `D2`, `D3`, `D4` | Public-seed template ticket generator (`100` development, `300` held-out), disjoint split pools, and independent reference policy labeller |
| [`003-tool-only-scoring-and-controls.md`](003-tool-only-scoring-and-controls.md) | `D5`, `D6` | `support.ticket-score.v1` tool-only outcome precedence over fixed `300` denominator, Wilson + cluster-bootstrap intervals, and three negative controls |
| [`004-three-model-comparison-and-commitments.md`](004-three-model-comparison-and-commitments.md) | `D7`, `D8` | Pre-registered three-model comparison (`Qwen3-8B`, `Mistral-Nemo-Instruct-2407`, `Qwen3-14B`), dev-split sizing pilot, paired intervals, and host safety guards |
| [`005-content-addressed-bundle-layout.md`](005-content-addressed-bundle-layout.md) | `D9` | Content-addressed role-subdirectory bundle layout and `fieldkit.recorded_methods` entry-point plugin re-deriving outcomes from traces |
| [`006-static-viewer-and-honesty-contract.md`](006-static-viewer-and-honesty-contract.md) | `D10` | Static TypeScript/Preact/Vite replay viewer consuming `@field-kit/design`, browser SHA-256 body checks, and pre-replay honesty rules |
