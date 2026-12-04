"""Immutable value objects passed between the ORM layer and the algorithms."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class HOSState:
    drive_minutes_remaining: int
    duty_minutes_remaining: int
    available_at: datetime


@dataclass(frozen=True, slots=True)
class DriverContext:
    id: int
    carrier_id: int
    lat: float
    lng: float
    home_state: str
    status: str
    max_deadhead_miles: int
    hazmat_endorsed: bool
    equipment_type: str
    max_weight_lbs: int
    hazmat_capable: bool
    carrier_rating: float
    hos: HOSState | None


@dataclass(frozen=True, slots=True)
class LoadContext:
    id: int
    origin_lat: float
    origin_lng: float
    dest_lat: float
    dest_lng: float
    origin_state: str
    dest_state: str
    pickup_window_start: datetime
    pickup_window_end: datetime
    weight_lbs: int
    equipment_required: str
    hazmat: bool
    rate_usd: float
    distance_miles: int
    shipper_rating: float


@dataclass(frozen=True, slots=True)
class LaneStats:
    median_rate_per_mile: float


@dataclass(frozen=True, slots=True)
class ScoreResult:
    driver_id: int
    load_id: int
    score: float
    features: dict[str, float]
    contributions: dict[str, float]
    deadhead_miles: float
    drive_minutes: float
    eta_pickup: datetime


@dataclass(frozen=True, slots=True)
class Rejection:
    driver_id: int
    load_id: int
    reason: str


@dataclass(frozen=True, slots=True)
class PlanPair:
    driver_id: int
    load_id: int
    score: float


@dataclass(frozen=True, slots=True)
class Plan:
    pairs: tuple[PlanPair, ...]
    objective: float
    assigned_count: int
    unassigned_driver_ids: tuple[int, ...]
    unassigned_load_ids: tuple[int, ...]

    @property
    def mean_score(self) -> float:
        if not self.pairs:
            return 0.0
        return self.objective / len(self.pairs)
