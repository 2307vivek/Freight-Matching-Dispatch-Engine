# Architecture decision records

Short records of the choices that shape the codebase, with context and
consequences. The goal is to make trade-offs reviewable, not to document every
implementation detail.

| ADR | Decision |
| --- | --- |
| [0001](0001-pure-algorithm-layer.md) | Keep constraints, features, scoring, and optimisation in a Django-free package |
| [0002](0002-weighted-scoring-profiles.md) | Weighted additive scoring with versioned JSONB profiles and per-feature explanations |
| [0003](0003-hungarian-with-idle-columns.md) | Optimal assignment via Hungarian with private idle columns, compared to greedy |
| [0004](0004-partial-unique-constraints.md) | PostgreSQL partial unique constraints plus row locks prevent double-booking |
| [0005](0005-epoch-cache-invalidation.md) | Global Redis epoch counter invalidates recommendation keys |
| [0006](0006-celery-background-jobs.md) | Celery for async optimisation and periodic maintenance |

See [../ARCHITECTURE.md](../ARCHITECTURE.md) for the broader system design.
