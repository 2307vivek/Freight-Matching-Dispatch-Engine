"""Hard feasibility rules applied before any pair can be scored."""

from __future__ import annotations

from datetime import timedelta

from apps.geo.distance import drive_minutes, road_miles

from .types import DriverContext, LoadContext

# Time budget for paperwork, inspection and hooking up a trailer.
PICKUP_OVERHEAD_MINUTES = 30.0


def rejection_reason(
    driver: DriverContext,
    load: LoadContext,
    *,
    deadhead_miles: float | None = None,
) -> str | None:
    """Return a machine-readable reason the pair is infeasible, or None."""
    if driver.status != "available":
        return "driver_unavailable"
    if driver.hos is None:
        return "missing_hos"
    if driver.equipment_type != load.equipment_required:
        return "equipment_mismatch"
    if load.weight_lbs > driver.max_weight_lbs:
        return "capacity_exceeded"
    if load.hazmat and not (driver.hazmat_endorsed and driver.hazmat_capable):
        return "hazmat_not_certified"

    if deadhead_miles is None:
        deadhead_miles = road_miles(driver.lat, driver.lng, load.origin_lat, load.origin_lng)
    if deadhead_miles > driver.max_deadhead_miles:
        return "deadhead_too_far"

    # Hours of service gate applies to reaching the pickup. Once loaded, the
    # driver can take mandated rest breaks, so total haul length is a soft
    # penalty in the scoring model rather than a hard rejection.
    deadhead_drive = drive_minutes(deadhead_miles)
    if deadhead_drive > driver.hos.drive_minutes_remaining:
        return "insufficient_drive_time"
    if deadhead_drive + PICKUP_OVERHEAD_MINUTES > driver.hos.duty_minutes_remaining:
        return "insufficient_duty_time"

    eta = driver.hos.available_at + timedelta(minutes=deadhead_drive)
    if eta > load.pickup_window_end:
        return "pickup_window_missed"
    return None


def is_feasible(driver: DriverContext, load: LoadContext) -> bool:
    return rejection_reason(driver, load) is None
