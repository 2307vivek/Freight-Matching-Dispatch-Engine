"""Reproducible performance benchmark for the dispatch engine.

Run against a seeded database:

    uv run python benchmarks/benchmark.py --drivers 30 --optimize-sizes 25 50 100 200

The script prints a Markdown report so results can be pasted into
``docs/PERFORMANCE.md``. It never mutates loads or drivers (optimisations are
run with ``persist=False``).
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
from pathlib import Path

import django

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
django.setup()

from django.core.cache import cache  # noqa: E402
from django.db import connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from apps.dispatch import services  # noqa: E402
from apps.dispatch.selectors import available_driver_ids  # noqa: E402
from apps.fleet.models import Truck  # noqa: E402


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))
    return ordered[index]


def time_call(fn) -> float:
    started = time.perf_counter()
    fn()
    return (time.perf_counter() - started) * 1000


def benchmark_recommendations(driver_count: int) -> None:
    cache.clear()
    drivers = [
        driver_id
        for driver_id in available_driver_ids(limit=driver_count * 4)
        if Truck.objects.filter(driver_id=driver_id).exists()
    ][:driver_count]
    if not drivers:
        raise SystemExit("No available drivers with trucks. Run seed_demo first.")

    # ``use_cache=True`` on a cleared cache is a cold miss that also populates
    # Redis, so the second pass measures true cache hits.
    def lookup(driver_id: int):
        return time_call(
            lambda: services.recommend_loads(driver_id, k=10, use_cache=True)
        )

    cold = [lookup(driver_id) for driver_id in drivers]
    warm = [lookup(driver_id) for driver_id in drivers]

    with CaptureQueriesContext(connection) as captured:
        services.recommend_loads(drivers[0], k=10, use_cache=False)

    print("\n### Recommendations\n")
    print("| Metric | Value |")
    print("| --- | --- |")
    print(f"| Drivers sampled | {len(drivers)} |")
    print(f"| Cold p50 | {statistics.median(cold):.2f} ms |")
    print(f"| Cold p95 | {percentile(cold, 0.95):.2f} ms |")
    print(f"| Cold max | {max(cold):.2f} ms |")
    print(f"| Cached p50 | {statistics.median(warm):.2f} ms |")
    print(f"| Cached p95 | {percentile(warm, 0.95):.2f} ms |")
    print(f"| Queries per cold request | {len(captured)} |")


def benchmark_optimizer(sizes: list[int]) -> None:
    print("\n### Batch optimisation\n")
    print(
        "| Drivers | Loads considered | Feasible pairs | Assigned | "
        "Greedy objective | Optimal objective | Gain | Runtime |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for size in sizes:
        drivers = available_driver_ids(limit=size)
        started = time.perf_counter()
        payload = services.optimize_assignments(driver_ids=drivers, persist=False)
        runtime_ms = (time.perf_counter() - started) * 1000
        inputs = payload["inputs"]
        improvement = payload["improvement"]
        print(
            f"| {inputs['driver_count']} | {inputs['load_count']} | {inputs['feasible_pairs']} | "
            f"{payload['optimal']['assigned_count']} | {payload['greedy']['objective']:.4f} | "
            f"{payload['optimal']['objective']:.4f} | {improvement['relative_gain'] * 100:.3f}% | "
            f"{runtime_ms:.0f} ms |"
        )


def benchmark_optimizer_queries() -> None:
    drivers = available_driver_ids(limit=1)
    with CaptureQueriesContext(connection) as captured:
        services.optimize_assignments(driver_ids=drivers, persist=False)
    print(f"\nQueries per single-driver optimisation: {len(captured)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drivers", type=int, default=30)
    parser.add_argument("--optimize-sizes", type=int, nargs="+", default=[25, 50, 100, 200])
    args = parser.parse_args()

    benchmark_recommendations(args.drivers)
    benchmark_optimizer(args.optimize_sizes)
    benchmark_optimizer_queries()


if __name__ == "__main__":
    main()
