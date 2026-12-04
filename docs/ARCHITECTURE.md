# Architecture

This document explains how a request moves through the system, why the code is
split the way it is, and which invariants are enforced where.

## 1. Goals and non-goals

**Goals**

- Rank loads for a driver with hard constraint filtering and an explainable
  weighted score.
- Solve batch assignment globally, not greedily, and quantify the difference.
- Keep assignment correct under concurrency and retries.
- Stay fast enough for interactive dispatch on a realistic local dataset.

**Non-goals**

- Real-time GPS ingestion, ELD integration, or a production dispatch UI.
- Multi-tenant billing, carrier onboarding, or deployment automation.
- A learned ranking model. The weights are explicit and editable; a learned
  model is a natural extension, not a requirement of the exercise.

## 2. System context

```text
Dispatcher / API client
        │
        ▼
Django + DRF  ──────►  Redis (recommendation cache, Celery broker)
        │
        ├─────────────►  Celery worker / beat (warm, expire, async optimise)
        │
        ▼
PostgreSQL 17 (source of truth, constraints, indexes)
```

The Django process is stateless apart from database connections and the Redis
client. A Celery worker can run the same service functions; no request-scoped
state leaks into tasks.

## 3. Layering

| Layer | Responsibility | May import |
| --- | --- | --- |
| `views.py` | HTTP parsing, status codes, serializers | services, serializers |
| `services.py` | Orchestration, transactions, cache writes | selectors, algorithms, models |
| `selectors.py` | ORM reads and context construction | models, algorithms types |
| `algorithms/` | Pure constraints, features, scoring, optimisation | stdlib, numpy, scipy |
| `tasks.py` | Celery entrypoints; thin wrappers around services | services, selectors |
| `cache.py` | Redis key/TTL/invalidation helpers | Django cache |

The rule that matters: **`algorithms/` never imports Django**. That package is
the part a reviewer can test in isolation, and it is where the domain logic
lives. The ORM layer translates rows into frozen dataclasses at the boundary.

## 4. Request flows

### 4.1 Recommendations

```text
GET /api/v1/drivers/{id}/recommendations/?k=10
  │
  ├─ resolve active ScoringProfile (or in-code default)
  ├─ build cache key: epoch + profile version + driver + k
  ├─ cache hit? ──► return payload with cached=true
  │
  ├─ load driver + truck
  ├─ bounding-box prefilter on posted loads
  ├─ exact road-mile filter within max_deadhead
  ├─ build DriverContext / LoadContext dataclasses
  ├─ batch-load HOS, lane stats, lane history, backhaul counts
  ├─ for each candidate: constraints → features → weighted score
  ├─ sort by (-score, load_id), take top k
  ├─ bulk-insert ScoringRun audit rows
  └─ cache payload for 5 minutes
```

The number of SQL queries is constant with respect to candidate volume:
profile (1), driver (1), truck (1), candidate loads (1), HOS (1), lane stats
(1), history (1), backhaul (1), audit insert (1). The 60-load performance test
asserts exact counts so an accidental N+1 fails CI.

### 4.2 Score breakdown

`GET /api/v1/loads/{id}/score-breakdown/?driver={id}` loads one driver context
and one load context, then calls the same `score_pair` function. If a hard
constraint fails, it returns `feasible: false` and the machine-readable reason
instead of a numeric score. This endpoint is the debugging tool for "why was
this load not recommended?".

### 4.3 Batch optimisation

```text
POST /api/v1/dispatch/optimize/
  │
  ├─ select available drivers (or use supplied ids)
  ├─ build one candidate set per driver (or use supplied load ids)
  ├─ batch-load contexts, lanes, history, backhaul
  ├─ build sparse score matrix {(driver, load): score}
  ├─ greedy plan
  ├─ optimal plan (Hungarian + idle columns)
  ├─ compute objective/coverage deltas
  └─ optionally persist OptimizerRun
```

The default path caps at 200 drivers and 1,000 loads. `async: true` sends the
same arguments to `run_optimization` on Celery and returns a task id.

### 4.4 Assignment transaction

```text
assign_load(load_id, driver_id, idempotency_key)
  │
  ├─ if key exists → return existing assignment
  └─ atomic:
       ├─ SELECT load FOR UPDATE
       ├─ reject unless status == posted
       ├─ SELECT driver FOR UPDATE
       ├─ rebuild driver/load contexts
       ├─ re-check hard constraints (never overridable)
       ├─ INSERT assignment (partial unique constraints apply)
       ├─ UPDATE load → assigned
       ├─ UPDATE driver → on_load
       ├─ INSERT ScoringRun
       └─ on_commit: bump recommendation epoch
```

Lock ordering is consistent (load then driver), and the unique constraints are
the final backstop. If two requests race, one blocks on the load row; after the
first commits, the second sees `status=assigned` and gets a `409` with
`load_unavailable`. If the race happens through a path that bypasses the status
check, the partial unique constraint raises `IntegrityError`, which the service
maps to `already_assigned`.

## 5. Data model

```text
Carrier 1──* Driver 1──1 Truck
   │            │
   │            ├──* HOSSnapshot
   │            └──* Assignment *──1 Load *──1 Shipper
   │                    │
   │                    └──1 Carrier
   │
   └──* Bid *──1 Load

Load *──1 Lane?  (lane is keyed by origin_state/dest_state, not FK)
ScoringProfile (versioned JSON weights)
ScoringRun (driver, load, score, features, profile_version)
OptimizerRun (inputs, objective, baseline, plan, runtime)
```

Key indexes:

- `Load(status, pickup_window_start)` — live load sweeps.
- `Load(equipment_required, status)` — equipment-filtered candidates.
- `Load(status, origin_lat)` — bounding-box prefilter.
- `Driver(status, home_state)` — available driver scans.
- `HOSSnapshot(driver, -recorded_at)` — latest HOS per driver.
- `Assignment(driver, status)` and `Assignment(load, status)` — active lookups.
- Partial unique constraints on active assignments.

`Lane` is deliberately keyed by state pair rather than `Load` foreign key: it is
an aggregate benchmark, not a per-load record.

## 6. Scoring pipeline

### 6.1 Candidate generation

`selectors.candidate_loads` uses a latitude/longitude bounding box derived from
the driver's `max_deadhead_miles`, then computes exact road miles in Python. The
box is a conservative approximation (it over-selects), so the database can use
the `(status, origin_lat)` index before paying for trigonometry.

Candidates are filtered by:

- `status == posted`
- equipment match
- pickup window intersects the next 7 days
- pickup window has not already ended
- origin inside the box

Then the exact `road_miles` check discards corners of the box. The function
sorts by deadhead and keeps at most 200 candidates, which bounds the scoring
work per driver.

### 6.2 Hard constraints

`algorithms/constraints.py` returns a machine-readable rejection reason:

| Reason | Rule |
| --- | --- |
| `driver_unavailable` | status must be `available` |
| `missing_hos` | a HOS snapshot is required |
| `equipment_mismatch` | truck equipment must equal load requirement |
| `capacity_exceeded` | load weight ≤ truck max weight |
| `hazmat_not_certified` | endorsement **and** truck capability |
| `deadhead_too_far` | road miles to origin ≤ driver limit |
| `insufficient_drive_time` | drive time to pickup ≤ remaining drive minutes |
| `insufficient_duty_time` | drive + 30 min pickup overhead ≤ duty minutes |
| `pickup_window_missed` | ETA (available_at + deadhead drive) ≤ window end |

HOS is checked **to the pickup**, not for the entire haul. A driver can take
mandated rest breaks after loading; total haul length is a soft penalty in the
`hos_fit` feature, not a hard rejection. This matches how dispatch actually
works and avoids rejecting every long load.

### 6.3 Features

All features are clamped to `[0, 1]`.

| Feature | Formula (informal) |
| --- | --- |
| `rate` | `(rpm / lane_benchmark) / 1.5`, capped at 1 |
| `deadhead` | `1 - deadhead / max_deadhead` |
| `hos_fit` | `1 - min(deadhead + haul, remaining_drive) / remaining_drive` |
| `window_fit` | `1 - early_wait / window_length` |
| `lane_familiarity` | `min(completed_count / 5, 1)` |
| `backhaul` | `min(posted_loads_at_destination / 20, 1)` |
| `carrier_rating` | `carrier_rating / 5` |

`rate` uses the lane median when available and a 2.20 $/mi benchmark otherwise.
The 1.5× cap prevents an unusually rich load from dominating the score.

### 6.4 Weights and explanations

`normalise_weights` merges provided weights with defaults, then divides by the
sum. This means a profile can specify only the weights it cares about, and an
operator cannot accidentally create a score outside `[0, 1]`.

`score_pair` returns:

```json
{
  "score": 0.6645,
  "features": {"rate": 0.79, "deadhead": 0.94, "...": 0.0},
  "contributions": {"rate": 0.237, "deadhead": 0.169, "...": 0.0}
}
```

The contributions sum to the score (within float tolerance), which the test
suite asserts. `ScoringRun` persists the same structure with the profile key,
so a historical score can be reproduced even after weights change.

## 7. Optimiser

### 7.1 Greedy

Sort all feasible pairs by `(-score, driver_id, load_id)` and greedily take
non-conflicting pairs. This is `O(P log P)` for `P` feasible pairs. It is the
baseline a human dispatcher would approximate.

### 7.2 Hungarian with idle columns

The score matrix is sparse: infeasible pairs are absent. `optimal_plan` builds a
dense matrix with `NaN` for infeasible entries, converts it to a cost matrix
(`-score`, or a large sentinel), and appends one private zero-cost column per
driver:

```text
            loads                      idle columns
       ┌──────────────────────┬──────────────────────┐
driver │  -score or sentinel  │   0   0   0   0 ...  │
       └──────────────────────┴──────────────────────┘
```

Without idle columns, a maximum-cardinality assignment could force a driver
onto a zero-value pair and produce a worse objective than greedy. The idle
columns let the solver choose "leave this driver unassigned", so the optimal
objective is always at least greedy's. This was caught by a Hypothesis property
test — a good example of property-based testing finding a real modelling bug.

After solving, pairs in idle columns or infeasible cells are dropped. Zero-score
pairs are also dropped, since they do not improve the objective and would create
noise in the plan.

### 7.3 Complexity

Scoring dominates for realistic batches: `O(D × C)` pairs, each with constant
work. The solver is `O(n³)` on a padded matrix of size
`D × (C + D)`. At 200 drivers and ~1,600 candidate loads, the matrix is
200 × 1,800; the measured end-to-end runtime is ~2.2 s, most of which is Python
feature computation, not the solver.

## 8. Caching and invalidation

Recommendation keys are:

```text
dispatch:recs:{epoch}:{profile}@{version}:{driver_id}:{k}
```

`epoch` is a Redis counter. Any mutation that changes the candidate set
(assignment, cancellation, stale-load expiry, stale-assignment cleanup) calls
`bump_epoch()`. All existing recommendation keys become unreachable at once;
Redis TTL (5 minutes) cleans them up. This avoids scanning or deleting keys and
keeps invalidation O(1).

The trade-off is that one assignment invalidates recommendations for every
driver, not just the affected driver. At larger scale, keys would include a
per-driver or per-region epoch. This is documented as an extension.

`warm_recommendations` bumps the epoch **before** warming. Bumping afterward
would immediately invalidate the keys it just wrote.

## 9. Async jobs

| Task | Schedule | Purpose |
| --- | --- | --- |
| `warm_recommendations` | every 5 min | Precompute top recommendations for available drivers |
| `expire_stale_loads` | every 15 min | Cancel posted loads whose pickup window closed |
| `close_stale_assignments` | daily 03:00 | Release drivers stuck on old active assignments |
| `run_optimization` | on demand | Run batch optimisation asynchronously |
| `recompute_recommendations` | on demand | Retryable recompute for one driver |

Beat schedule lives in `CELERY_BEAT_SCHEDULE` in `config/settings/base.py`.
Tasks are thin: they call the same service functions as the API, so behaviour
does not fork between synchronous and asynchronous paths.

## 10. Failure modes

| Failure | Behaviour |
| --- | --- |
| Redis unavailable | Recommendation endpoint raises; readiness returns 503. The domain logic itself is Redis-independent. |
| No HOS snapshot | Pair rejected with `missing_hos`; driver cannot be assigned. |
| Driver has no truck | Recommendation returns `409 driver_without_truck`. |
| Load already assigned | `409 load_unavailable`; idempotent replay returns the original. |
| Duplicate active assignment | Partial unique constraint → `409 already_assigned`. |
| Optimiser input too large | `400` before doing work (200 drivers / 1,000 loads). |
| Celery unavailable | Synchronous optimisation still works; `async: true` fails at enqueue time. |

`/healthz` is process liveness. `/readyz` does a `SELECT 1` and a cache
round-trip, returning 503 with per-check details if either dependency is down.

## 11. Observability

- Every score is persisted with its feature vector and profile version.
- Every optimiser run stores inputs, objective, baseline, assigned count,
  runtime, and the chosen plan.
- `runtime_ms` is returned by the optimiser and persisted.
- DRF + Django logging is configured in `base.py`; `django.db.backends` is
  limited to warnings so query logs do not drown the console.
- Django admin exposes all marketplace and audit models for manual inspection.

## 12. Extension roadmap

1. **Min-cost flow with time windows.** Assignment currently ignores the
   driver's next available time after delivery. A time-expanded min-cost flow
   would chain loads into multi-leg routes.
2. **Learned weights.** Use completed assignments as labels and fit a logistic
   or pairwise ranking model; keep the current scorer as a fallback and
   baseline.
3. **Per-region cache epochs.** Reduce invalidation blast radius.
4. **HOS snapshots via CDC.** Stream ELD updates instead of polling a snapshot
   table.
5. **Reservation semantics.** Add a short-lived `held` status so a dispatcher
   can review a plan before committing it.
6. **Better lane statistics.** Replace the seeded median with a rolling
   time-window aggregate and confidence intervals.
