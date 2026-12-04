# ADR 0003: Hungarian assignment with idle columns

## Status
Accepted.

## Context
Greedy assignment is easy to explain but can make globally poor trades: taking
the single best pair can block two slightly worse pairs that sum higher. The
project needs a credible optimal baseline for comparison.

## Decision
Implement both planners over the same sparse score matrix:

- `greedy_plan`: sort by `(-score, driver_id, load_id)` and take
  non-conflicting pairs.
- `optimal_plan`: build a dense cost matrix and solve with
  `scipy.optimize.linear_sum_assignment`.

Append one private zero-cost "stay idle" column per driver. Without them, a
maximum-cardinality assignment can force a driver onto a zero-value pair and
score worse than greedy. Drop idle/infeasible/zero-score pairs after solving.

## Consequences
- The optimal objective is always ≥ greedy's, which a Hypothesis property test
  asserts.
- The solver is `O(n³)` on a padded matrix; the service caps batches at 200
  drivers.
- Ties are deterministic because driver/load ids are sorted before matrix
  construction and output is emitted in stable order.
- On dense synthetic markets the gain is often small; the API reports it
  honestly rather than overselling the optimiser.
