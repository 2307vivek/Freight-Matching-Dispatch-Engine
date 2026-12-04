"""Application services: orchestrate queries, algorithms and persistence.

Views stay thin; everything with business meaning lives here.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.fleet.models import Driver, DriverStatus, Truck
from apps.freight.models import Load, LoadStatus

from . import cache, selectors
from .algorithms.constraints import rejection_reason
from .algorithms.optimizer import compare_plans
from .algorithms.scoring import (
    DEFAULT_WEIGHTS,
    normalise_weights,
    score_pair,
)
from .algorithms.types import Rejection, ScoreResult
from .models import (
    ACTIVE_ASSIGNMENT_STATUSES,
    Assignment,
    AssignmentStatus,
    OptimizerRun,
    ScoringRun,
)

MAX_RECOMMENDATIONS = 50
MAX_OPTIMIZE_DRIVERS = 200
MAX_OPTIMIZE_LOADS = 1000
CANDIDATES_PER_DRIVER = 50


class DispatchError(Exception):
    """Base class for expected dispatch failures."""

    status_code = 400
    code = "dispatch_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class NotFoundError(DispatchError):
    status_code = 404
    code = "not_found"


class ConflictError(DispatchError):
    status_code = 409
    code = "conflict"


@dataclass(frozen=True)
class Profile:
    name: str
    version: int
    weights: dict[str, float]


def resolve_profile() -> Profile:
    row = selectors.active_profile(settings.DISPATCH_SCORING_PROFILE)
    if row is None:
        return Profile(name="default", version=1, weights=dict(DEFAULT_WEIGHTS))
    return Profile(
        name=row.name,
        version=row.version,
        weights=normalise_weights(row.weights or DEFAULT_WEIGHTS),
    )


def profile_key(profile: Profile) -> str:
    return f"{profile.name}@v{profile.version}"


# ---------------------------------------------------------------------------
# Recommendations
# ---------------------------------------------------------------------------
def recommend_loads(
    driver_id: int,
    *,
    k: int = 10,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Rank the best loads for one driver, with explanations."""
    k = max(1, min(k, MAX_RECOMMENDATIONS))
    profile = resolve_profile()
    key = cache.recommendation_key(driver_id, k, profile_key(profile))

    if use_cache:
        cached = cache.get_json(key)
        if cached is not None:
            cached["cached"] = True
            return cached

    try:
        driver = Driver.objects.select_related("carrier").get(pk=driver_id)
    except Driver.DoesNotExist as exc:
        raise NotFoundError(f"Driver {driver_id} does not exist") from exc

    truck = Truck.objects.filter(driver_id=driver_id).first()
    if truck is None:
        raise ConflictError("Driver has no truck assigned", code="driver_without_truck")

    now = timezone.now()
    loads = selectors.candidate_loads(driver, truck, now=now)
    contexts = selectors.driver_contexts([driver_id], drivers=[driver], trucks={driver_id: truck})
    driver_ctx = contexts.get(driver_id)
    if driver_ctx is None:  # pragma: no cover - defensive
        raise NotFoundError(f"Driver {driver_id} could not be contextualised")

    load_ctxs = {load.id: selectors.load_context_from_model(load) for load in loads}
    lane_stats = selectors.lane_stats_for(
        (load.origin_state, load.dest_state) for load in loads
    )
    history = selectors.lane_history_counts([driver_id]).get(driver_id, {})
    backhaul = selectors.backhaul_counts({load.dest_state for load in loads}, now)

    scored: list[ScoreResult] = []
    rejected: list[Rejection] = []
    for load in loads:
        result = score_pair(
            driver_ctx,
            load_ctxs[load.id],
            lane_stats=lane_stats.get((load.origin_state, load.dest_state)),
            lane_history_count=history.get((load.origin_state, load.dest_state), 0),
            backhaul_count=backhaul.get(load.dest_state, 0),
            weights=profile.weights,
        )
        if isinstance(result, Rejection):
            rejected.append(result)
        else:
            scored.append(result)

    scored.sort(key=lambda item: (-item.score, item.load_id))
    top = scored[:k]
    _persist_scoring_runs(driver_id, top, profile)

    payload: dict[str, Any] = {
        "driver": driver_id,
        "profile": profile_key(profile),
        "generated_at": now.isoformat(),
        "candidate_count": len(loads),
        "results": [_score_payload(result) for result in top],
        "rejected": [
            {"load": rejection.load_id, "reason": rejection.reason}
            for rejection in rejected[:20]
        ],
        "cached": False,
    }
    if use_cache:
        cache.set_json(key, payload)
    return payload


def score_breakdown(driver_id: int, load_id: int) -> dict[str, Any]:
    """Explain a single pair, including the hard-constraint outcome."""
    profile = resolve_profile()
    contexts = selectors.driver_contexts([driver_id])
    driver_ctx = contexts.get(driver_id)
    if driver_ctx is None:
        raise NotFoundError(f"Driver {driver_id} does not exist")

    load = (
        Load.objects.select_related("shipper").filter(pk=load_id).first()
    )
    if load is None:
        raise NotFoundError(f"Load {load_id} does not exist")
    load_ctx = selectors.load_context_from_model(load)
    history = selectors.lane_history_counts([driver_id]).get(driver_id, {})
    lane_stats = selectors.lane_stats_for([(load.origin_state, load.dest_state)])
    backhaul = selectors.backhaul_counts([load.dest_state], timezone.now())

    result = score_pair(
        driver_ctx,
        load_ctx,
        lane_stats=lane_stats.get((load.origin_state, load.dest_state)),
        lane_history_count=history.get((load.origin_state, load.dest_state), 0),
        backhaul_count=backhaul.get(load.dest_state, 0),
        weights=profile.weights,
    )
    if isinstance(result, Rejection):
        return {
            "driver": driver_id,
            "load": load_id,
            "profile": profile_key(profile),
            "feasible": False,
            "reason": result.reason,
        }
    payload = _score_payload(result)
    payload.update(
        {"driver": driver_id, "load": load_id, "profile": profile_key(profile), "feasible": True}
    )
    return payload


def _persist_scoring_runs(
    driver_id: int, results: list[ScoreResult], profile: Profile
) -> None:
    if not results:
        return
    ScoringRun.objects.bulk_create(
        [
            ScoringRun(
                driver_id=driver_id,
                load_id=result.load_id,
                score=result.score,
                features={"features": result.features, "contributions": result.contributions},
                profile_version=profile_key(profile),
            )
            for result in results
        ],
        batch_size=100,
    )


def _score_payload(result: ScoreResult) -> dict[str, Any]:
    return {
        "load": result.load_id,
        "score": result.score,
        "deadhead_miles": result.deadhead_miles,
        "drive_minutes": result.drive_minutes,
        "eta_pickup": result.eta_pickup.isoformat(),
        "features": result.features,
        "contributions": result.contributions,
    }


# ---------------------------------------------------------------------------
# Batch optimisation
# ---------------------------------------------------------------------------
def optimize_assignments(
    *,
    driver_ids: list[int] | None = None,
    load_ids: list[int] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Compare greedy dispatch with the optimal assignment for a batch."""
    profile = resolve_profile()
    started = time.perf_counter()
    now = timezone.now()

    driver_ids = driver_ids or selectors.available_driver_ids(limit=100)
    if len(driver_ids) > MAX_OPTIMIZE_DRIVERS:
        raise DispatchError(f"At most {MAX_OPTIMIZE_DRIVERS} drivers per optimisation")
    if load_ids is not None and len(load_ids) > MAX_OPTIMIZE_LOADS:
        raise DispatchError(f"At most {MAX_OPTIMIZE_LOADS} loads per optimisation")

    drivers = {
        driver.id: driver
        for driver in Driver.objects.select_related("carrier").filter(id__in=driver_ids)
    }
    trucks = {
        truck.driver_id: truck for truck in Truck.objects.filter(driver_id__in=driver_ids)
    }
    contexts = selectors.driver_contexts(
        driver_ids, drivers=list(drivers.values()), trucks=trucks
    )
    present_driver_ids = [driver_id for driver_id in driver_ids if driver_id in contexts]

    if load_ids:
        load_ctxs = selectors.load_contexts(load_ids)
        candidate_map: dict[int, list] = {
            driver_id: list(load_ctxs.values()) for driver_id in present_driver_ids
        }
    else:
        candidate_map = {}
        load_ctxs = {}
        for driver_id in present_driver_ids:
            driver = drivers.get(driver_id)
            truck = trucks.get(driver_id)
            if driver is None or truck is None:
                continue
            loads = selectors.candidate_loads(
                driver, truck, now=now, limit=CANDIDATES_PER_DRIVER
            )
            contexts_for_driver = [selectors.load_context_from_model(load) for load in loads]
            candidate_map[driver_id] = contexts_for_driver
            for load_ctx in contexts_for_driver:
                load_ctxs[load_ctx.id] = load_ctx

    lane_stats = selectors.lane_stats_for(
        (load.origin_state, load.dest_state) for load in load_ctxs.values()
    )
    history = selectors.lane_history_counts(present_driver_ids)
    backhaul = selectors.backhaul_counts({load.dest_state for load in load_ctxs.values()}, now)

    scores: dict[tuple[int, int], float] = {}
    rejections: list[dict[str, Any]] = []
    for driver_id, loads in candidate_map.items():
        driver_ctx = contexts.get(driver_id)
        if driver_ctx is None:
            continue
        driver_history = history.get(driver_id, {})
        for load_ctx in loads:
            result = score_pair(
                driver_ctx,
                load_ctx,
                lane_stats=lane_stats.get((load_ctx.origin_state, load_ctx.dest_state)),
                lane_history_count=driver_history.get(
                    (load_ctx.origin_state, load_ctx.dest_state), 0
                ),
                backhaul_count=backhaul.get(load_ctx.dest_state, 0),
                weights=profile.weights,
            )
            if isinstance(result, Rejection):
                rejections.append(
                    {"driver": result.driver_id, "load": result.load_id, "reason": result.reason}
                )
            else:
                scores[(result.driver_id, result.load_id)] = result.score

    all_load_ids = tuple(load_ctxs.keys())
    comparison = compare_plans(scores, present_driver_ids, all_load_ids)
    runtime_ms = round((time.perf_counter() - started) * 1000, 2)

    payload = {
        "profile": profile_key(profile),
        "generated_at": now.isoformat(),
        "inputs": {
            "driver_count": len(present_driver_ids),
            "load_count": len(all_load_ids),
            "feasible_pairs": len(scores),
        },
        "optimal": _plan_payload(comparison.optimal),
        "greedy": _plan_payload(comparison.greedy),
        "improvement": {
            "objective_gain": comparison.objective_gain,
            "relative_gain": round(comparison.relative_gain, 6),
            "coverage_gain": comparison.coverage_gain,
        },
        "rejections": rejections[:50],
        "runtime_ms": runtime_ms,
    }

    if persist:
        OptimizerRun.objects.create(
            driver_ids=present_driver_ids,
            load_ids=list(all_load_ids),
            objective=comparison.optimal.objective,
            baseline_objective=comparison.greedy.objective,
            assigned_count=comparison.optimal.assigned_count,
            runtime_ms=runtime_ms,
            plan=[
                {"driver": pair.driver_id, "load": pair.load_id, "score": pair.score}
                for pair in comparison.optimal.pairs
            ],
        )

    return payload


def _plan_payload(plan) -> dict[str, Any]:
    return {
        "objective": plan.objective,
        "mean_score": round(plan.mean_score, 6),
        "assigned_count": plan.assigned_count,
        "pairs": [
            {"driver": pair.driver_id, "load": pair.load_id, "score": pair.score}
            for pair in plan.pairs
        ],
        "unassigned_driver_ids": list(plan.unassigned_driver_ids),
        "unassigned_load_ids": list(plan.unassigned_load_ids),
    }


# ---------------------------------------------------------------------------
# Assignment
# ---------------------------------------------------------------------------
def assign_load(
    *,
    load_id: int,
    driver_id: int,
    idempotency_key: str | None = None,
) -> Assignment:
    """Atomically assign a load to a driver.

    Hard constraints (equipment, hours of service, capacity) are always
    enforced; the score is recorded for audit and ranking.
    """
    if idempotency_key:
        existing = Assignment.objects.filter(idempotency_key=idempotency_key).first()
        if existing is not None:
            return existing

    with transaction.atomic():
        load = (
            Load.objects.select_for_update()
            .select_related("shipper")
            .filter(pk=load_id)
            .first()
        )
        if load is None:
            raise NotFoundError(f"Load {load_id} does not exist")
        if load.status != LoadStatus.POSTED:
            raise ConflictError(
                f"Load {load_id} is not available (status={load.status})", code="load_unavailable"
            )

        driver = (
            Driver.objects.select_for_update()
            .select_related("carrier")
            .filter(pk=driver_id)
            .first()
        )
        if driver is None:
            raise NotFoundError(f"Driver {driver_id} does not exist")

        driver_ctx = selectors.driver_contexts([driver_id]).get(driver_id)
        if driver_ctx is None:  # pragma: no cover - defensive
            raise NotFoundError(f"Driver {driver_id} could not be contextualised")

        load_ctx = selectors.load_context_from_model(load)
        reason = rejection_reason(driver_ctx, load_ctx)
        if reason is not None:
            raise ConflictError(
                f"Driver {driver_id} cannot take load {load_id}: {reason}", code=reason
            )

        profile = resolve_profile()
        history = selectors.lane_history_counts([driver_id]).get(driver_id, {})
        lane_stats = selectors.lane_stats_for([(load.origin_state, load.dest_state)])
        backhaul = selectors.backhaul_counts([load.dest_state], timezone.now())
        scored = score_pair(
            driver_ctx,
            load_ctx,
            lane_stats=lane_stats.get((load.origin_state, load.dest_state)),
            lane_history_count=history.get((load.origin_state, load.dest_state), 0),
            backhaul_count=backhaul.get(load.dest_state, 0),
            weights=profile.weights,
        )
        score = scored.score if isinstance(scored, ScoreResult) else 0.0

        try:
            assignment = Assignment.objects.create(
                load=load,
                driver=driver,
                carrier=driver.carrier,
                score=score,
                status=AssignmentStatus.ACTIVE,
                idempotency_key=idempotency_key,
            )
        except IntegrityError as exc:
            if idempotency_key:
                existing = Assignment.objects.filter(
                    idempotency_key=idempotency_key
                ).first()
                if existing is not None:
                    return existing
            raise ConflictError(
                "Load or driver already has an active assignment", code="already_assigned"
            ) from exc

        load.status = LoadStatus.ASSIGNED
        load.save(update_fields=["status", "updated_at"])
        driver.status = DriverStatus.ON_LOAD
        driver.save(update_fields=["status", "updated_at"])
        ScoringRun.objects.create(
            driver=driver,
            load=load,
            score=score,
            features={"features": scored.features, "contributions": scored.contributions},
            profile_version=profile_key(profile),
        )
        transaction.on_commit(cache.bump_epoch)

    return assignment


def cancel_assignment(assignment_id: int) -> Assignment:
    with transaction.atomic():
        assignment = (
            Assignment.objects.select_for_update()
            .select_related("load", "driver")
            .filter(pk=assignment_id)
            .first()
        )
        if assignment is None:
            raise NotFoundError(f"Assignment {assignment_id} does not exist")
        if assignment.status not in ACTIVE_ASSIGNMENT_STATUSES:
            raise ConflictError(
                f"Assignment {assignment_id} is already {assignment.status}",
                code="assignment_closed",
            )
        assignment.status = AssignmentStatus.CANCELLED
        assignment.save(update_fields=["status", "updated_at"])
        assignment.load.status = LoadStatus.POSTED
        assignment.load.save(update_fields=["status", "updated_at"])
        assignment.driver.status = DriverStatus.AVAILABLE
        assignment.driver.save(update_fields=["status", "updated_at"])
        transaction.on_commit(cache.bump_epoch)
    return assignment


def parse_datetime(value: str | datetime) -> datetime:  # pragma: no cover - helper
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)
