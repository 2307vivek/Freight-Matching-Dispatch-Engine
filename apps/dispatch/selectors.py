"""All database reads used by the dispatch engine.

Keeping queries here makes it easy to audit N+1 behaviour and to tune the
hot paths without touching business logic.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from django.db.models import Count, Q

from apps.fleet.models import Driver, DriverStatus, HOSSnapshot, Truck
from apps.freight.models import Load, LoadStatus
from apps.geo.distance import bounding_box, road_miles

from .algorithms.types import DriverContext, HOSState, LaneStats, LoadContext
from .models import Assignment, AssignmentStatus, ScoringProfile

CANDIDATE_FIELDS = (
    "id",
    "origin_lat",
    "origin_lng",
    "dest_lat",
    "dest_lng",
    "origin_state",
    "dest_state",
    "pickup_window_start",
    "pickup_window_end",
    "weight_lbs",
    "equipment_required",
    "hazmat",
    "rate_usd",
    "distance_miles",
)


def latest_hos_by_driver(driver_ids: Iterable[int]) -> dict[int, HOSSnapshot]:
    """Return the newest HOS snapshot for each driver in one query.

    ``DISTINCT ON`` is PostgreSQL-specific and keeps the transfer size bounded
    by the number of drivers instead of the number of historical snapshots.
    """
    rows = (
        HOSSnapshot.objects.filter(driver_id__in=driver_ids)
        .order_by("driver_id", "-recorded_at")
        .distinct("driver_id")
        .values(
            "driver_id",
            "drive_minutes_remaining",
            "duty_minutes_remaining",
            "available_at",
        )
    )
    latest: dict[int, HOSSnapshot] = {}
    for row in rows:
        latest[row["driver_id"]] = HOSSnapshot(
            driver_id=row["driver_id"],
            drive_minutes_remaining=row["drive_minutes_remaining"],
            duty_minutes_remaining=row["duty_minutes_remaining"],
            available_at=row["available_at"],
        )
    return latest


def driver_contexts(
    driver_ids: Iterable[int],
    *,
    drivers: Iterable[Driver] | None = None,
    trucks: dict[int, Truck] | None = None,
) -> dict[int, DriverContext]:
    driver_ids = tuple(driver_ids)
    if not driver_ids:
        return {}

    driver_rows = (
        list(drivers)
        if drivers is not None
        else list(Driver.objects.select_related("carrier").filter(id__in=driver_ids))
    )
    if trucks is None:
        trucks = {
            truck.driver_id: truck
            for truck in Truck.objects.filter(driver_id__in=driver_ids)
        }
    hos_by_driver = latest_hos_by_driver(driver_ids)

    contexts: dict[int, DriverContext] = {}
    for driver in driver_rows:
        truck = trucks.get(driver.id)
        hos = hos_by_driver.get(driver.id)
        contexts[driver.id] = DriverContext(
            id=driver.id,
            carrier_id=driver.carrier_id,
            lat=driver.current_lat,
            lng=driver.current_lng,
            home_state=driver.home_state,
            status=driver.status,
            max_deadhead_miles=driver.max_deadhead_miles,
            hazmat_endorsed=driver.hazmat_endorsed,
            equipment_type=truck.equipment_type if truck else "",
            max_weight_lbs=truck.max_weight_lbs if truck else 0,
            hazmat_capable=bool(truck and truck.hazmat_capable),
            carrier_rating=float(driver.carrier.rating),
            hos=(
                HOSState(
                    drive_minutes_remaining=hos.drive_minutes_remaining,
                    duty_minutes_remaining=hos.duty_minutes_remaining,
                    available_at=hos.available_at,
                )
                if hos
                else None
            ),
        )
    return contexts


def load_contexts(load_ids: Iterable[int]) -> dict[int, LoadContext]:
    load_ids = tuple(load_ids)
    if not load_ids:
        return {}

    loads = Load.objects.select_related("shipper").filter(id__in=load_ids)
    return {load.id: load_context_from_model(load) for load in loads}


def load_context_from_model(load: Load) -> LoadContext:
    return LoadContext(
        id=load.id,
        origin_lat=load.origin_lat,
        origin_lng=load.origin_lng,
        dest_lat=load.dest_lat,
        dest_lng=load.dest_lng,
        origin_state=load.origin_state,
        dest_state=load.dest_state,
        pickup_window_start=load.pickup_window_start,
        pickup_window_end=load.pickup_window_end,
        weight_lbs=load.weight_lbs,
        equipment_required=load.equipment_required,
        hazmat=load.hazmat,
        rate_usd=float(load.rate_usd),
        distance_miles=load.distance_miles,
        shipper_rating=float(load.shipper.rating),
    )


def lane_stats_for(pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], LaneStats]:
    from apps.freight.models import Lane

    pairs = tuple(set(pairs))
    if not pairs:
        return {}
    query = Q()
    for origin, dest in pairs:
        query |= Q(origin_state=origin, dest_state=dest)
    lanes = Lane.objects.filter(query).values(
        "origin_state", "dest_state", "median_rate_per_mile"
    )
    return {
        (row["origin_state"], row["dest_state"]): LaneStats(
            median_rate_per_mile=float(row["median_rate_per_mile"])
        )
        for row in lanes
    }


def lane_history_counts(driver_ids: Iterable[int]) -> dict[int, dict[tuple[str, str], int]]:
    """Completed-load counts per driver per state pair (lane familiarity)."""
    driver_ids = tuple(driver_ids)
    if not driver_ids:
        return {}
    rows = (
        Assignment.objects.filter(
            driver_id__in=driver_ids,
            status=AssignmentStatus.COMPLETED,
        )
        .values("driver_id", "load__origin_state", "load__dest_state")
        .annotate(total=Count("id"))
    )
    history: dict[int, dict[tuple[str, str], int]] = {}
    for row in rows:
        history.setdefault(row["driver_id"], {})[
            (row["load__origin_state"], row["load__dest_state"])
        ] = row["total"]
    return history


def backhaul_counts(
    states: Iterable[str], now: datetime, horizon_hours: int = 48
) -> dict[str, int]:
    """Posted loads originating in each state within the backhaul horizon."""
    states = tuple(set(states))
    if not states:
        return {}
    rows = (
        Load.objects.filter(
            status=LoadStatus.POSTED,
            origin_state__in=states,
            pickup_window_start__gte=now,
            pickup_window_start__lte=now + timedelta(hours=horizon_hours),
        )
        .values("origin_state")
        .annotate(total=Count("id"))
    )
    return {row["origin_state"]: row["total"] for row in rows}


def candidate_loads(
    driver: Driver,
    truck: Truck,
    *,
    now: datetime,
    horizon_days: int = 7,
    limit: int = 200,
) -> list[Load]:
    """Cheap bounding-box prefilter, then exact great-circle filtering.

    The bounding box lets PostgreSQL use the ``(status, origin_lat)`` index
    before we pay for trigonometry in Python.
    """
    min_lat, max_lat, min_lng, max_lng = bounding_box(
        driver.current_lat, driver.current_lng, driver.max_deadhead_miles
    )
    queryset = (
        Load.objects.select_related("shipper")
        .filter(
            status=LoadStatus.POSTED,
            equipment_required=truck.equipment_type,
            pickup_window_end__gte=now,
            pickup_window_start__lte=now + timedelta(days=horizon_days),
            origin_lat__gte=min_lat,
            origin_lat__lte=max_lat,
            origin_lng__gte=min_lng,
            origin_lng__lte=max_lng,
        )
        .only(*CANDIDATE_FIELDS, "shipper__rating")
    )
    within_radius: list[tuple[float, Load]] = []
    for load in queryset:
        deadhead = road_miles(
            driver.current_lat, driver.current_lng, load.origin_lat, load.origin_lng
        )
        if deadhead <= driver.max_deadhead_miles:
            within_radius.append((deadhead, load))
    within_radius.sort(key=lambda item: item[0])
    return [load for _, load in within_radius[:limit]]


def active_profile(name: str | None = None) -> ScoringProfile | None:
    """Return the active profile, preferring ``name`` when supplied.

    Active profiles are a tiny set, so fetch them once and choose in Python.
    This keeps the recommendation path at one query even when the configured
    profile name is missing and we fall back to the default.
    """
    rows = list(ScoringProfile.objects.filter(active=True).order_by("-version"))
    if not rows:
        return None
    if name:
        for row in rows:
            if row.name == name:
                return row
    return rows[0]


def available_driver_ids(*, limit: int) -> list[int]:
    return list(
        Driver.objects.filter(status=DriverStatus.AVAILABLE)
        .order_by("id")
        .values_list("id", flat=True)[:limit]
    )


def posted_load_ids(*, limit: int) -> list[int]:
    return list(
        Load.objects.filter(status=LoadStatus.POSTED)
        .order_by("pickup_window_start", "id")
        .values_list("id", flat=True)[:limit]
    )
