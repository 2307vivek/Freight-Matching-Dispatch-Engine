from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import TimeStampedModel
from apps.fleet.models import Driver
from apps.freight.models import Load


class AssignmentStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    IN_TRANSIT = "in_transit", "In transit"
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancelled", "Cancelled"


ACTIVE_ASSIGNMENT_STATUSES = (AssignmentStatus.ACTIVE, AssignmentStatus.IN_TRANSIT)


class ScoringProfile(TimeStampedModel):
    """Versioned weight set used to score driver/load pairs."""

    name = models.CharField(max_length=64)
    version = models.PositiveIntegerField(default=1)
    weights = models.JSONField(default=dict)
    active = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name", "-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["name", "version"], name="dispatch_profile_name_version_uniq"
            ),
        ]

    def __str__(self):
        return f"{self.name}@v{self.version}"


class Bid(TimeStampedModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        WITHDRAWN = "withdrawn", "Withdrawn"

    load = models.ForeignKey(Load, on_delete=models.CASCADE, related_name="bids")
    carrier = models.ForeignKey(
        "fleet.Carrier", on_delete=models.CASCADE, related_name="bids"
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["load", "status"], name="dispatch_bid_load_status_idx")]

    def __str__(self):
        return f"Bid {self.amount} on {self.load_id}"


class Assignment(TimeStampedModel):
    load = models.ForeignKey(Load, on_delete=models.CASCADE, related_name="assignments")
    driver = models.ForeignKey(Driver, on_delete=models.CASCADE, related_name="assignments")
    carrier = models.ForeignKey(
        "fleet.Carrier", on_delete=models.CASCADE, related_name="assignments"
    )
    score = models.FloatField(default=0.0)
    status = models.CharField(
        max_length=16, choices=AssignmentStatus.choices, default=AssignmentStatus.ACTIVE
    )
    assigned_at = models.DateTimeField(default=timezone.now, db_index=True)
    idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True)

    class Meta:
        ordering = ["-assigned_at"]
        indexes = [
            models.Index(fields=["driver", "status"], name="dispatch_assign_driver_idx"),
            models.Index(fields=["load", "status"], name="dispatch_assign_load_idx"),
        ]
        constraints = [
            # A load can only have one live assignment, and a driver can only
            # carry one live load. Partial constraints allow history to remain.
            models.UniqueConstraint(
                fields=["load"],
                condition=Q(status__in=ACTIVE_ASSIGNMENT_STATUSES),
                name="dispatch_uniq_active_load",
            ),
            models.UniqueConstraint(
                fields=["driver"],
                condition=Q(status__in=ACTIVE_ASSIGNMENT_STATUSES),
                name="dispatch_uniq_active_driver",
            ),
        ]

    def __str__(self):
        return f"Assignment(load={self.load_id}, driver={self.driver_id})"


class ScoringRun(TimeStampedModel):
    """Audit trail for every score produced (explainability + backtesting)."""

    driver = models.ForeignKey(Driver, on_delete=models.CASCADE, related_name="scoring_runs")
    load = models.ForeignKey(Load, on_delete=models.CASCADE, related_name="scoring_runs")
    score = models.FloatField()
    features = models.JSONField(default=dict)
    profile_version = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["driver", "-created_at"], name="dispatch_score_driver_idx"),
            models.Index(fields=["load", "-created_at"], name="dispatch_score_load_idx"),
        ]

    def __str__(self):
        return f"Score(driver={self.driver_id}, load={self.load_id})={self.score:.3f}"


class OptimizerRun(models.Model):
    """Persisted result of a batch dispatch optimisation."""

    driver_ids = models.JSONField(default=list)
    load_ids = models.JSONField(default=list)
    objective = models.FloatField(default=0.0)
    baseline_objective = models.FloatField(default=0.0)
    assigned_count = models.PositiveIntegerField(default=0)
    runtime_ms = models.FloatField(default=0.0)
    plan = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"OptimizerRun(assigned={self.assigned_count}, obj={self.objective:.3f})"
