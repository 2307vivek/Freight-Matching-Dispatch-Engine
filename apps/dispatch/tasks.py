"""Background jobs for dispatch."""

from __future__ import annotations

from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from apps.freight.models import Load, LoadStatus

from . import cache, selectors
from .models import Assignment, AssignmentStatus


@shared_task(bind=True, max_retries=3, default_retry_delay=10)
def recompute_recommendations(self, driver_id: int, k: int = 10):
    from .services import DispatchError, recommend_loads

    try:
        payload = recommend_loads(driver_id, k=k, use_cache=False)
    except DispatchError as exc:
        return {"driver": driver_id, "error": exc.code}
    except Exception as exc:  # pragma: no cover - transient failures
        raise self.retry(exc=exc) from exc
    return {"driver": driver_id, "scored": len(payload["results"])}


@shared_task
def run_optimization(driver_ids: list[int] | None = None, load_ids: list[int] | None = None):
    from .services import optimize_assignments

    return optimize_assignments(driver_ids=driver_ids, load_ids=load_ids)


@shared_task
def expire_stale_loads(max_age_hours: int = 1) -> int:
    """Cancel posted loads whose pickup window closed in the past."""
    cutoff = timezone.now() - timedelta(hours=max_age_hours)
    updated = Load.objects.filter(
        status=LoadStatus.POSTED, pickup_window_end__lt=cutoff
    ).update(status=LoadStatus.CANCELLED)
    if updated:
        cache.bump_epoch()
    return updated


@shared_task
def warm_recommendations(limit: int = 25) -> int:
    """Pre-compute recommendation payloads for the first available drivers."""
    from .services import recommend_loads

    # Bump first, then warm: the opposite order would immediately invalidate
    # every key the task just wrote.
    cache.bump_epoch()
    warmed = 0
    for driver_id in selectors.available_driver_ids(limit=limit):
        recommend_loads(driver_id, use_cache=True)
        warmed += 1
    return warmed


@shared_task
def close_stale_assignments() -> int:
    """Safety net: release drivers stuck on assignments that should be done."""
    from apps.fleet.models import DriverStatus

    cutoff = timezone.now() - timedelta(days=7)
    stale = Assignment.objects.filter(
        status=AssignmentStatus.ACTIVE, assigned_at__lt=cutoff
    ).select_related("load", "driver")
    count = 0
    for assignment in stale:
        assignment.status = AssignmentStatus.CANCELLED
        assignment.save(update_fields=["status", "updated_at"])
        assignment.load.status = LoadStatus.POSTED
        assignment.load.save(update_fields=["status", "updated_at"])
        assignment.driver.status = DriverStatus.AVAILABLE
        assignment.driver.save(update_fields=["status", "updated_at"])
        count += 1
    if count:
        cache.bump_epoch()
    return count
