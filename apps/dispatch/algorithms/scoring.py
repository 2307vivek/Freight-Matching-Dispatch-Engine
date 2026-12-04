"""Weighted scoring of driver/load pairs, with per-feature explanations."""

from __future__ import annotations

from datetime import timedelta

from apps.geo.distance import drive_minutes, road_miles

from .constraints import rejection_reason
from .features import compute_features
from .types import DriverContext, LaneStats, LoadContext, Rejection, ScoreResult

DEFAULT_WEIGHTS: dict[str, float] = {
    "rate": 0.30,
    "deadhead": 0.18,
    "hos_fit": 0.15,
    "window_fit": 0.12,
    "lane_familiarity": 0.10,
    "backhaul": 0.10,
    "carrier_rating": 0.05,
}

# Alternative profiles exposed so the API can demo weight sensitivity.
PROFILE_PRESETS: dict[str, dict[str, float]] = {
    "default": DEFAULT_WEIGHTS,
    "margin_first": {
        "rate": 0.45,
        "deadhead": 0.15,
        "hos_fit": 0.10,
        "window_fit": 0.08,
        "lane_familiarity": 0.07,
        "backhaul": 0.10,
        "carrier_rating": 0.05,
    },
    "hos_conservative": {
        "rate": 0.20,
        "deadhead": 0.15,
        "hos_fit": 0.30,
        "window_fit": 0.15,
        "lane_familiarity": 0.08,
        "backhaul": 0.07,
        "carrier_rating": 0.05,
    },
}


def normalise_weights(weights: dict[str, float] | None) -> dict[str, float]:
    if not weights:
        return dict(DEFAULT_WEIGHTS)
    merged = {key: float(weights.get(key, 0.0)) for key in DEFAULT_WEIGHTS}
    total = sum(merged.values())
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {key: round(value / total, 6) for key, value in merged.items()}


def score_pair(
    driver: DriverContext,
    load: LoadContext,
    *,
    lane_stats: LaneStats | None = None,
    lane_history_count: int = 0,
    backhaul_count: int = 0,
    weights: dict[str, float] | None = None,
) -> ScoreResult | Rejection:
    """Score one pair. Returns a Rejection when a hard constraint fails."""
    deadhead = road_miles(driver.lat, driver.lng, load.origin_lat, load.origin_lng)
    reason = rejection_reason(driver, load, deadhead_miles=deadhead)
    if reason is not None:
        return Rejection(driver_id=driver.id, load_id=load.id, reason=reason)

    features = compute_features(
        driver,
        load,
        deadhead_miles=deadhead,
        lane_stats=lane_stats,
        lane_history_count=lane_history_count,
        backhaul_count=backhaul_count,
    )
    applied = normalise_weights(weights)
    contributions = {
        key: round(applied[key] * features[key], 6) for key in applied
    }
    total = round(sum(contributions.values()), 6)

    assert driver.hos is not None
    eta = driver.hos.available_at + timedelta(minutes=drive_minutes(deadhead))
    return ScoreResult(
        driver_id=driver.id,
        load_id=load.id,
        score=total,
        features=features,
        contributions=contributions,
        deadhead_miles=round(deadhead, 2),
        drive_minutes=round(drive_minutes(deadhead + load.distance_miles), 2),
        eta_pickup=eta,
    )
