"""결정적 비교와 시간·tracemalloc 피크를 출력하는 데모/벤치마크."""

from __future__ import annotations

import platform
import random
import sys
import time
import tracemalloc
from collections.abc import Callable, Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from reservoir_sampling import (
    FixedProbabilitySampler,
    MaterializedSampler,
    PrefixSampler,
    RandomPrioritySampler,
    ReservoirSampler,
)


def _payload_stream(n: int, size: int = 64) -> Iterator[bytes]:
    payload = b"z" * size
    for _ in range(n):
        yield payload


def _measure_time_and_peak(fn: Callable[[], object]) -> tuple[float, int]:
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        started = time.perf_counter()
        fn()
        elapsed = time.perf_counter() - started
        after, peak = tracemalloc.get_traced_memory()
        used = max(peak - before, after - before)
        return elapsed, used
    finally:
        tracemalloc.stop()


def demo_design_comparison() -> None:
    source = list(range(20))
    k = 5
    print("=== deterministic design comparison (range(20), k=5) ===")
    print(f"PrefixSampler: {PrefixSampler().sample(source, k)}")
    print(
        "FixedProbabilitySampler(seed=1): "
        f"{FixedProbabilitySampler(0.5).sample(source, k, rng=random.Random(1))}"
    )
    print(
        "MaterializedSampler(seed=1): "
        f"{MaterializedSampler().sample(source, k, rng=random.Random(1))}"
    )
    print(
        "ReservoirSampler Algorithm R(seed=1): "
        f"{ReservoirSampler(k, rng=random.Random(1)).sample(source)}"
    )
    print(
        "RandomPrioritySampler(seed=1): "
        f"{RandomPrioritySampler().sample(source, k, rng=random.Random(1))}"
    )

    trials = 2000
    n = 40
    early = late = 0
    for trial in range(trials):
        sample = FixedProbabilitySampler(0.5).sample(
            range(n), 5, rng=random.Random(10_000 + trial)
        )
        if 0 in sample:
            early += 1
        if n - 1 in sample:
            late += 1
    print(
        "=== FixedProbability bias (n=40,k=5,trials=2000,seed=10000+) ==="
    )
    print(f"early item 0 hits: {early}")
    print(f"late item 39 hits: {late}")

    r_counts = [0] * n
    p_counts = [0] * n
    for trial in range(trials):
        for item in ReservoirSampler(5, rng=random.Random(2000 + trial)).sample(
            range(n)
        ):
            r_counts[item] += 1
        for item in RandomPrioritySampler().sample(
            range(n), 5, rng=random.Random(3000 + trial)
        ):
            p_counts[item] += 1
    print("=== Algorithm R vs RandomPriority inclusion (first/last) ===")
    print(f"R early0/late39: {r_counts[0]}/{r_counts[-1]}")
    print(f"P early0/late39: {p_counts[0]}/{p_counts[-1]}")


def run_benchmarks() -> None:
    print(f"=== benchmark (Python {platform.python_version()}) ===")
    sizes = (1_000, 50_000)
    k = 20
    for n in sizes:
        rows: list[tuple[str, float, int]] = []
        rows.append(
            (
                "materialized",
                *_measure_time_and_peak(
                    lambda n=n: MaterializedSampler().sample(
                        _payload_stream(n), k, rng=random.Random(1)
                    )
                ),
            )
        )
        rows.append(
            (
                "reservoir_R",
                *_measure_time_and_peak(
                    lambda n=n: ReservoirSampler(k, rng=random.Random(1)).sample(
                        _payload_stream(n)
                    )
                ),
            )
        )
        rows.append(
            (
                "random_priority",
                *_measure_time_and_peak(
                    lambda n=n: RandomPrioritySampler().sample(
                        _payload_stream(n), k, rng=random.Random(1)
                    )
                ),
            )
        )
        print(f"-- n={n}, k={k}, payload=64 bytes --")
        for name, elapsed, peak in rows:
            print(f"{name}: time={elapsed:.6f}s peak_delta={peak} bytes")


def main() -> None:
    demo_design_comparison()
    run_benchmarks()


if __name__ == "__main__":
    main()
