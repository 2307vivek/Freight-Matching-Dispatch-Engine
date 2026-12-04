"""Great-circle distance helpers.

Freight distances use a road factor because shippers care about driveable
miles, not straight-line miles. No external routing service is required.
"""

from __future__ import annotations

import math

EARTH_RADIUS_MILES = 3958.8
ROAD_FACTOR = 1.18
AVERAGE_SPEED_MPH = 52.0


def haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line distance in miles between two coordinates."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def road_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Estimated driveable miles (great-circle distance scaled by road factor)."""
    return haversine_miles(lat1, lng1, lat2, lng2) * ROAD_FACTOR


def drive_minutes(miles: float, speed_mph: float = AVERAGE_SPEED_MPH) -> float:
    """Estimated driving time in minutes."""
    if miles <= 0:
        return 0.0
    return miles / speed_mph * 60.0


def bounding_box(lat: float, lng: float, radius_miles: float) -> tuple[float, float, float, float]:
    """Return (min_lat, max_lat, min_lng, max_lng) covering the radius."""
    lat_delta = radius_miles / 69.0
    # Guard against division by zero near the poles.
    lng_scale = max(math.cos(math.radians(lat)), 0.01)
    lng_delta = radius_miles / (69.0 * lng_scale)
    return lat - lat_delta, lat + lat_delta, lng - lng_delta, lng + lng_delta
