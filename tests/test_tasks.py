from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.dispatch import cache, services
from apps.dispatch.models import AssignmentStatus
from apps.dispatch.tasks import (
    close_stale_assignments,
    expire_stale_loads,
    warm_recommendations,
)
from apps.fleet.models import DriverStatus, EquipmentType
from apps.freight.models import LoadStatus
from tests.factories import (
    AssignmentFactory,
    CarrierFactory,
    DriverFactory,
    HOSSnapshotFactory,
    LoadFactory,
    ShipperFactory,
    TruckFactory,
)


@pytest.fixture
def driver_with_truck(db):
    carrier = CarrierFactory()
    driver = DriverFactory(carrier=carrier)
    TruckFactory(carrier=carrier, driver=driver, equipment_type=EquipmentType.DRY_VAN)
    HOSSnapshotFactory(driver=driver, available_at=timezone.now())
    return driver


@pytest.fixture
def shipper(db):
    return ShipperFactory()


def test_expire_stale_loads_cancels_and_bumps_epoch(driver_with_truck, shipper):
    stale = LoadFactory(
        shipper=shipper,
        pickup_window_start=timezone.now() - timedelta(days=2),
        pickup_window_end=timezone.now() - timedelta(days=1),
    )
    fresh = LoadFactory(shipper=shipper)
    before = cache.current_epoch()

    updated = expire_stale_loads.run(max_age_hours=1)

    stale.refresh_from_db()
    fresh.refresh_from_db()
    assert updated == 1
    assert stale.status == LoadStatus.CANCELLED
    assert fresh.status == LoadStatus.POSTED
    assert cache.current_epoch() > before


def test_warm_recommendations_populates_cache(driver_with_truck, shipper):
    LoadFactory(shipper=shipper)

    warmed = warm_recommendations.run(limit=1)

    assert warmed == 1
    # ``warm_recommendations`` warms the default ``k=10`` key.
    payload = services.recommend_loads(driver_with_truck.id, k=10, use_cache=True)
    assert payload["cached"] is True
    assert payload["results"]


def test_close_stale_assignments_releases_load_and_driver(driver_with_truck, shipper):
    load = LoadFactory(shipper=shipper, status=LoadStatus.ASSIGNED)
    driver_with_truck.status = DriverStatus.ON_LOAD
    driver_with_truck.save(update_fields=["status"])
    assignment = AssignmentFactory(
        load=load,
        driver=driver_with_truck,
        assigned_at=timezone.now() - timedelta(days=8),
    )

    closed = close_stale_assignments.run()

    assignment.refresh_from_db()
    load.refresh_from_db()
    driver_with_truck.refresh_from_db()
    assert closed == 1
    assert assignment.status == AssignmentStatus.CANCELLED
    assert load.status == LoadStatus.POSTED
    assert driver_with_truck.status == DriverStatus.AVAILABLE


def test_close_stale_assignments_ignores_recent_assignments(driver_with_truck, shipper):
    load = LoadFactory(shipper=shipper)
    assignment = AssignmentFactory(load=load, driver=driver_with_truck)

    closed = close_stale_assignments.run()

    assignment.refresh_from_db()
    assert closed == 0
    assert assignment.status == AssignmentStatus.ACTIVE
