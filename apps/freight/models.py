from decimal import Decimal

from django.db import models

from apps.core.models import TimeStampedModel
from apps.fleet.models import EquipmentType


class LoadStatus(models.TextChoices):
    POSTED = "posted", "Posted"
    ASSIGNED = "assigned", "Assigned"
    IN_TRANSIT = "in_transit", "In transit"
    DELIVERED = "delivered", "Delivered"
    CANCELLED = "cancelled", "Cancelled"


class Shipper(TimeStampedModel):
    name = models.CharField(max_length=200)
    rating = models.DecimalField(max_digits=3, decimal_places=2, default=4.50)
    contact_email = models.EmailField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Lane(TimeStampedModel):
    """Aggregated rate statistics for a state-to-state lane."""

    origin_state = models.CharField(max_length=2)
    dest_state = models.CharField(max_length=2)
    avg_distance_miles = models.PositiveIntegerField(default=0)
    median_rate_per_mile = models.DecimalField(max_digits=5, decimal_places=2, default=2.20)

    class Meta:
        ordering = ["origin_state", "dest_state"]
        constraints = [
            models.UniqueConstraint(
                fields=["origin_state", "dest_state"], name="freight_lane_state_pair_uniq"
            ),
        ]

    def __str__(self):
        return f"{self.origin_state}->{self.dest_state}"


class Load(TimeStampedModel):
    shipper = models.ForeignKey(Shipper, on_delete=models.CASCADE, related_name="loads")
    reference = models.CharField(max_length=32, unique=True)

    origin_city = models.CharField(max_length=120)
    origin_state = models.CharField(max_length=2)
    origin_lat = models.FloatField()
    origin_lng = models.FloatField()

    dest_city = models.CharField(max_length=120)
    dest_state = models.CharField(max_length=2)
    dest_lat = models.FloatField()
    dest_lng = models.FloatField()

    pickup_window_start = models.DateTimeField()
    pickup_window_end = models.DateTimeField()
    delivery_window_start = models.DateTimeField()
    delivery_window_end = models.DateTimeField()

    weight_lbs = models.PositiveIntegerField()
    equipment_required = models.CharField(max_length=16, choices=EquipmentType.choices)
    hazmat = models.BooleanField(default=False)
    rate_usd = models.DecimalField(max_digits=10, decimal_places=2)
    distance_miles = models.PositiveIntegerField()
    status = models.CharField(
        max_length=16, choices=LoadStatus.choices, default=LoadStatus.POSTED
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["status", "pickup_window_start"], name="freight_load_status_pickup_idx"
            ),
            models.Index(
                fields=["equipment_required", "status"], name="freight_load_equip_status_idx"
            ),
            models.Index(
                fields=["origin_state", "dest_state"], name="freight_load_origin_dest_idx"
            ),
            models.Index(
                fields=["status", "origin_lat"], name="freight_load_status_olat_idx"
            ),
        ]

    def __str__(self):
        return f"{self.reference}: {self.origin_city} -> {self.dest_city}"

    @property
    def rate_per_mile(self) -> Decimal:
        if not self.distance_miles:
            return Decimal("0")
        return self.rate_usd / Decimal(self.distance_miles)
