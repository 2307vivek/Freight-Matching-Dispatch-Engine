"""Batch assignment: greedy baseline vs. optimal Hungarian assignment.

The score matrix is sparse in practice - infeasible pairs are simply absent -
so it is materialised with a sentinel cost for the solver.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
from scipy.optimize import linear_sum_assignment

from .types import Plan, PlanPair

ScoreMatrix = dict[tuple[int, int], float]

INFEASIBLE_COST = 1_000.0


@dataclass(frozen=True, slots=True)
class PlanComparison:
    optimal: Plan
    greedy: Plan
    objective_gain: float
    coverage_gain: int

    @property
    def relative_gain(self) -> float:
        if self.greedy.objective <= 0:
            return 0.0
        return (self.optimal.objective - self.greedy.objective) / self.greedy.objective


def greedy_plan(
    scores: ScoreMatrix,
    driver_ids: Iterable[int],
    load_ids: Iterable[int],
) -> Plan:
    """Assign highest-scoring feasible pairs first (fast, not optimal)."""
    driver_ids = tuple(driver_ids)
    load_ids = tuple(load_ids)
    ordered = sorted(
        ((score, driver_id, load_id) for (driver_id, load_id), score in scores.items()),
        key=lambda item: (-item[0], item[1], item[2]),
    )
    used_drivers: set[int] = set()
    used_loads: set[int] = set()
    pairs: list[PlanPair] = []

    for score, driver_id, load_id in ordered:
        if score <= 0:
            continue
        if driver_id in used_drivers or load_id in used_loads:
            continue
        used_drivers.add(driver_id)
        used_loads.add(load_id)
        pairs.append(PlanPair(driver_id=driver_id, load_id=load_id, score=score))

    return _build_plan(pairs, driver_ids, load_ids)


def optimal_plan(
    scores: ScoreMatrix,
    driver_ids: Iterable[int],
    load_ids: Iterable[int],
) -> Plan:
    """Maximise total score using the Hungarian algorithm (scipy)."""
    driver_ids = tuple(driver_ids)
    load_ids = tuple(load_ids)
    if not driver_ids or not load_ids or not scores:
        return _build_plan([], driver_ids, load_ids)

    driver_index = {driver_id: i for i, driver_id in enumerate(driver_ids)}
    load_index = {load_id: j for j, load_id in enumerate(load_ids)}
    matrix = np.full((len(driver_ids), len(load_ids)), np.nan, dtype=float)
    for (driver_id, load_id), score in scores.items():
        matrix[driver_index[driver_id], load_index[load_id]] = score

    feasible = ~np.isnan(matrix)
    real_cost = np.where(feasible, -np.nan_to_num(matrix, nan=0.0), INFEASIBLE_COST)
    # One private "stay idle" column per driver: the solver may leave a driver
    # unassigned instead of forcing a zero-value pair, which keeps it strictly
    # at least as good as the greedy baseline.
    idle_cost = np.zeros((len(driver_ids), len(driver_ids)), dtype=float)
    cost = np.hstack([real_cost, idle_cost])
    row_ind, col_ind = linear_sum_assignment(cost)

    pairs: list[PlanPair] = []
    for row, col in zip(row_ind, col_ind, strict=True):
        if col >= len(load_ids):
            continue  # driver left idle
        if not feasible[row, col]:
            continue
        score = float(matrix[row, col])
        if score <= 0:
            continue
        pairs.append(PlanPair(driver_id=driver_ids[row], load_id=load_ids[col], score=score))

    return _build_plan(pairs, driver_ids, load_ids)


def compare_plans(
    scores: ScoreMatrix,
    driver_ids: Iterable[int],
    load_ids: Iterable[int],
) -> PlanComparison:
    driver_ids = tuple(driver_ids)
    load_ids = tuple(load_ids)
    optimal = optimal_plan(scores, driver_ids, load_ids)
    greedy = greedy_plan(scores, driver_ids, load_ids)
    return PlanComparison(
        optimal=optimal,
        greedy=greedy,
        objective_gain=round(optimal.objective - greedy.objective, 6),
        coverage_gain=optimal.assigned_count - greedy.assigned_count,
    )


def _build_plan(
    pairs: list[PlanPair], driver_ids: tuple[int, ...], load_ids: tuple[int, ...]
) -> Plan:
    assigned_drivers = {pair.driver_id for pair in pairs}
    assigned_loads = {pair.load_id for pair in pairs}
    objective = round(sum(pair.score for pair in pairs), 6)
    return Plan(
        pairs=tuple(pairs),
        objective=objective,
        assigned_count=len(pairs),
        unassigned_driver_ids=tuple(d for d in driver_ids if d not in assigned_drivers),
        unassigned_load_ids=tuple(load_id for load_id in load_ids if load_id not in assigned_loads),
    )
