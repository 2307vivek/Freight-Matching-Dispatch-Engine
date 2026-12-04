# Performance

All numbers below are from a local Windows machine, not a tuned server. They are
useful for relative comparisons and for showing that the hot paths are bounded;
they are not capacity-planning figures.

## Environment

| Item | Value |
| --- | --- |
| CPU | AMD Ryzen 5 7430U (6 cores / 12 threads) |
| RAM | 15.4 GB |
| OS | Windows |
| Python | 3.13.18 (via `uv`) |
| PostgreSQL | 17.12, localhost |
| Redis | 8.12, localhost |
| Dataset | 1,000 drivers, 10,000 posted loads, 4,000 historical loads, 60 carriers, 200 shippers, ~1,058 lanes |

Every benchmark runs in a fresh Python process, clears the Redis cache, and
uses `persist=False` for optimisations so audit writes do not distort the
dispatch loop.

## Recommendations

30 available drivers with trucks, `k=10`, cold cache versus warm cache. A cold
call is a cache miss that also populates Redis; a warm call is a true hit.

| Metric | Cold | Cached |
| --- | ---: | ---: |
| p50 | 34.5 ms | 2.1 ms |
| p95 | 62.8 ms | 2.4 ms |
| max | 152.5 ms | — |
| SQL statements | 11 | 0 |
| Redis reads | 2 | 2 |
| Redis writes | 1 | 0 |

The p95 outlier comes from a shared local Redis/PostgreSQL and Python garbage
collection on a laptop; the p50 is the more stable signal. The warm path is
roughly **16× faster** at the median.

Reproduce:

```bash
uv run python benchmarks/benchmark.py --drivers 30 --optimize-sizes 25 50 100 200
```

### Query budget

A cold recommendation issues 11 statements outside a test transaction:

1. active scoring profile
2. driver
3. truck
4. candidate loads (one query regardless of volume)
5. latest HOS snapshots
6. lane statistics
7. lane history
8. backhaul counts
9. `BEGIN` (bulk insert transaction)
10. `ScoringRun` bulk insert
11. `COMMIT`

Inside pytest's per-test transaction the explicit `BEGIN`/`COMMIT` disappear,
so the performance test asserts **9**. The candidate-load query is bounded by
the bounding box and a 200-row limit, so statement count does not grow with
marketplace size.

## Batch optimisation

End-to-end service call, including candidate generation, context building,
scoring, greedy planning, Hungarian planning, and response serialisation.

| Drivers | Candidate loads | Feasible pairs | Assigned | Greedy objective | Optimal objective | Gain | Runtime |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 25 | 760 | 1,039 | 25 | 14.8827 | 14.9016 | 0.127% | 318 ms |
| 50 | 1,001 | 2,086 | 50 | 29.4971 | 29.5101 | 0.044% | 683 ms |
| 100 | 1,347 | 4,159 | 100 | 58.1065 | 58.1685 | 0.107% | 1,187 ms |
| 200 | 1,591 | 8,281 | 200 | 111.7366 | 112.4884 | 0.673% | 2,400 ms |

The 200-driver request is capped by `MAX_OPTIMIZE_DRIVERS = 200`. It evaluates
8,281 feasible pairs; most of the runtime is Python feature computation, not
the solver.

### Query budget

Single-driver optimisation issues 8 queries:

1. active profile
2. drivers
3. trucks
4. HOS snapshots
5. candidate loads for that driver
6. lane statistics
7. lane history
8. backhaul counts

One candidate query is issued **per driver** (bounded at 200). There are no
per-candidate queries, so the cost grows with the number of drivers, not with
the number of loads in the marketplace.

## Solver microbenchmark

Synthetic matrix, 5% density, scores uniform in `[0, 1]`, median of 5 rounds.
This isolates greedy scanning and the Hungarian solve from Django and the
database.

| Drivers | Loads | Feasible pairs | Greedy | Optimal | Mean optimality gap |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 50 | 400 | 938 | 0.9 ms | 1.3 ms | 0.163% |
| 100 | 800 | 3,959 | 5.0 ms | 3.4 ms | 0.039% |
| 200 | 1,600 | 16,005 | 21.7 ms | 15.3 ms | 0.038% |
| 400 | 3,200 | 63,688 | 111.4 ms | 74.3 ms | 0.035% |

At these sizes the Hungarian solver is **faster than the greedy baseline**
because greedy sorts every feasible pair (`O(P log P)`) while the padded
assignment matrix is dense but small. The optimality gap is small on dense
random markets — many near-equivalent choices exist — which is why the API
reports the gain rather than assuming it is large.

The adversarial 2×2 unit test is the counterexample: greedy scores `0.9`, the
optimal plan scores `1.5` (**+66.7%**). Real markets can look more like the
adversarial case when a few high-value loads cluster near a few drivers.

Reproduce:

```bash
uv run python benchmarks/solver_benchmark.py
```

## Cache behaviour

- Key: `dispatch:recs:{epoch}:{profile}@{version}:{driver_id}:{k}`
- TTL: 300 seconds
- Invalidation: one `INCR` on the epoch key

`recommend_loads(..., use_cache=False)` bypasses both reads and writes. This is
intentional: it is the "always fresh" path used by tests and debugging. The
benchmark's cold pass uses `use_cache=True` on a cleared cache so it measures a
miss that populates Redis.

`warm_recommendations` bumps the epoch before warming, then writes the new
payloads. Bumping afterward would invalidate the keys it just created.

## k6 smoke test

Start the server, then:

```bash
k6 run benchmarks/k6_smoke.js

# 10 virtual users, 30 s, cached path
VUS=10 DURATION=30s k6 run benchmarks/k6_smoke.js

# force cold recommendations
COLD=1 k6 run benchmarks/k6_smoke.js
```

Thresholds:

- `http_req_failed < 1%`
- recommendation p95 `< 300 ms`
- optimisation p95 `< 10 s`

The script logs in with the seeded demo user, exercises the public
recommendation endpoint, and makes one authenticated optimisation request. It
is a smoke test, not a saturation benchmark: SQLite-style local runs and a
single Celery-less process will bottleneck long before a production stack.

## What would change at production scale

| Bottleneck | Mitigation |
| --- | --- |
| Scoring every pair in Python | Vectorise features with NumPy, or precompute lane/backhaul aggregates |
| Candidate query per driver | Batch bounding boxes with a single `UNION ALL`/`VALUES` join, or precompute driver→load candidate sets in Redis |
| Global cache epoch | Per-region/per-driver epochs or short-lived cache keys with versioned invalidation |
| `ScoringRun` write amplification | Sample audit rows, or write to a partitioned/append-only table |
| Hungarian `O(n³)` | Keep the 200-driver cap, shard by region, or use min-cost flow with sparsification |
| HOS snapshot scan | `DISTINCT ON`/window query or a materialised latest-HOS table |
