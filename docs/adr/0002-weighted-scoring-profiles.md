# ADR 0002: Weighted additive scoring with versioned profiles

## Status
Accepted.

## Context
Dispatchers need to understand why a load was recommended and need to change
priorities (margin versus hours of service, for example) without a deploy. A
black-box model would be hard to explain and hard to audit.

## Decision
Score each pair as a weighted sum of seven normalised features. Store weights
in `ScoringProfile.weights` (JSONB) with a `name` and `version`. Renormalise
weights at read time so partial profiles are safe. Return both the raw feature
vector and the weighted contributions, and persist them in `ScoringRun` with
the profile key.

## Consequences
- Every recommendation is explainable and reproducible.
- Weight changes are data changes, auditable and reversible.
- The model is linear; interactions between features (for example, rate ×
  deadhead) are not represented. A learned or pairwise model can be added
  later using the current scorer as a baseline.
- Audit rows grow with recommendation traffic; retention/partitioning is a
  production concern.
