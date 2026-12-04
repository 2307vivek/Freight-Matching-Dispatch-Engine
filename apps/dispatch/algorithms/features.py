"""Feature extraction for the scoring model.

Every feature is normalised to the closed interval [0, 1] so a weighted sum
remains interpretable and weights can be tuned without rescaling.
"""

from __future__ import annotations

from datetime import timedelta

from apps.geo.distance import drive_minutes

from .types import DriverContext, LaneStats, LoadContext

DEFAULT_BENCHMARK_RATE_PER_MILE = 2.20
LANE_FAMILIARITY_SATURATION = 5.0
BACKHAUL_SATURATION = 20.0
RATE_UPSIDE_CAP = 1.5


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def compute_features(
    driver: DriverContext,
    load: LoadContext,
    *,
    deadhead_miles: float,
    lane_stats: LaneStats | None,
    lane_history_count: int,
    backhaul_count: int,
) -> dict[str, float]:
    """Return the raw normalised feature vector for a feasible pair."""
    # Rate attractiveness relative to the lane benchmark, capped at 1.5x.
    rpm = load.rate_usd / max(load.distance_miles, 1)
    benchmark = (
        lane_stats.median_rate_per_mile if lane_stats else DEFAULT_BENCHMARK_RATE_PER_MILE
    )
    benchmark = max(benchmark, 0.01)
    rate = clamp((rpm / benchmark) / RATE_UPSIDE_CAP)

    deadhead = clamp(1.0 - deadhead_miles / max(driver.max_deadhead_miles, 1))

    drive_remaining = max(driver.hos.drive_minutes_remaining if driver.hos else 0, 1)
    deadhead_drive = drive_minutes(deadhead_miles)
    # Soft penalty: long hauls consume the remaining shift even when the
    # driver can legally reach the pickup.
    shift_load = min(drive_minutes(deadhead_miles + load.distance_miles), drive_remaining)
    hos_fit = clamp(1.0 - shift_load / drive_remaining)
    if deadhead_drive > drive_remaining:  # pragma: no cover - constraint catches this
        hos_fit = 0.0

    # Arriving before the window opens means paid waiting time.
    assert driver.hos is not None
    eta = driver.hos.available_at + timedelta(minutes=drive_minutes(deadhead_miles))
    window_minutes = max(
        (load.pickup_window_end - load.pickup_window_start).total_seconds() / 60.0, 1.0
    )
    wait_minutes = max(0.0, (load.pickup_window_start - eta).total_seconds() / 60.0)
    window_fit = clamp(1.0 - wait_minutes / window_minutes)

    lane_familiarity = clamp(lane_history_count / LANE_FAMILIARITY_SATURATION)
    backhaul = clamp(backhaul_count / BACKHAUL_SATURATION)
    carrier_rating = clamp(driver.carrier_rating / 5.0)

    return {
        "rate": round(rate, 4),
        "deadhead": round(deadhead, 4),
        "hos_fit": round(hos_fit, 4),
        "window_fit": round(window_fit, 4),
        "lane_familiarity": round(lane_familiarity, 4),
        "backhaul": round(backhaul, 4),
        "carrier_rating": round(carrier_rating, 4),
    }
