# ADR 0004: Partial unique constraints for double-booking

## Status
Accepted.

## Context
Two dispatchers (or two retried requests) can try to assign the same load or
driver at the same time. Application-level checks alone are racy, and a
`unique=True` on `Assignment.load` would also block historical assignments.

## Decision
Use PostgreSQL partial unique constraints:

```sql
UNIQUE (load_id) WHERE status IN ('active', 'in_transit')
UNIQUE (driver_id) WHERE status IN ('active', 'in_transit')
```

Wrap assignment in `transaction.atomic()` with `select_for_update()` on the load
and driver, re-check status and hard constraints, then insert. Map
`IntegrityError` to a `409 already_assigned`. Support `Idempotency-Key` so a
retry returns the original assignment.

## Consequences
- The database is the final authority; a logic regression cannot create two
  live assignments.
- History is preserved because completed/cancelled rows are outside the partial
  index.
- Lock ordering is load → driver; callers must not introduce a reverse order.
- The concurrency test races six threads and asserts exactly one winner.
