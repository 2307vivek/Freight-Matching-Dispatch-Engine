from django.contrib import admin

from .models import Lane, Load, Shipper


@admin.register(Shipper)
class ShipperAdmin(admin.ModelAdmin):
    list_display = ("name", "rating")
    search_fields = ("name",)


@admin.register(Lane)
class LaneAdmin(admin.ModelAdmin):
    list_display = ("origin_state", "dest_state", "avg_distance_miles", "median_rate_per_mile")
    list_filter = ("origin_state", "dest_state")


@admin.register(Load)
class LoadAdmin(admin.ModelAdmin):
    list_display = (
        "reference",
        "origin_city",
        "origin_state",
        "dest_city",
        "dest_state",
        "pickup_window_start",
        "rate_usd",
        "status",
    )
    list_filter = ("status", "equipment_required", "hazmat")
    search_fields = ("reference", "origin_city", "dest_city")
    date_hierarchy = "pickup_window_start"
