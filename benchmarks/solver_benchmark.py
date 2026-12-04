"""Microbenchmark the assignment solvers independently of Django and the DB.

    uv run python benchmarks/solver_benchmark.py

The score matrix is synthetic: ``density`` of driver/load pairs are feasible,
with scores drawn uniformly from [0, 1]. This isolates the greedy scan and the
Hungarian solve from feature computation and I/O.
"""

from __future__ import annotations

import argparse
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apps.dispatch.algorithms.optimizer import greedy_plan, optimal_plan  # noqa: E402


def make_matrix(drivers: int, loads: int, density: float, rng: random.Random):
    scores = {}
    for driver_id in range(drivers):
        for load_id in range(loads):
            if rng.random() < density:
                scores[(driver_id, load_id)] = round(rng.uniform(0.0, 1.0), 6)
    return scores


def time_plan(fn, scores, driver_ids, load_ids) -> tuple[float, float]:
    started = time.perf_counter()
    plan = fn(scores, driver_ids, load_ids)
    return (time.perf_counter() - started) * 1000, plan.objective


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[50, 100, 200, 400])
    parser.add_argument("--density", type=float, default=0.05)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    print("| Drivers | Loads | Feasible pairs | Greedy ms | Optimal ms | Mean gap |")
    print("| ---: | ---: | ---: | ---: | ---: | ---: |")
    for size in args.sizes:
        rng = random.Random(args.seed + size)
        loads = size * 8
        greedy_times: list[float] = []
        optimal_times: list[float] = []
        gaps: list[float] = []
        feasible_pairs = 0
        for _ in range(args.rounds):
            scores = make_matrix(size, loads, args.density, rng)
            feasible_pairs = len(scores)
            driver_ids = list(range(size))
            load_ids = list(range(loads))
            greedy_ms, greedy_obj = time_plan(
                greedy_plan, scores, driver_ids, load_ids
            )
            optimal_ms, optimal_obj = time_plan(
                optimal_plan, scores, driver_ids, load_ids
            )
            greedy_times.append(greedy_ms)
            optimal_times.append(optimal_ms)
            if greedy_obj > 0:
                gaps.append((optimal_obj - greedy_obj) / greedy_obj * 100)
        print(
            f"| {size} | {loads} | {feasible_pairs} | "
            f"{statistics.median(greedy_times):.1f} | "
            f"{statistics.median(optimal_times):.1f} | "
            f"{statistics.mean(gaps):.3f}% |"
        )


if __name__ == "__main__":
    main()
