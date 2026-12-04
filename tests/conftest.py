from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.dispatch.algorithms.types import DriverContext, HOSState, LoadContext

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
DALLAS = (32.7767, -96.7970)
HOUSTON = (29.7604, -95.3698)
LOS_ANGELES = (34.0522, -118.2437)


def make_hos(**overrides) -> HOSState:
    data = {
        "drive_minutes_remaining": 600,
        "duty_minutes_remaining": 780,
        "available_at": NOW,
    }
    data.update(overrides)
    return HOSState(**data)


def make_driver(**overrides) -> DriverContext:
    data = {
        "id": 1,
        "carrier_id": 1,
        "lat": DALLAS[0],
        "lng": DALLAS[1],
        "home_state": "TX",
        "status": "available",
        "max_deadhead_miles": 300,
        "hazmat_endorsed": False,
        "equipment_type": "dry_van",
        "max_weight_lbs": 45000,
        "hazmat_capable": False,
        "carrier_rating": 4.5,
        "hos": make_hos(),
    }
    data.update(overrides)
    return DriverContext(**data)


def make_load(**overrides) -> LoadContext:
    data = {
        "id": 10,
        "origin_lat": DALLAS[0],
        "origin_lng": DALLAS[1],
        "dest_lat": HOUSTON[0],
        "dest_lng": HOUSTON[1],
        "origin_state": "TX",
        "dest_state": "TX",
        "pickup_window_start": NOW + timedelta(hours=4),
        "pickup_window_end": NOW + timedelta(hours=10),
        "weight_lbs": 20000,
        "equipment_required": "dry_van",
        "hazmat": False,
        "rate_usd": 1200.0,
        "distance_miles": 240,
        "shipper_rating": 4.5,
    }
    data.update(overrides)
    return LoadContext(**data)


@pytest.fixture
def driver() -> DriverContext:
    return make_driver()


@pytest.fixture
def load() -> LoadContext:
    return make_load()
