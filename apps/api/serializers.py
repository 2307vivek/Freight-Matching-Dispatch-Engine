from rest_framework import serializers

from apps.dispatch.models import (
    Assignment,
    Bid,
    OptimizerRun,
    ScoringProfile,
    ScoringRun,
)
from apps.fleet.models import Carrier, Driver, HOSSnapshot, Truck
from apps.freight.models import Lane, Load, Shipper
from apps.geo.distance import road_miles


class CarrierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Carrier
        fields = [
            "id",
            "name",
            "mc_number",
            "dot_number",
            "rating",
            "active",
            "created_at",
        ]


class TruckSerializer(serializers.ModelSerializer):
    class Meta:
        model = Truck
        fields = ["id", "carrier", "driver", "equipment_type", "max_weight_lbs", "hazmat_capable"]


class DriverSerializer(serializers.ModelSerializer):
    carrier_name = serializers.CharField(source="carrier.name", read_only=True)
    truck = TruckSerializer(read_only=True)

    class Meta:
        model = Driver
        fields = [
            "id",
            "carrier",
            "carrier_name",
            "name",
            "email",
            "home_city",
            "home_state",
            "current_lat",
            "current_lng",
            "status",
            "max_deadhead_miles",
            "hazmat_endorsed",
            "truck",
            "created_at",
        ]


class HOSSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = HOSSnapshot
        fields = [
            "id",
            "driver",
            "drive_minutes_remaining",
            "duty_minutes_remaining",
            "available_at",
            "recorded_at",
        ]


class ShipperSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shipper
        fields = ["id", "name", "rating", "contact_email", "created_at"]


class LaneSerializer(serializers.ModelSerializer):
    class Meta:
        model = Lane
        fields = [
            "id",
            "origin_state",
            "dest_state",
            "avg_distance_miles",
            "median_rate_per_mile",
        ]


class LoadSerializer(serializers.ModelSerializer):
    rate_per_mile = serializers.SerializerMethodField()
    distance_miles = serializers.IntegerField(required=False)

    class Meta:
        model = Load
        fields = [
            "id",
            "shipper",
            "reference",
            "origin_city",
            "origin_state",
            "origin_lat",
            "origin_lng",
            "dest_city",
            "dest_state",
            "dest_lat",
            "dest_lng",
            "pickup_window_start",
            "pickup_window_end",
            "delivery_window_start",
            "delivery_window_end",
            "weight_lbs",
            "equipment_required",
            "hazmat",
            "rate_usd",
            "distance_miles",
            "rate_per_mile",
            "status",
            "created_at",
        ]
        read_only_fields = ["status", "created_at"]

    def get_rate_per_mile(self, obj: Load) -> float:
        return round(float(obj.rate_per_mile), 4)

    def validate(self, attrs):
        instance = self.instance
        pickup_start = attrs.get(
            "pickup_window_start", getattr(instance, "pickup_window_start", None)
        )
        pickup_end = attrs.get("pickup_window_end", getattr(instance, "pickup_window_end", None))
        delivery_start = attrs.get(
            "delivery_window_start", getattr(instance, "delivery_window_start", None)
        )
        if pickup_start and pickup_end and pickup_start >= pickup_end:
            raise serializers.ValidationError("pickup_window_start must precede pickup_window_end")
        if pickup_start and delivery_start and delivery_start < pickup_start:
            raise serializers.ValidationError(
                "delivery_window_start cannot precede pickup_window_start"
            )
        if not attrs.get("distance_miles"):
            lat1 = attrs.get("origin_lat", getattr(instance, "origin_lat", None))
            lng1 = attrs.get("origin_lng", getattr(instance, "origin_lng", None))
            lat2 = attrs.get("dest_lat", getattr(instance, "dest_lat", None))
            lng2 = attrs.get("dest_lng", getattr(instance, "dest_lng", None))
            if None not in (lat1, lng1, lat2, lng2):
                attrs["distance_miles"] = max(1, round(road_miles(lat1, lng1, lat2, lng2)))
        return attrs


class BidSerializer(serializers.ModelSerializer):
    class Meta:
        model = Bid
        fields = ["id", "load", "carrier", "amount", "status", "created_at"]


class AssignmentSerializer(serializers.ModelSerializer):
    driver_name = serializers.CharField(source="driver.name", read_only=True)
    load_reference = serializers.CharField(source="load.reference", read_only=True)

    class Meta:
        model = Assignment
        fields = [
            "id",
            "load",
            "load_reference",
            "driver",
            "driver_name",
            "carrier",
            "score",
            "status",
            "assigned_at",
        ]


class AssignmentCreateSerializer(serializers.Serializer):
    load = serializers.PrimaryKeyRelatedField(queryset=Load.objects.all())
    driver = serializers.PrimaryKeyRelatedField(queryset=Driver.objects.all())
    idempotency_key = serializers.CharField(required=False, allow_blank=True)


class ScoringRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = ScoringRun
        fields = [
            "id",
            "driver",
            "load",
            "score",
            "features",
            "profile_version",
            "created_at",
        ]


class OptimizerRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = OptimizerRun
        fields = [
            "id",
            "driver_ids",
            "load_ids",
            "objective",
            "baseline_objective",
            "assigned_count",
            "runtime_ms",
            "plan",
            "created_at",
        ]


class ScoringProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = ScoringProfile
        fields = ["id", "name", "version", "weights", "active", "notes", "created_at"]
