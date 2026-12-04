# Freight Match & Dispatch Engine

A constraint-aware freight marketplace backend: it ranks loads for each driver,
explains every recommendation, and solves batch driver/load assignment as a
global optimisation problem instead of a first-come-first-served free-for-all.

Built as a portfolio project for backend / algorithmic-systems roles, with an
emphasis on **explainable scoring**, **optimal assignment**, **transactional
correctness**, and **measurable performance** rather than CRUD volume.

---

## What it does

- **Scores driver/load pairs** with seven normalised features and versioned
  weights, returning per-feature contributions for every result.
- **Filters hard constraints first**: equipment, weight, hazmat endorsement,
  deadhead radius, hours of service to reach pickup, and pickup window.
- **Optimises a whole batch** with the Hungarian algorithm
  (`scipy.optimize.linear_sum_assignment`) and reports the objective delta
  against a greedy baseline.
- **Prevents double-booking** with PostgreSQL partial unique constraints plus
  `SELECT ... FOR UPDATE`, and supports idempotent assignment requests.
- **Caches recommendations** in Redis with epoch-based invalidation, and exposes
  Celery tasks for warming, expiry sweeps, and async optimisation.
- **Explains and audits** every score through `ScoringRun` and `OptimizerRun`
  records.
- **Ships a realistic seed**: 1,000 drivers, 10,000 posted loads, 4,000
  completed historical loads, 60 carriers, 200 shippers, and 1,000+ lanes.

---

## Architecture

```text
HTTP / DRF views
      │
      ▼
services.py ──────────────► cache.py (Redis, epoch invalidation)
      │                         ▲
      ▼                         │
selectors.py (ORM reads)        │
      │                         │
      ▼                         │
algorithms/ (pure Python)  tasks.py (Celery)
  types.py
  constraints.py
  features.py
  scoring.py
  optimizer.py
      │
      ▼
PostgreSQL 17
```

The algorithm package imports **no Django code**. It operates on frozen
dataclasses (`DriverContext`, `LoadContext`, `HOSState`) so the matching logic
can be unit-tested, benchmarked, and reused independently of the ORM.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for request flows, the data
model, and the assignment transaction in detail.

---

## Scoring model

Every feature is normalised to `[0, 1]`, then combined as a weighted sum:

```text
score = Σ weight_i × feature_i
```

| Feature | Weight | Intuition |
| --- | ---: | --- |
| `rate` | 0.30 | Rate per mile relative to the lane benchmark |
| `deadhead` | 0.18 | Closer pickup is better |
| `hos_fit` | 0.15 | Remaining shift versus total drive time |
| `window_fit` | 0.12 | Avoid arriving long before the pickup window |
| `lane_familiarity` | 0.10 | Completed loads on the same state pair |
| `backhaul` | 0.10 | Posted loads near the destination (next-load potential) |
| `carrier_rating` | 0.05 | Carrier reliability |

Weights live in `ScoringProfile.weights` (JSONB) and are versioned, so a
dispatcher can activate a different profile without a deploy. Three presets are
seeded: `default`, `margin_first`, and `hos_conservative`. Weights are
renormalised at read time, so a partially specified profile still behaves
sensibly.

Every API response includes both the raw `features` and the
`contributions` (`weight × feature`) that sum to the score.

---

## Assignment optimisation

Two planners are implemented over the same score matrix:

1. **Greedy** — assign the highest-scoring feasible pair first, then the next,
   skipping used drivers and loads. Fast, order-dependent, and not optimal.
2. **Optimal** — pad the matrix with one private "stay idle" column per driver
   and solve with `linear_sum_assignment`. The idle columns let the solver
   leave a driver unassigned instead of forcing a zero-value pair, so the
   optimal plan is always at least as good as greedy.

Tie-breaks are deterministic: greedy sorts by `(-score, driver_id, load_id)`,
and solver output is emitted in stable driver/load order. The API returns both
plans, the objective gain, relative gain, coverage gain, and runtime.

On random synthetic data the gain is usually small because many feasible
alternatives exist. On adversarial matrices the difference is large: the test
suite includes a 2×2 case where greedy scores `0.9` and the optimal plan scores
`1.5` (**+66.7%**). The comparison endpoint makes that trade-off visible instead
of asserting that "optimal" is always dramatically better.

---

## Correctness under concurrency

Double-booking is prevented at two levels:

- **Database** — partial unique constraints on `Assignment(load)` and
  `Assignment(driver)` where `status IN ('active', 'in_transit')`. History rows
  remain unconstrained.
- **Transaction** — `assign_load()` locks the load and driver rows with
  `select_for_update()`, re-checks status and hard constraints, creates the
  assignment, and updates both statuses inside one atomic block.

The integration suite runs six threads racing to assign the same load and
asserts exactly one succeeds. `Idempotency-Key` (or a body field) returns the
original assignment on replay instead of creating a second row.

---

## Stack

- Python 3.13, Django 5.2, Django REST Framework
- PostgreSQL 17 (native binaries for local dev; `postgres:17-alpine` in Compose)
- Redis 8 for cache + Celery broker/result backend
- Celery for async optimisation, recommendation warming, and stale-load sweeps
- `scipy` / `numpy` for the Hungarian solver
- `drf-spectacular` for OpenAPI 3 + Swagger UI
- Gunicorn + WhiteNoise for the container image
- Docker Compose for a local production-style stack
- `pytest`, `pytest-django`, `hypothesis`, `factory-boy`
- `ruff` for linting

The native `uv` setup is the primary development path; the Docker stack is
optional and documented in [docs/DOCKER.md](docs/DOCKER.md).

---

## Quickstart

### Prerequisites

- PostgreSQL 17 reachable at `127.0.0.1:5432`
- Redis reachable at `127.0.0.1:6379`
- Python 3.13 (the project uses `uv`)

### Setup

```bash
# 1. Install dependencies and create .venv
uv sync

# 2. Create the database (if it does not exist)
#    createdb -h 127.0.0.1 -U postgres freight_match

# 3. Configure environment
cp .env.example .env
# edit DATABASE_URL / REDIS_URL if your ports or credentials differ

# 4. Migrate and seed
uv run python manage.py migrate
uv run python manage.py seed_demo --reset

# 5. Run
uv run python manage.py runserver
```

Open:

- Swagger UI: <http://127.0.0.1:8000/api/docs/>
- Health: <http://127.0.0.1:8000/healthz>
- Readiness (DB + cache): <http://127.0.0.1:8000/readyz>
- Admin: <http://127.0.0.1:8000/admin/> (`demo@example.com` / `demo12345`)

The seed command is deterministic for a given `--seed` and clears the cache
after writing, so stale recommendations cannot survive a reseed.

### Celery (optional)

```bash
# Terminal 2
uv run celery -A config worker -l info

# Terminal 3
uv run celery -A config beat -l info
```

The codebase is intentionally usable without Celery: synchronous optimisation
is the default, and `CELERY_TASK_ALWAYS_EAGER=True` makes tasks run inline in
tests.

### Docker

A production-style Compose stack is included: PostgreSQL, Redis, Gunicorn,
a Celery worker, and beat. Docker is optional and not required for local
development.

```bash
cp .env.docker.example .env.docker
# replace DJANGO_SECRET_KEY in .env.docker first
docker compose --env-file .env.docker up --build -d

# first run only: load the demo marketplace
docker compose --env-file .env.docker run --rm web \
  python manage.py seed_demo --reset

curl http://localhost:8000/readyz
```

The `web` container waits for a one-shot `migrate` service, collects static
files into WhiteNoise, then starts Gunicorn. Seed data is never created
automatically. See [docs/DOCKER.md](docs/DOCKER.md) for logs, teardown,
troubleshooting, and the production limitations of this local stack.

---

## API examples

Public reads, JWT for writes.

```bash
# Login
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/token/ \
  -H 'Content-Type: application/json' \
  -d '{"email":"demo@example.com","password":"demo12345"}' | jq -r .access)

# Rank loads for driver 1, with feature explanations
curl -s "http://127.0.0.1:8000/api/v1/drivers/1/recommendations/?k=5" | jq

# Explain one driver/load pair
curl -s "http://127.0.0.1:8000/api/v1/loads/8032/score-breakdown/?driver=1" | jq

# Batch optimisation: greedy vs optimal
curl -s -X POST http://127.0.0.1:8000/api/v1/dispatch/optimize/ \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"driver_ids":[1,2,3,4,5]}' | jq

# Async optimisation (Celery)
curl -s -X POST http://127.0.0.1:8000/api/v1/dispatch/optimize/ \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"driver_ids":[1,2,3,4,5],"async":true}' | jq

# Assign a feasible load; replaying the key returns the same assignment
curl -s -X POST http://127.0.0.1:8000/api/v1/assignments/ \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: demo-assignment-1" \
  -H 'Content-Type: application/json' \
  -d '{"load":8032,"driver":1}' | jq
```

Errors are structured:

```json
{"error": "deadhead_too_far", "detail": "Driver 1 cannot take load 1: deadhead_too_far"}
```

### API surface

| Endpoint | Purpose |
| --- | --- |
| `GET /api/v1/drivers/{id}/recommendations/?k=` | Rank feasible loads with explanations |
| `GET /api/v1/loads/{id}/score-breakdown/?driver=` | Explain one pair (or its rejection) |
| `POST /api/v1/dispatch/optimize/` | Greedy vs optimal batch plan; `async: true` queues Celery |
| `GET /api/v1/tasks/{task_id}/` | Async task status/result |
| `POST /api/v1/assignments/` | Atomic assignment with idempotency key |
| `POST /api/v1/assignments/{id}/cancel/` | Release load and driver |
| `GET/POST /api/v1/{carriers,drivers,trucks,hos,shippers,lanes,loads,bids}/` | Marketplace CRUD |
| `GET /api/v1/{scoring-runs,optimizer-runs,profiles}/` | Audit trail and weight profiles |
| `POST /api/v1/auth/token/` | JWT access/refresh |

---

## Tests

```bash
uv run pytest                 # 40 tests
uv run pytest -m perf         # query-count invariants
uv run ruff check .
```

Coverage highlights:

- Constraint rules: equipment, capacity, hazmat, deadhead, HOS, pickup window.
- Scoring invariants: features normalised, contributions sum to the score,
  higher rate wins all else equal.
- Optimizer: greedy-vs-optimal adversarial case, rectangular matrices, empty
  inputs, and Hypothesis-generated invariants (optimal never worse than greedy,
  no duplicate assignment, scores come from the input matrix).
- Services: ranking, caching, breakdown, idempotency, cancel/release, expired
  loads, cache invalidation on assignment, and a 6-thread concurrent assignment
  race.
- Tasks: stale-load expiry, recommendation warming, and stale-assignment
  cleanup (including releasing the load and driver).
- API: public recommendations, auth-gated optimisation, assignment idempotency,
  OpenAPI schema, and health/readiness.
- Performance: exact query budgets for recommendation and optimisation paths.

---

## Benchmarks

Local run: AMD Ryzen 5 7430U, 15.4 GB RAM, Windows, PostgreSQL 17 and Redis 8
on localhost. Dataset: 1,000 drivers / 10,000 posted loads / 4,000 historical
assignments.

| Metric | Result |
| --- | ---: |
| Recommendation cold p50 | 34 ms |
| Recommendation cold p95 | 63 ms |
| Recommendation cached p50 | 2.1 ms |
| Queries per cold recommendation | 11 |
| Optimise 50 drivers | 0.7 s |
| Optimise 200 drivers | 2.4 s |
| Queries per single-driver optimisation | 8 |

The 200-driver run evaluates 1,591 candidate loads and 8,281 feasible pairs.
See [docs/PERFORMANCE.md](docs/PERFORMANCE.md) for the full methodology, the
cache-hit path, and k6 smoke-test instructions.

Reproduce with:

```bash
uv run python benchmarks/benchmark.py --drivers 30 --optimize-sizes 25 50 100 200
```

---

## Project layout

```text
apps/
  accounts/      custom email user + JWT identity
  core/          abstract timestamped model
  fleet/         Carrier, Driver, Truck, HOSSnapshot
  freight/       Shipper, Lane, Load
  dispatch/      ScoringProfile, Bid, Assignment, ScoringRun, OptimizerRun
    algorithms/  pure constraint/feature/scoring/optimizer package
    selectors.py ORM reads
    services.py  orchestration + transactions
    cache.py     Redis epoch cache
    tasks.py     Celery jobs
  geo/           haversine, road-mile and drive-time helpers, city data
  api/           DRF serializers, viewsets, custom actions
  ops/           healthz / readyz
config/
  settings/      base / dev / test / prod split
  api_urls.py    router + auth + optimisation routes
tests/           unit, property-based, service, API, concurrency, perf
benchmarks/      reproducible benchmark + k6 smoke script
docs/            architecture, performance, Docker, ADRs
Dockerfile       multi-stage Gunicorn image
compose.yaml     Postgres, Redis, migrate, web, worker, beat
```

---

## Design decisions

- **Hard constraints before scores.** An attractive rate never overrides an
  equipment or HOS violation.
- **Explainability as a first-class output.** Every recommendation carries its
  feature vector and weighted contributions; `ScoringRun` stores them for audit.
- **Database-enforced invariants.** Partial unique constraints make
  double-booking impossible even if application logic regresses.
- **Pure algorithms.** The matching layer has no ORM dependency, which keeps
  tests fast and makes the code portable.
- **Versioned weights.** Scoring profiles are data, not code; changes are
  auditable and reversible.
- **Cache invalidation by epoch.** A single Redis counter invalidates every
  recommendation when loads or assignments change, avoiding per-key scans.
- **Honest optimisation framing.** The API reports greedy and optimal side by
  side, including the cases where the gain is small.

Known trade-offs and extension points (min-cost flow with time windows, learned
weights, per-driver cache epochs, snapshot/CDC for HOS) are documented in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and the
[ADR index](docs/adr/README.md).
