from __future__ import annotations

from datetime import timedelta

import pytest

from apps.dispatch.algorithms.constraints import rejection_reason
from apps.dispatch.algorithms.features import compute_features
from apps.dispatch.algorithms.scoring import (
    DEFAULT_WEIGHTS,
    normalise_weights,
    score_pair,
)
from apps.dispatch.algorithms.types import Rejection, ScoreResult
from tests.conftest import LOS_ANGELES, NOW, make_driver, make_hos, make_load


def test_feasible_pair_has_no_rejection():
    assert rejection_reason(make_driver(), make_load()) is None


def test_equipment_mismatch_is_rejected():
    reason = rejection_reason(make_driver(), make_load(equipment_required="reefer"))
    assert reason == "equipment_mismatch"


def test_capacity_is_enforced():
    reason = rejection_reason(make_driver(max_weight_lbs=10000), make_load(weight_lbs=30000))
    assert reason == "capacity_exceeded"


def test_hazmat_requires_endorsement_and_truck_capability():
    load = make_load(hazmat=True)
    assert rejection_reason(make_driver(), load) == "hazmat_not_certified"
    assert (
        rejection_reason(make_driver(hazmat_endorsed=True, hazmat_capable=False), load)
        == "hazmat_not_certified"
    )
    assert (
        rejection_reason(make_driver(hazmat_endorsed=True, hazmat_capable=True), load) is None
    )


def test_deadhead_limit():
    far_driver = make_driver(lat=LOS_ANGELES[0], lng=LOS_ANGELES[1], max_deadhead_miles=100)
    assert rejection_reason(far_driver, make_load()) == "deadhead_too_far"


def test_insufficient_drive_time_to_reach_pickup():
    far_driver = make_driver(
        lat=LOS_ANGELES[0],
        lng=LOS_ANGELES[1],
        max_deadhead_miles=3000,
        hos=make_hos(drive_minutes_remaining=60),
    )
    assert rejection_reason(far_driver, make_load()) == "insufficient_drive_time"


def test_pickup_window_missed():
    driver = make_driver(hos=make_hos(available_at=NOW + timedelta(hours=20)))
    assert rejection_reason(driver, make_load()) == "pickup_window_missed"


def test_features_are_normalised():
    driver = make_driver()
    load = make_load()
    features = compute_features(
        driver,
        load,
        deadhead_miles=10.0,
        lane_stats=None,
        lane_history_count=0,
        backhaul_count=0,
    )
    assert set(features) == set(DEFAULT_WEIGHTS)
    assert all(0.0 <= value <= 1.0 for value in features.values())


def test_contributions_sum_to_score_and_respect_weights():
    result = score_pair(make_driver(), make_load())
    assert isinstance(result, ScoreResult)
    assert result.score == pytest.approx(sum(result.contributions.values()), abs=1e-6)
    assert result.score == pytest.approx(
        sum(DEFAULT_WEIGHTS[key] * result.features[key] for key in DEFAULT_WEIGHTS),
        abs=1e-5,
    )


def test_higher_rate_scores_higher_all_else_equal():
    cheap = score_pair(make_driver(), make_load(rate_usd=240))
    rich = score_pair(make_driver(), make_load(rate_usd=480))
    assert isinstance(cheap, ScoreResult) and isinstance(rich, ScoreResult)
    assert rich.score > cheap.score
    assert rich.contributions["rate"] > cheap.contributions["rate"]


def test_infeasible_pair_returns_rejection():
    result = score_pair(make_driver(), make_load(equipment_required="flatbed"))
    assert isinstance(result, Rejection)
    assert result.reason == "equipment_mismatch"


def test_normalise_weights_defaults_and_scaling():
    assert normalise_weights(None) == DEFAULT_WEIGHTS
    scaled = normalise_weights({"rate": 2, "deadhead": 2})
    assert scaled["rate"] == pytest.approx(0.5)
    assert scaled["deadhead"] == pytest.approx(0.5)
    assert sum(scaled.values()) == pytest.approx(1.0)
