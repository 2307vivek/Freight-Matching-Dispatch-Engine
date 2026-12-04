from django.contrib import admin

from .models import Assignment, Bid, OptimizerRun, ScoringProfile, ScoringRun


@admin.register(ScoringProfile)
class ScoringProfileAdmin(admin.ModelAdmin):
    list_display = ("name", "version", "active")
    list_filter = ("active",)


@admin.register(Assignment)
class AssignmentAdmin(admin.ModelAdmin):
    list_display = ("load", "driver", "carrier", "score", "status", "assigned_at")
    list_filter = ("status",)
    search_fields = ("load__reference", "driver__name")


@admin.register(Bid)
class BidAdmin(admin.ModelAdmin):
    list_display = ("load", "carrier", "amount", "status")
    list_filter = ("status",)


@admin.register(ScoringRun)
class ScoringRunAdmin(admin.ModelAdmin):
    list_display = ("driver", "load", "score", "profile_version", "created_at")
    list_filter = ("profile_version",)


@admin.register(OptimizerRun)
class OptimizerRunAdmin(admin.ModelAdmin):
    list_display = ("id", "assigned_count", "objective", "baseline_objective", "runtime_ms")
