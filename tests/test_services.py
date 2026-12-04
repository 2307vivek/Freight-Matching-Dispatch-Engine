from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import connections
from django.utils import timezone

from apps.dispatch import services
from apps.dispatch.models import Assignment, AssignmentStatus
from apps.fleet.models import DriverStatus, EquipmentType
from apps.freight.models import LoadStatus
from tests.factories import (
    CarrierFactory,
    DriverFactory,
    HOSSnapshotFactory,
    LoadFactory,
    ShipperFactory,
    TruckFactory,
)


@pytest.fixture
def make_driver(db):
    carrier = CarrierFactory()

    def _make(*, equipment_type=EquipmentType.DRY_VAN, **overrides):
        driver = DriverFactory(carrier=carrier, **overrides)
        TruckFactory(carrier=carrier, driver=driver, equipment_type=equipment_type)
        HOSSnapshotFactory(
            driver=driver,
            available_at=timezone.now(),
            drive_minutes_remaining=600,
            duty_minutes_remaining=780,
        )
        return driver

    return _make


@pytest.fixture
def make_load(db):
    shipper = ShipperFactory()

    def _make(**overrides):
        return LoadFactory(shipper=shipper, **overrides)

    return _make


def test_recommendations_return_ranked_feasible_loads(make_driver, make_load):
    driver = make_driver()
    close = make_load(reference="CLOSE-1")
    make_load(reference="WRONG-EQUIPMENT", equipment_required=EquipmentType.REEFER)
    make_load(
        reference="FAR-AWAY",
        origin_city="Los Angeles",
        origin_state="CA",
        origin_lat=34.0522,
        origin_lng=-118.2437,
    )

    payload = services.recommend_loads(driver.id, k=5, use_cache=False)

    assert [row["load"] for row in payload["results"]] == [close.id]
    assert payload["candidate_count"] == 1
    assert payload["profile"] == "default@v1"


def test_recommendations_are_cached(make_driver, make_load):
    driver = make_driver()
    make_load()
    first = services.recommend_loads(driver.id, k=5, use_cache=True)
    second = services.recommend_loads(driver.id, k=5, use_cache=True)

    assert first["cached"] is False
    assert second["cached"] is True
    assert second["results"] == first["results"]


def test_score_breakdown_explains_infeasible_pair(make_driver, make_load):
    driver = make_driver()
    load = make_load(equipment_required=EquipmentType.REEFER)

    payload = services.score_breakdown(driver.id, load.id)

    assert payload["feasible"] is False
    assert payload["reason"] == "equipment_mismatch"


def test_assignment_updates_state_and_is_idempotent(make_driver, make_load):
    driver = make_driver()
    load = make_load()

    assignment = services.assign_load(
        load_id=load.id, driver_id=driver.id, idempotency_key="req-123"
    )
    load.refresh_from_db()
    driver.refresh_from_db()

    assert assignment.status == AssignmentStatus.ACTIVE
    assert load.status == LoadStatus.ASSIGNED
    assert driver.status == DriverStatus.ON_LOAD

    repeat = services.assign_load(
        load_id=load.id, driver_id=driver.id, idempotency_key="req-123"
    )
    assert repeat.id == assignment.id
    assert Assignment.objects.count() == 1


def test_cannot_assign_one_load_twice(make_driver, make_load):
    first = make_driver()
    second = make_driver()
    load = make_load()

    services.assign_load(load_id=load.id, driver_id=first.id)

    with pytest.raises(services.ConflictError):
        services.assign_load(load_id=load.id, driver_id=second.id)


def test_cancelling_assignment_releases_load_and_driver(make_driver, make_load):
    driver = make_driver()
    load = make_load()
    assignment = services.assign_load(load_id=load.id, driver_id=driver.id)

    services.cancel_assignment(assignment.id)
    load.refresh_from_db()
    driver.refresh_from_db()

    assert load.status == LoadStatus.POSTED
    assert driver.status == DriverStatus.AVAILABLE


def test_assignment_invalidates_cached_recommendations(
    make_driver, make_load, django_capture_on_commit_callbacks
):
    driver = make_driver()
    load = make_load()

    first = services.recommend_loads(driver.id, k=5, use_cache=True)
    second = services.recommend_loads(driver.id, k=5, use_cache=True)
    assert first["cached"] is False
    assert second["cached"] is True

    with django_capture_on_commit_callbacks(execute=True):
        services.assign_load(load_id=load.id, driver_id=driver.id)

    refreshed = services.recommend_loads(driver.id, k=5, use_cache=True)
    assert refreshed["cached"] is False
    assert refreshed["results"] == []


def test_optimize_end_to_end(make_driver, make_load):
    near = make_driver()
    make_load(reference="NEARBY")

    payload = services.optimize_assignments(driver_ids=[near.id], persist=True)

    assert payload["optimal"]["assigned_count"] == 1
    assert payload["profile"] == "default@v1"
    assert payload["runtime_ms"] >= 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_assignments_only_one_wins():
    carrier = CarrierFactory()
    shipper = ShipperFactory()
    load = LoadFactory(shipper=shipper)

    drivers = []
    for index in range(6):
        driver = DriverFactory(carrier=carrier, name=f"Racer {index}")
        TruckFactory(carrier=carrier, driver=driver)
        HOSSnapshotFactory(driver=driver, available_at=timezone.now())
        drivers.append(driver)

    def attempt(driver_id: int) -> bool:
        try:
            services.assign_load(load_id=load.id, driver_id=driver_id)
            return True
        except services.ConflictError:
            return False
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(attempt, [driver.id for driver in drivers]))

    assert sum(results) == 1
    assert Assignment.objects.filter(load=load).count() == 1


def test_expired_load_is_not_a_candidate(make_driver, make_load):
    driver = make_driver()
    make_load(
        pickup_window_start=timezone.now() - timedelta(days=2),
        pickup_window_end=timezone.now() - timedelta(days=1),
    )

    payload = services.recommend_loads(driver.id, k=5, use_cache=False)
    assert payload["candidate_count"] == 0
