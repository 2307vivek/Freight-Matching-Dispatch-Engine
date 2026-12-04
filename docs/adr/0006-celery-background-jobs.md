# ADR 0006: Celery for async optimisation and periodic maintenance

## Status
Accepted.

## Context
Batch assignment can take seconds, and maintenance work (expiring stale loads,
warming caches, releasing stuck assignments) should not run in a request. The
project already needs Redis for caching.

## Decision
Use Celery with Redis as broker and result backend. Expose:

- `run_optimization` for `POST /dispatch/optimize/` with `async: true`.
- `recompute_recommendations` for retryable single-driver refreshes.
- `warm_recommendations` every 5 minutes.
- `expire_stale_loads` every 15 minutes.
- `close_stale_assignments` daily at 03:00.

Tasks call the same service functions as the API. The API remains synchronous
by default, and tests run with `CELERY_TASK_ALWAYS_EAGER=True`.

## Consequences
- Slow work does not block the request/response cycle.
- One more process to run in development and operations.
- Task idempotency matters: `expire_stale_loads` uses a bulk update and only
  bumps the epoch when rows changed; `close_stale_assignments` releases both
  the load and driver.
- With `CELERY_TASK_ALWAYS_EAGER`, task failures surface directly in tests
  instead of disappearing into a worker queue.
