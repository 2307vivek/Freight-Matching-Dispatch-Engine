from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.dispatch import services
from tests.factories import (
    CarrierFactory,
    DriverFactory,
    HOSSnapshotFactory,
    LoadFactory,
    ShipperFactory,
    TruckFactory,
)


@pytest.fixture
def populated(db):
    carrier = CarrierFactory()
    shipper = ShipperFactory()
    driver = DriverFactory(carrier=carrier)
    TruckFactory(carrier=carrier, driver=driver)
    HOSSnapshotFactory(driver=driver, available_at=timezone.now())

    now = timezone.now()
    for index in range(60):
        LoadFactory(
            shipper=shipper,
            reference=f"PERF-{index:03d}",
            pickup_window_start=now + timedelta(hours=2 + index),
            pickup_window_end=now + timedelta(hours=8 + index),
        )
    return driver


@pytest.mark.perf
def test_recommendation_query_count_is_constant(django_assert_num_queries, populated):
    """The recommendation path must not grow with candidate volume."""
    # Warm-up call so lazily-created profile rows / caches are not counted.
    services.recommend_loads(populated.id, k=10, use_cache=False)

    with django_assert_num_queries(9):
        services.recommend_loads(populated.id, k=10, use_cache=False)


@pytest.mark.perf
def test_optimize_query_budget_per_driver(django_assert_num_queries, populated):
    """One candidate query per driver; no per-candidate queries."""
    services.optimize_assignments(driver_ids=[populated.id], persist=False)

    with django_assert_num_queries(8):
        services.optimize_assignments(driver_ids=[populated.id], persist=False)
