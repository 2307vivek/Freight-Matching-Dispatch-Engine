from __future__ import annotations

from datetime import timedelta

import factory
from django.utils import timezone
from factory.django import DjangoModelFactory

from apps.dispatch.models import Assignment, AssignmentStatus, ScoringProfile
from apps.fleet.models import Carrier, Driver, DriverStatus, EquipmentType, HOSSnapshot, Truck
from apps.freight.models import Lane, Load, LoadStatus, Shipper

DALLAS = (32.7767, -96.7970)
HOUSTON = (29.7604, -95.3698)
ATLANTA = (33.7490, -84.3880)
CHICAGO = (41.8781, -87.6298)
LOS_ANGELES = (34.0522, -118.2437)


class CarrierFactory(DjangoModelFactory):
    class Meta:
        model = Carrier

    name = factory.Sequence(lambda n: f"Test Carrier {n}")
    mc_number = factory.Sequence(lambda n: f"MC-TEST-{n}")
    rating = 4.5
    active = True


class DriverFactory(DjangoModelFactory):
    class Meta:
        model = Driver

    carrier = factory.SubFactory(CarrierFactory)
    name = factory.Sequence(lambda n: f"Driver {n}")
    home_city = "Dallas"
    home_state = "TX"
    current_lat = DALLAS[0]
    current_lng = DALLAS[1]
    status = DriverStatus.AVAILABLE
    max_deadhead_miles = 300
    hazmat_endorsed = False


class TruckFactory(DjangoModelFactory):
    class Meta:
        model = Truck

    carrier = factory.SubFactory(CarrierFactory)
    driver = None
    equipment_type = EquipmentType.DRY_VAN
    max_weight_lbs = 45000
    hazmat_capable = False


class HOSSnapshotFactory(DjangoModelFactory):
    class Meta:
        model = HOSSnapshot

    driver = factory.SubFactory(DriverFactory)
    drive_minutes_remaining = 600
    duty_minutes_remaining = 780
    available_at = factory.LazyFunction(timezone.now)
    recorded_at = factory.LazyFunction(timezone.now)


class ShipperFactory(DjangoModelFactory):
    class Meta:
        model = Shipper

    name = factory.Sequence(lambda n: f"Test Shipper {n}")
    rating = 4.5
    contact_email = "ops@shipper.test"


class LoadFactory(DjangoModelFactory):
    class Meta:
        model = Load

    shipper = factory.SubFactory(ShipperFactory)
    reference = factory.Sequence(lambda n: f"TEST-{n:06d}")
    origin_city = "Dallas"
    origin_state = "TX"
    origin_lat = DALLAS[0]
    origin_lng = DALLAS[1]
    dest_city = "Houston"
    dest_state = "TX"
    dest_lat = HOUSTON[0]
    dest_lng = HOUSTON[1]
    pickup_window_start = factory.LazyFunction(lambda: timezone.now() + timedelta(hours=4))
    pickup_window_end = factory.LazyFunction(lambda: timezone.now() + timedelta(hours=10))
    delivery_window_start = factory.LazyFunction(lambda: timezone.now() + timedelta(hours=12))
    delivery_window_end = factory.LazyFunction(lambda: timezone.now() + timedelta(hours=24))
    weight_lbs = 20000
    equipment_required = EquipmentType.DRY_VAN
    hazmat = False
    rate_usd = 1200
    distance_miles = 240
    status = LoadStatus.POSTED


class LaneFactory(DjangoModelFactory):
    class Meta:
        model = Lane

    origin_state = "TX"
    dest_state = "TX"
    avg_distance_miles = 240
    median_rate_per_mile = 2.20


class ScoringProfileFactory(DjangoModelFactory):
    class Meta:
        model = ScoringProfile

    name = "default"
    version = 1
    weights = factory.LazyFunction(dict)
    active = True


class AssignmentFactory(DjangoModelFactory):
    class Meta:
        model = Assignment

    load = factory.SubFactory(LoadFactory)
    driver = factory.SubFactory(DriverFactory)
    carrier = factory.SelfAttribute("driver.carrier")
    score = 0.5
    status = AssignmentStatus.ACTIVE
