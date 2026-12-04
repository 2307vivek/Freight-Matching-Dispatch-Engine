# ADR 0005: Epoch-based recommendation cache invalidation

## Status
Accepted.

## Context
Recommendations depend on the live load set, assignments, HOS, lane stats, and
the active scoring profile. Deleting individual cache keys on every mutation
would require tracking which keys contain which load, which is complex and
error-prone.

## Decision
Include a global Redis epoch counter in every recommendation key:

```text
dispatch:recs:{epoch}:{profile}@{version}:{driver_id}:{k}
```

Mutations that change the candidate set call `bump_epoch()` on commit. Keys
from the previous epoch become unreachable and expire via TTL (5 minutes).

## Consequences
- Invalidation is a single `INCR`, no key scans.
- One assignment invalidates recommendations for every driver. This is
  acceptable at the project's scale and keeps the implementation simple.
- A per-region or per-driver epoch is the natural next step; the key format
  already has a slot for it.
- `warm_recommendations` must bump before writing, otherwise it invalidates its
  own work.
