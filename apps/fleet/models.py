from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedModel


class EquipmentType(models.TextChoices):
    DRY_VAN = "dry_van", "Dry van"
    REEFER = "reefer", "Reefer"
    FLATBED = "flatbed", "Flatbed"
    TANKER = "tanker", "Tanker"


class DriverStatus(models.TextChoices):
    AVAILABLE = "available", "Available"
    ON_LOAD = "on_load", "On load"
    OFF_DUTY = "off_duty", "Off duty"


class Carrier(TimeStampedModel):
    name = models.CharField(max_length=200)
    mc_number = models.CharField(max_length=32, unique=True, null=True, blank=True)
    dot_number = models.CharField(max_length=32, blank=True)
    rating = models.DecimalField(max_digits=3, decimal_places=2, default=4.50)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Driver(TimeStampedModel):
    carrier = models.ForeignKey(Carrier, on_delete=models.CASCADE, related_name="drivers")
    name = models.CharField(max_length=200)
    email = models.EmailField(blank=True)
    home_city = models.CharField(max_length=120)
    home_state = models.CharField(max_length=2)
    current_lat = models.FloatField()
    current_lng = models.FloatField()
    status = models.CharField(
        max_length=16, choices=DriverStatus.choices, default=DriverStatus.AVAILABLE
    )
    max_deadhead_miles = models.PositiveIntegerField(default=150)
    hazmat_endorsed = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["status", "home_state"], name="fleet_driver_status_state_idx"),
            models.Index(fields=["status", "current_lat"], name="fleet_driver_status_lat_idx"),
        ]

    def __str__(self):
        return f"{self.name} ({self.home_city}, {self.home_state})"

    @property
    def latest_hos(self):
        return self.hos_snapshots.order_by("-recorded_at").first()


class Truck(TimeStampedModel):
    carrier = models.ForeignKey(Carrier, on_delete=models.CASCADE, related_name="trucks")
    driver = models.OneToOneField(
        Driver, on_delete=models.SET_NULL, null=True, blank=True, related_name="truck"
    )
    equipment_type = models.CharField(max_length=16, choices=EquipmentType.choices)
    max_weight_lbs = models.PositiveIntegerField(default=45000)
    hazmat_capable = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.get_equipment_type_display()} #{self.pk}"


class HOSSnapshot(TimeStampedModel):
    """Point-in-time hours-of-service state for a driver."""

    driver = models.ForeignKey(Driver, on_delete=models.CASCADE, related_name="hos_snapshots")
    drive_minutes_remaining = models.PositiveIntegerField()
    duty_minutes_remaining = models.PositiveIntegerField()
    available_at = models.DateTimeField()
    recorded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-recorded_at"]
        indexes = [
            models.Index(fields=["driver", "-recorded_at"], name="fleet_hos_driver_rec_idx"),
        ]

    def __str__(self):
        return f"HOS(driver={self.driver_id}, drive={self.drive_minutes_remaining}m)"
