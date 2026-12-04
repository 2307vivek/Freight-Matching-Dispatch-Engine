from django.contrib import admin

from .models import Carrier, Driver, HOSSnapshot, Truck


class TruckInline(admin.StackedInline):
    model = Truck
    extra = 0


@admin.register(Carrier)
class CarrierAdmin(admin.ModelAdmin):
    list_display = ("name", "mc_number", "rating", "active")
    search_fields = ("name", "mc_number")
    list_filter = ("active",)
    inlines = [TruckInline]


@admin.register(Driver)
class DriverAdmin(admin.ModelAdmin):
    list_display = ("name", "carrier", "home_city", "home_state", "status", "hazmat_endorsed")
    list_filter = ("status", "hazmat_endorsed", "home_state")
    search_fields = ("name", "email", "home_city")


@admin.register(Truck)
class TruckAdmin(admin.ModelAdmin):
    list_display = ("id", "carrier", "driver", "equipment_type", "max_weight_lbs")
    list_filter = ("equipment_type", "hazmat_capable")


@admin.register(HOSSnapshot)
class HOSSnapshotAdmin(admin.ModelAdmin):
    list_display = ("driver", "drive_minutes_remaining", "duty_minutes_remaining", "recorded_at")
    list_filter = ("recorded_at",)
