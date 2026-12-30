"""한 패스 스트림 표본 설계의 정상·실패·경계·편향·메모리를 검증한다."""

from __future__ import annotations

import random
import sys
import tracemalloc
import unittest
from pathlib import Path
from typing import Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from reservoir_sampling import (
    FixedProbabilitySampler,
    MaterializedSampler,
    PrefixSampler,
    RandomPrioritySampler,
    ReservoirSampler,
    sample_stream,
)


class _CountingIterable:
    """소비 여부를 기록하는 이터러블."""

    def __init__(self, items: list[int]) -> None:
        self.items = items
        self.consumed = 0

    def __iter__(self) -> Iterator[int]:
        for item in self.items:
            self.consumed += 1
            yield item


class _FailingAfter:
    """n개 이후 예외를 내는 이터레이터."""

    def __init__(self, values: list[int], fail_after: int) -> None:
        self._values = values
        self._fail_after = fail_after
        self._index = 0

    def __iter__(self) -> Iterator[int]:
        return self

    def __next__(self) -> int:
        if self._index >= self._fail_after:
            raise RuntimeError("source failed")
        if self._index >= len(self._values):
            raise StopIteration
        value = self._values[self._index]
        self._index += 1
        return value


class PrefixSamplerTests(unittest.TestCase):
    def test_takes_only_first_k(self) -> None:
        actual = PrefixSampler().sample(range(100), 5)
        self.assertEqual(actual, [0, 1, 2, 3, 4])

    def test_later_items_never_appear(self) -> None:
        sample = PrefixSampler().sample(range(1000), 10)
        self.assertTrue(all(item < 10 for item in sample))
        self.assertNotIn(999, sample)
        self.assertNotIn(500, sample)


class FixedProbabilityBiasTests(unittest.TestCase):
    def test_later_items_overrepresented_across_seeded_trials(self) -> None:
        sampler = FixedProbabilitySampler(accept_probability=0.5)
        n = 40
        k = 5
        trials = 4000
        early_hits = 0
        late_hits = 0
        early_item = 0
        late_item = n - 1
        for trial in range(trials):
            rng = random.Random(10_000 + trial)
            sample = sampler.sample(range(n), k, rng=rng)
            if early_item in sample:
                early_hits += 1
            if late_item in sample:
                late_hits += 1
        self.assertGreater(late_hits, early_hits)
        self.assertGreater(late_hits / trials, early_hits / trials + 0.05)


class MaterializedSamplerTests(unittest.TestCase):
    def test_random_sample_on_generator_raises_type_error(self) -> None:
        rng = random.Random(1)

        def gen() -> Iterator[int]:
            yield from range(10)

        with self.assertRaises(TypeError):
            MaterializedSampler.sample_generator_directly(gen(), 3, rng=rng)

    def test_materialize_then_sample_works(self) -> None:
        rng = random.Random(7)
        actual = MaterializedSampler().sample(range(10), 3, rng=rng)
        expected = random.Random(7).sample(list(range(10)), 3)
        self.assertEqual(actual, expected)

    def test_materialize_uses_memory_proportional_to_stream(self) -> None:
        payload = b"x" * 256

        def stream(n: int) -> Iterator[bytes]:
            for _ in range(n):
                yield payload

        def peak_for(n: int) -> int:
            tracemalloc.start()
            try:
                before = tracemalloc.get_traced_memory()[0]
                MaterializedSampler().sample(stream(n), 5, rng=random.Random(1))
                after, peak = tracemalloc.get_traced_memory()
                return max(peak - before, after - before)
            finally:
                tracemalloc.stop()

        small = peak_for(200)
        large = peak_for(4000)
        self.assertGreater(large, small * 3)


class ReservoirSamplerTests(unittest.TestCase):
    def test_sample_size_and_subset(self) -> None:
        rng = random.Random(42)
        source = list(range(50))
        actual = ReservoirSampler(5, rng=rng).sample(source)
        self.assertEqual(len(actual), 5)
        self.assertTrue(set(actual).issubset(set(source)))

    def test_returns_copy_not_internal_state(self) -> None:
        sampler = ReservoirSampler[int](3, rng=random.Random(1))
        for item in range(10):
            sampler.add(item)
        first = sampler.current()
        first[0] = -1
        second = sampler.current()
        self.assertNotEqual(first[0], second[0])

    def test_incremental_add_matches_one_shot(self) -> None:
        seed = 99
        source = list(range(30))
        one_shot = ReservoirSampler(4, rng=random.Random(seed)).sample(source)
        incremental = ReservoirSampler[int](4, rng=random.Random(seed))
        for item in source:
            incremental.add(item)
        self.assertEqual(incremental.current(), one_shot)

    def test_reproducible_with_same_seed(self) -> None:
        source = list(range(100))
        a = ReservoirSampler(7, rng=random.Random(123)).sample(source)
        b = ReservoirSampler(7, rng=random.Random(123)).sample(source)
        self.assertEqual(a, b)

    def test_global_random_state_unchanged(self) -> None:
        before = random.getstate()
        ReservoirSampler(5, rng=random.Random(5)).sample(range(100))
        FixedProbabilitySampler().sample(range(100), 5, rng=random.Random(5))
        MaterializedSampler().sample(range(100), 5, rng=random.Random(5))
        RandomPrioritySampler().sample(range(100), 5, rng=random.Random(5))
        self.assertEqual(random.getstate(), before)

    def test_input_list_not_mutated(self) -> None:
        source = [10, 20, 30, 40, 50]
        original = list(source)
        ReservoirSampler(2, rng=random.Random(2)).sample(source)
        MaterializedSampler().sample(source, 2, rng=random.Random(2))
        self.assertEqual(source, original)

    def test_duplicate_values_are_separate_positions(self) -> None:
        source = [7, 7, 7, 7, 7]
        actual = ReservoirSampler(3, rng=random.Random(1)).sample(source)
        self.assertEqual(actual, [7, 7, 7])

    def test_one_pass_iterator_is_consumed_once(self) -> None:
        counter = _CountingIterable(list(range(20)))
        sample = ReservoirSampler(4, rng=random.Random(3)).sample(counter)
        self.assertEqual(len(sample), 4)
        self.assertEqual(counter.consumed, 20)

    def test_source_exception_propagates_and_partial_state_kept(self) -> None:
        sampler = ReservoirSampler[int](3, rng=random.Random(1))
        failing = _FailingAfter(list(range(100)), fail_after=5)
        with self.assertRaises(RuntimeError):
            for item in failing:
                sampler.add(item)
        self.assertEqual(sampler.seen, 5)
        self.assertEqual(len(sampler.current()), 3)

    def test_sample_stream_helper(self) -> None:
        expected = ReservoirSampler(3, rng=random.Random(8)).sample(range(20))
        actual = sample_stream(range(20), 3, rng=random.Random(8))
        self.assertEqual(actual, expected)


class RandomPrioritySamplerTests(unittest.TestCase):
    def test_size_and_subset(self) -> None:
        actual = RandomPrioritySampler().sample(
            range(25), 4, rng=random.Random(11)
        )
        self.assertEqual(len(actual), 4)
        self.assertTrue(set(actual).issubset(set(range(25))))

    def test_inclusion_frequencies_close_to_algorithm_r(self) -> None:
        n = 30
        k = 5
        trials = 2500
        reservoir_counts = [0] * n
        priority_counts = [0] * n
        for trial in range(trials):
            r_sample = ReservoirSampler(
                k, rng=random.Random(2000 + trial)
            ).sample(range(n))
            p_sample = RandomPrioritySampler().sample(
                range(n), k, rng=random.Random(3000 + trial)
            )
            for item in r_sample:
                reservoir_counts[item] += 1
            for item in p_sample:
                priority_counts[item] += 1
        expected = trials * k / n
        for index in range(n):
            self.assertLess(abs(reservoir_counts[index] - expected), expected * 0.35)
            self.assertLess(abs(priority_counts[index] - expected), expected * 0.35)


class ValidationTests(unittest.TestCase):
    def test_negative_k_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            PrefixSampler().sample(range(3), -1)
        with self.assertRaises(ValueError):
            ReservoirSampler(-1, rng=random.Random(1))

    def test_bool_k_raises_type_error(self) -> None:
        with self.assertRaises(TypeError):
            PrefixSampler().sample(range(3), True)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            MaterializedSampler().sample(range(3), False, rng=random.Random(1))  # type: ignore[arg-type]

    def test_non_int_k_raises_type_error(self) -> None:
        with self.assertRaises(TypeError):
            PrefixSampler().sample(range(3), 2.5)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            FixedProbabilitySampler().sample(
                range(3), "2", rng=random.Random(1)  # type: ignore[arg-type]
            )

    def test_str_and_bytes_rejected(self) -> None:
        with self.assertRaises(TypeError):
            PrefixSampler().sample("abcdef", 2)
        with self.assertRaises(TypeError):
            ReservoirSampler(2, rng=random.Random(1)).sample(b"abcdef")
        with self.assertRaises(TypeError):
            MaterializedSampler().sample(bytearray(b"abcdef"), 2, rng=random.Random(1))

    def test_validation_before_consuming_source(self) -> None:
        counter = _CountingIterable([1, 2, 3])
        with self.assertRaises(TypeError):
            PrefixSampler().sample(counter, True)  # type: ignore[arg-type]
        self.assertEqual(counter.consumed, 0)
        with self.assertRaises(ValueError):
            ReservoirSampler(-5, rng=random.Random(1)).sample(counter)
        self.assertEqual(counter.consumed, 0)
        with self.assertRaises(TypeError):
            MaterializedSampler().sample("abc", 1, rng=random.Random(1))

    def test_invalid_rng_type(self) -> None:
        with self.assertRaises(TypeError):
            ReservoirSampler(1, rng=object())  # type: ignore[arg-type]


class BoundaryTests(unittest.TestCase):
    def test_k_zero_does_not_consume_source(self) -> None:
        counter = _CountingIterable([1, 2, 3, 4])
        self.assertEqual(PrefixSampler().sample(counter, 0), [])
        self.assertEqual(counter.consumed, 0)
        self.assertEqual(
            MaterializedSampler().sample(counter, 0, rng=random.Random(1)), []
        )
        self.assertEqual(counter.consumed, 0)
        self.assertEqual(
            ReservoirSampler(0, rng=random.Random(1)).sample(counter), []
        )
        self.assertEqual(counter.consumed, 0)
        self.assertEqual(
            RandomPrioritySampler().sample(counter, 0, rng=random.Random(1)), []
        )
        self.assertEqual(counter.consumed, 0)
        self.assertEqual(
            FixedProbabilitySampler().sample(counter, 0, rng=random.Random(1)), []
        )
        self.assertEqual(counter.consumed, 0)

    def test_k_one(self) -> None:
        actual = ReservoirSampler(1, rng=random.Random(4)).sample(range(10))
        self.assertEqual(len(actual), 1)
        self.assertIn(actual[0], range(10))

    def test_empty_stream(self) -> None:
        self.assertEqual(PrefixSampler().sample([], 3), [])
        self.assertEqual(
            ReservoirSampler(3, rng=random.Random(1)).sample([]), []
        )
        self.assertEqual(
            MaterializedSampler().sample([], 3, rng=random.Random(1)), []
        )

    def test_fewer_items_than_k(self) -> None:
        source = [1, 2]
        self.assertEqual(PrefixSampler().sample(source, 5), [1, 2])
        self.assertEqual(
            ReservoirSampler(5, rng=random.Random(1)).sample(source), [1, 2]
        )
        self.assertEqual(
            MaterializedSampler().sample(source, 5, rng=random.Random(1)), [1, 2]
        )
        self.assertEqual(
            FixedProbabilitySampler().sample(source, 5, rng=random.Random(1)),
            [1, 2],
        )

    def test_exactly_k_items(self) -> None:
        source = [10, 20, 30]
        self.assertEqual(
            ReservoirSampler(3, rng=random.Random(1)).sample(source),
            [10, 20, 30],
        )
        self.assertEqual(PrefixSampler().sample(source, 3), [10, 20, 30])


class MemoryComparisonTests(unittest.TestCase):
    def test_reservoir_peak_much_smaller_than_materialized(self) -> None:
        payload = b"y" * 128
        n = 8000
        k = 10

        def make_stream() -> Iterator[bytes]:
            for _ in range(n):
                yield payload

        def measure(fn) -> int:
            tracemalloc.start()
            try:
                before = tracemalloc.get_traced_memory()[0]
                fn()
                after, peak = tracemalloc.get_traced_memory()
                return max(peak - before, after - before)
            finally:
                tracemalloc.stop()

        materialized_peak = measure(
            lambda: MaterializedSampler().sample(
                make_stream(), k, rng=random.Random(1)
            )
        )
        reservoir_peak = measure(
            lambda: ReservoirSampler(k, rng=random.Random(1)).sample(make_stream())
        )
        priority_peak = measure(
            lambda: RandomPrioritySampler().sample(
                make_stream(), k, rng=random.Random(1)
            )
        )
        self.assertGreater(materialized_peak, reservoir_peak * 5)
        self.assertGreater(materialized_peak, priority_peak * 3)


class UniformitySmokeTests(unittest.TestCase):
    def test_algorithm_r_not_prefix_biased(self) -> None:
        n = 50
        k = 5
        trials = 3000
        counts = [0] * n
        for trial in range(trials):
            sample = ReservoirSampler(
                k, rng=random.Random(5000 + trial)
            ).sample(range(n))
            for item in sample:
                counts[item] += 1
        early = sum(counts[:10])
        late = sum(counts[-10:])
        self.assertLess(abs(early - late) / trials, 0.4)


if __name__ == "__main__":
    unittest.main()
