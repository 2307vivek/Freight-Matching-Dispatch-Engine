# ADR 0001: Keep the matching algorithms pure

## Status
Accepted.

## Context
The scoring and assignment logic is the part of the project most likely to be
reviewed, tested, and changed. Coupling it to Django models would make unit
tests slow, encourage hidden queries, and make it hard to reuse the logic in a
worker or a notebook.

## Decision
Put constraints, features, scoring, and the optimiser in
`apps/dispatch/algorithms/` and pass frozen dataclasses
(`DriverContext`, `LoadContext`, `HOSState`) across the boundary. The package
imports only the standard library, NumPy, and SciPy. ORM translation lives in
`selectors.py`.

## Consequences
- The algorithm suite runs without a database and is fast.
- The boundary is explicit: adding a feature means extending the dataclasses
  and the selector mapping in one place.
- Slightly more mapping code than passing model instances directly.
- The algorithm package can be benchmarked in isolation
  (`benchmarks/solver_benchmark.py`).
