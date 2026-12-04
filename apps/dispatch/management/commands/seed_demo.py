"""Seed a realistic freight marketplace for local development and demos."""

from __future__ import annotations

import random
import statistics
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.utils import timezone
from faker import Faker

from apps.dispatch.models import (
    Assignment,
    AssignmentStatus,
    Bid,
    OptimizerRun,
    ScoringProfile,
    ScoringRun,
)
from apps.fleet.models import Carrier, Driver, DriverStatus, EquipmentType, HOSSnapshot, Truck
from apps.freight.models import Lane, Load, LoadStatus, Shipper
from apps.geo.cities import CITIES
from apps.geo.distance import drive_minutes, road_miles

EQUIPMENT_WEIGHTS = [
    (EquipmentType.DRY_VAN, 60),
    (EquipmentType.REEFER, 20),
    (EquipmentType.FLATBED, 15),
    (EquipmentType.TANKER, 5),
]

# Carriers are based in major freight hubs, which also makes demo data
# competitive: several drivers often chase the same loads.
DRIVER_HUB_NAMES = {
    "Atlanta",
    "Charlotte",
    "Chicago",
    "Columbus",
    "Dallas",
    "Houston",
    "Indianapolis",
    "Kansas City",
    "Los Angeles",
    "Memphis",
    "Nashville",
    "Phoenix",
}
DRIVER_HUBS = [city for city in CITIES if city["city"] in DRIVER_HUB_NAMES]


class Command(BaseCommand):
    help = "Create carriers, drivers, shippers, loads and historical assignments."

    def add_arguments(self, parser):
        parser.add_argument("--drivers", type=int, default=1000)
        parser.add_argument("--loads", type=int, default=10000)
        parser.add_argument("--history-loads", type=int, default=4000)
        parser.add_argument("--seed", type=int, default=20261204)
        parser.add_argument("--reset", action="store_true", help="Delete existing demo data first")

    def handle(self, *args, **options):
        self.rng = random.Random(options["seed"])
        self.fake = Faker()
        Faker.seed(options["seed"])
        self.now = timezone.now()

        if options["reset"]:
            self._reset()

        with transaction.atomic():
            self._create_profiles()
            carriers = self._create_carriers(60)
            drivers = self._create_drivers(carriers, options["drivers"])
            self._create_trucks_and_hos(drivers)
            shippers = self._create_shippers(200)
            self._create_loads(shippers, options["loads"])
            self._create_history(drivers, shippers, options["history_loads"])
            self._create_demo_user()

        from django.core.cache import cache

        cache.clear()

        self.stdout.write(self.style.SUCCESS("Seed complete."))
        self.stdout.write(
            f"  carriers={Carrier.objects.count()} drivers={Driver.objects.count()} "
            f"loads={Load.objects.count()} lanes={Lane.objects.count()}"
        )
        self.stdout.write("  demo login: demo@example.com / demo12345")

    # ------------------------------------------------------------------
    def _reset(self) -> None:
        models_to_clear = (
            Assignment,
            ScoringRun,
            Bid,
            OptimizerRun,
            Load,
            Lane,
            Shipper,
            HOSSnapshot,
            Truck,
            Driver,
            Carrier,
            ScoringProfile,
        )
        tables = [model._meta.db_table for model in models_to_clear]
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"TRUNCATE TABLE {', '.join(tables)} RESTART IDENTITY CASCADE"
                )
        except Exception:
            # Portable fallback (e.g. SQLite); IDs will not reset.
            for model in models_to_clear:
                model.objects.all().delete()
        self.stdout.write("Existing demo data removed.")

    def _create_profiles(self) -> None:
        from apps.dispatch.algorithms.scoring import PROFILE_PRESETS

        for name, weights in PROFILE_PRESETS.items():
            ScoringProfile.objects.update_or_create(
                name=name,
                version=1,
                defaults={
                    "weights": weights,
                    "active": name == "default",
                    "notes": f"Preset profile: {name}",
                },
            )

    def _create_carriers(self, count: int) -> list[Carrier]:
        carriers = [
            Carrier(
                name=f"{self.fake.last_name()} Freight Lines",
                mc_number=f"MC{100000 + i}",
                dot_number=f"DOT{200000 + i}",
                rating=Decimal(str(round(self.rng.uniform(3.6, 5.0), 2))),
                active=True,
            )
            for i in range(count)
        ]
        return Carrier.objects.bulk_create(carriers, batch_size=500)

    def _create_drivers(self, carriers: list[Carrier], count: int) -> list[Driver]:
        drivers: list[Driver] = []
        for i in range(count):
            city = self.rng.choice(DRIVER_HUBS)
            jitter = self.rng.uniform(-0.35, 0.35)
            drivers.append(
                Driver(
                    carrier=self.rng.choice(carriers),
                    name=self.fake.name(),
                    email=f"driver{i}@example.com",
                    home_city=city["city"],
                    home_state=city["state"],
                    current_lat=city["lat"] + jitter,
                    current_lng=city["lng"] + self.rng.uniform(-0.35, 0.35),
                    status=DriverStatus.AVAILABLE,
                    max_deadhead_miles=self.rng.choice([100, 150, 200, 250, 300]),
                    hazmat_endorsed=self.rng.random() < 0.30,
                )
            )
        return Driver.objects.bulk_create(drivers, batch_size=1000)

    def _create_trucks_and_hos(self, drivers: list[Driver]) -> None:
        equipment = [item for item, weight in EQUIPMENT_WEIGHTS for _ in range(weight)]
        trucks: list[Truck] = []
        hos: list[HOSSnapshot] = []
        for driver in drivers:
            kind = self.rng.choice(equipment)
            trucks.append(
                Truck(
                    carrier=driver.carrier,
                    driver=driver,
                    equipment_type=kind,
                    max_weight_lbs=self.rng.choice([44000, 45000, 46000, 48000]),
                    hazmat_capable=driver.hazmat_endorsed,
                )
            )
            hos.append(
                HOSSnapshot(
                    driver=driver,
                    drive_minutes_remaining=self.rng.randint(240, 660),
                    duty_minutes_remaining=self.rng.randint(480, 840),
                    available_at=self.now + timedelta(minutes=self.rng.randint(0, 180)),
                    recorded_at=self.now,
                )
            )
        Truck.objects.bulk_create(trucks, batch_size=1000)
        HOSSnapshot.objects.bulk_create(hos, batch_size=1000)

    def _create_shippers(self, count: int) -> list[Shipper]:
        shippers = [
            Shipper(
                name=f"{self.fake.company()} Logistics",
                rating=Decimal(str(round(self.rng.uniform(3.5, 5.0), 2))),
                contact_email=f"ops{i}@shipper.example.com",
            )
            for i in range(count)
        ]
        return Shipper.objects.bulk_create(shippers, batch_size=500)

    def _create_loads(self, shippers: list[Shipper], count: int) -> dict[tuple[str, str], list]:
        equipment = [item for item, weight in EQUIPMENT_WEIGHTS for _ in range(weight)]
        lane_observations: dict[tuple[str, str], list[tuple[float, float]]] = {}
        loads: list[Load] = []

        for i in range(count):
            origin, dest = self._pick_city_pair()
            distance = max(
                60,
                round(
                    road_miles(
                        origin["lat"], origin["lng"], dest["lat"], dest["lng"]
                    )
                ),
            )
            pickup_start = (
                self.now
                + timedelta(minutes=self.rng.randint(120, 14 * 24 * 60))
            ).replace(minute=0, second=0, microsecond=0)
            pickup_end = pickup_start + timedelta(hours=self.rng.randint(2, 8))
            drive_hours = drive_minutes(distance) / 60
            delivery_start = pickup_end + timedelta(hours=drive_hours + self.rng.randint(2, 12))
            delivery_end = delivery_start + timedelta(hours=self.rng.randint(4, 24))

            rpm = max(1.45, min(4.20, self.rng.gauss(2.35, 0.35)))
            hazmat = self.rng.random() < 0.05
            kind = self.rng.choice(equipment)
            if hazmat:
                kind = self.rng.choice([EquipmentType.TANKER, EquipmentType.FLATBED])

            loads.append(
                Load(
                    shipper=self.rng.choice(shippers),
                    reference=f"LD-{i:06d}",
                    origin_city=origin["city"],
                    origin_state=origin["state"],
                    origin_lat=origin["lat"],
                    origin_lng=origin["lng"],
                    dest_city=dest["city"],
                    dest_state=dest["state"],
                    dest_lat=dest["lat"],
                    dest_lng=dest["lng"],
                    pickup_window_start=pickup_start,
                    pickup_window_end=pickup_end,
                    delivery_window_start=delivery_start,
                    delivery_window_end=delivery_end,
                    weight_lbs=self.rng.randint(8000, 44000),
                    equipment_required=kind,
                    hazmat=hazmat,
                    rate_usd=Decimal(str(round(distance * rpm, 2))),
                    distance_miles=distance,
                    status=LoadStatus.POSTED,
                )
            )
            lane_observations.setdefault((origin["state"], dest["state"]), []).append(
                (distance, rpm)
            )

        Load.objects.bulk_create(loads, batch_size=1000)
        self._create_lanes(lane_observations)
        return lane_observations

    def _create_lanes(self, observations: dict[tuple[str, str], list[tuple[float, float]]]) -> None:
        lanes = [
            Lane(
                origin_state=origin,
                dest_state=dest,
                avg_distance_miles=round(statistics.mean(distance for distance, _ in rows)),
                median_rate_per_mile=Decimal(
                    str(round(statistics.median(rpm for _, rpm in rows), 2))
                ),
            )
            for (origin, dest), rows in observations.items()
        ]
        Lane.objects.bulk_create(lanes, batch_size=1000, ignore_conflicts=True)

    def _create_history(
        self,
        drivers: list[Driver],
        shippers: list[Shipper],
        count: int,
    ) -> None:
        """Completed loads/assignments used for lane-familiarity features."""
        if count <= 0:
            return
        equipment = [item for item, weight in EQUIPMENT_WEIGHTS for _ in range(weight)]
        loads: list[Load] = []
        for i in range(count):
            origin, dest = self._pick_city_pair()
            distance = max(
                60, round(road_miles(origin["lat"], origin["lng"], dest["lat"], dest["lng"]))
            )
            delivered_at = self.now - timedelta(minutes=self.rng.randint(60, 90 * 24 * 60))
            pickup_start = delivered_at - timedelta(hours=self.rng.randint(8, 72))
            rpm = max(1.45, min(4.20, self.rng.gauss(2.35, 0.35)))
            loads.append(
                Load(
                    shipper=self.rng.choice(shippers),
                    reference=f"HIST-{i:06d}",
                    origin_city=origin["city"],
                    origin_state=origin["state"],
                    origin_lat=origin["lat"],
                    origin_lng=origin["lng"],
                    dest_city=dest["city"],
                    dest_state=dest["state"],
                    dest_lat=dest["lat"],
                    dest_lng=dest["lng"],
                    pickup_window_start=pickup_start,
                    pickup_window_end=pickup_start + timedelta(hours=6),
                    delivery_window_start=delivered_at,
                    delivery_window_end=delivered_at + timedelta(hours=4),
                    weight_lbs=self.rng.randint(8000, 44000),
                    equipment_required=self.rng.choice(equipment),
                    hazmat=False,
                    rate_usd=Decimal(str(round(distance * rpm, 2))),
                    distance_miles=distance,
                    status=LoadStatus.DELIVERED,
                )
            )
        loads = Load.objects.bulk_create(loads, batch_size=1000)

        assignments = []
        for load in loads:
            driver = self.rng.choice(drivers)
            assignments.append(
                Assignment(
                    load=load,
                    driver=driver,
                    carrier=driver.carrier,
                    score=round(self.rng.uniform(0.3, 0.95), 4),
                    status=AssignmentStatus.COMPLETED,
                    assigned_at=load.pickup_window_start,
                )
            )
        Assignment.objects.bulk_create(assignments, batch_size=1000)

    def _create_demo_user(self) -> None:
        User = get_user_model()
        user, created = User.objects.get_or_create(
            email="demo@example.com",
            defaults={"name": "Demo Dispatcher", "is_staff": True},
        )
        if created:
            user.set_password("demo12345")
            user.save(update_fields=["password"])

    def _pick_city_pair(self) -> tuple[dict, dict]:
        for _ in range(20):
            origin = self.rng.choice(CITIES)
            dest = self.rng.choice(CITIES)
            if origin is dest:
                continue
            distance = road_miles(origin["lat"], origin["lng"], dest["lat"], dest["lng"])
            if distance >= 80:
                return origin, dest
        return origin, dest
