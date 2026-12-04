from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st

from apps.dispatch.algorithms.optimizer import (
    compare_plans,
    greedy_plan,
    optimal_plan,
)


def test_optimal_beats_greedy_on_adversarial_matrix():
    # Greedy grabs d1/l1 (0.9) first, leaving d2 with only l2 (0.0).
    # Optimal trades 0.1 on the first pair for 0.8 on the second.
    scores = {
        (1, 10): 0.9,
        (1, 11): 0.8,
        (2, 10): 0.7,
        (2, 11): 0.0,
    }
    comparison = compare_plans(scores, [1, 2], [10, 11])
    assert comparison.optimal.objective == pytest.approx(1.5)
    assert comparison.greedy.objective == pytest.approx(0.9)
    assert comparison.objective_gain == pytest.approx(0.6)
    assert comparison.relative_gain == pytest.approx(0.6 / 0.9)


def test_rectangular_matrix_more_loads_than_drivers():
    scores = {(1, 10): 0.4, (1, 11): 0.9, (2, 10): 0.8, (2, 11): 0.2}
    plan = optimal_plan(scores, [1, 2], [10, 11, 12])
    assert plan.assigned_count == 2
    assert plan.objective == pytest.approx(1.7)
    assert 12 in plan.unassigned_load_ids


def test_empty_inputs_are_safe():
    plan = optimal_plan({}, [], [])
    assert plan.assigned_count == 0
    assert plan.objective == 0.0


@hyp_settings(max_examples=25, deadline=None)
@given(
    pairs=st.dictionaries(
        keys=st.tuples(
            st.integers(min_value=1, max_value=4),
            st.integers(min_value=10, max_value=13),
        ),
        values=st.floats(min_value=0, max_value=1, allow_nan=False, allow_infinity=False),
        max_size=12,
    )
)
def test_optimizer_invariants(pairs):
    driver_ids = sorted({driver_id for driver_id, _ in pairs})
    load_ids = sorted({load_id for _, load_id in pairs})
    optimal = optimal_plan(pairs, driver_ids, load_ids)
    greedy = greedy_plan(pairs, driver_ids, load_ids)

    assert optimal.objective >= greedy.objective - 1e-9
    assigned_drivers = [pair.driver_id for pair in optimal.pairs]
    assigned_loads = [pair.load_id for pair in optimal.pairs]
    assert len(assigned_drivers) == len(set(assigned_drivers))
    assert len(assigned_loads) == len(set(assigned_loads))
    for pair in optimal.pairs:
        assert (pair.driver_id, pair.load_id) in pairs
        assert pair.score == pytest.approx(pairs[(pair.driver_id, pair.load_id)])
    assert optimal.assigned_count <= min(len(driver_ids), len(load_ids))
