"""백분위 계산 방식 비교와 표본 하한 검증 설계를 검증한다."""

import math
import random
import statistics
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from latency_percentiles import (
    InsufficientSamples,
    checked_percentile,
    percentile_exclusive,
    percentile_inclusive,
    percentile_nearest_rank,
    percentiles_once,
)
from percentile_probe import compare_methods, measure_recompute_cost


class PercentileRangeTest(unittest.TestCase):
    """결과가 항상 [min, max] 범위 안인지 확인한다."""

    def test_inclusive_always_in_range(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        data_min = min(lat)
        data_max = max(lat)
        for p in [1, 50, 90, 95, 99]:
            with self.subTest(p=p):
                result = percentile_inclusive(lat, p)
                self.assertGreaterEqual(result, data_min)
                self.assertLessEqual(result, data_max)

    def test_nearest_rank_always_in_range(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        data_min = min(lat)
        data_max = max(lat)
        for p in [1, 50, 90, 95, 99, 100]:
            with self.subTest(p=p):
                result = percentile_nearest_rank(lat, p)
                self.assertGreaterEqual(result, data_min)
                self.assertLessEqual(result, data_max)

    def test_nearest_rank_is_actual_element(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        for p in [1, 50, 90, 95, 99, 100]:
            with self.subTest(p=p):
                result = percentile_nearest_rank(lat, p)
                self.assertIn(result, lat)


class PercentileFailureTest(unittest.TestCase):
    """기본 exclusive가 범위를 벗어나는 조용한 실패를 고정한다."""

    def test_exclusive_p95_exceeds_max_on_small_sample(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        data_max = max(lat)
        p95 = percentile_exclusive(lat, 95)
        self.assertGreater(p95, data_max)
        self.assertAlmostEqual(p95, 417.0, places=1)

    def test_exclusive_p99_exceeds_max_on_small_sample(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        data_max = max(lat)
        p99 = percentile_exclusive(lat, 99)
        self.assertGreater(p99, data_max)
        self.assertAlmostEqual(p99, 531.4, places=1)

    def test_exclusive_p1_below_min(self):
        small = [10, 20, 30]
        data_min = min(small)
        p1 = percentile_exclusive(small, 1)
        self.assertLess(p1, data_min)
        self.assertAlmostEqual(p1, 0.4, places=1)

    def test_exclusive_p99_exceeds_max(self):
        small = [10, 20, 30]
        data_max = max(small)
        p99 = percentile_exclusive(small, 99)
        self.assertGreater(p99, data_max)
        self.assertAlmostEqual(p99, 39.6, places=1)

    def test_median_not_in_data(self):
        data = [1, 2]
        result = statistics.median(data)
        self.assertEqual(result, 1.5)
        self.assertNotIn(result, data)


class PercentileConvergenceTest(unittest.TestCase):
    """큰 표본에서 exclusive와 inclusive가 수렴하는지 확인한다."""

    def test_large_sample_convergence(self):
        rng = random.Random(20261202)
        data = [rng.randint(5, 500) for _ in range(20000)]
        p95_exc = percentile_exclusive(data, 95)
        p95_inc = percentile_inclusive(data, 95)
        self.assertAlmostEqual(p95_exc, p95_inc, delta=1.0)


class PercentileOrderInvarianceTest(unittest.TestCase):
    """입력 순서와 무관하게 같은 결과를 돌려주는지 확인한다."""

    def test_sorted_unsorted_same_result(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        sorted_lat = sorted(lat)
        reversed_lat = sorted(lat, reverse=True)
        for p in [50, 90, 95, 99]:
            with self.subTest(p=p):
                self.assertEqual(
                    percentile_exclusive(lat, p),
                    percentile_exclusive(sorted_lat, p),
                )
                self.assertEqual(
                    percentile_inclusive(lat, p),
                    percentile_inclusive(sorted_lat, p),
                )
                self.assertEqual(
                    percentile_nearest_rank(lat, p),
                    percentile_nearest_rank(sorted_lat, p),
                )
                self.assertEqual(
                    percentile_nearest_rank(lat, p),
                    percentile_nearest_rank(reversed_lat, p),
                )


class PercentileMutationTest(unittest.TestCase):
    """원본 리스트를 변경하지 않는지 확인한다."""

    def test_does_not_mutate_input(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        original = lat.copy()
        percentile_exclusive(lat, 95)
        self.assertEqual(lat, original)
        percentile_inclusive(lat, 95)
        self.assertEqual(lat, original)
        percentile_nearest_rank(lat, 95)
        self.assertEqual(lat, original)


class PercentileRangeValidationTest(unittest.TestCase):
    """p 범위 밖 값이 거절되는지 확인한다."""

    def test_exclusive_rejects_p_zero(self):
        with self.assertRaisesRegex(ValueError, r"1~99"):
            percentile_exclusive([1, 2, 3], 0)

    def test_exclusive_rejects_p_100(self):
        with self.assertRaisesRegex(ValueError, r"1~99"):
            percentile_exclusive([1, 2, 3], 100)

    def test_inclusive_rejects_p_zero(self):
        with self.assertRaisesRegex(ValueError, r"1~99"):
            percentile_inclusive([1, 2, 3], 0)

    def test_inclusive_rejects_p_100(self):
        with self.assertRaisesRegex(ValueError, r"1~99"):
            percentile_inclusive([1, 2, 3], 100)

    def test_nearest_rank_rejects_p_zero(self):
        with self.assertRaisesRegex(ValueError, r"0 초과 100 이하"):
            percentile_nearest_rank([1, 2, 3], 0)

    def test_nearest_rank_accepts_p_100(self):
        result = percentile_nearest_rank([1, 2, 3, 4, 5], 100)
        self.assertEqual(result, 5)


class PercentileEmptyDataTest(unittest.TestCase):
    """빈 입력이 거절되는지 확인한다."""

    def test_exclusive_rejects_empty(self):
        if sys.version_info >= (3, 13):
            with self.assertRaisesRegex(statistics.StatisticsError, r"at least one data point"):
                percentile_exclusive([], 50)
        else:
            with self.assertRaisesRegex(statistics.StatisticsError, r"at least two data points"):
                percentile_exclusive([], 50)

    def test_inclusive_rejects_empty(self):
        if sys.version_info >= (3, 13):
            with self.assertRaisesRegex(statistics.StatisticsError, r"at least one data point"):
                percentile_inclusive([], 50)
        else:
            with self.assertRaisesRegex(statistics.StatisticsError, r"at least two data points"):
                percentile_inclusive([], 50)

    def test_nearest_rank_rejects_empty(self):
        with self.assertRaisesRegex(ValueError, r"비어 있다"):
            percentile_nearest_rank([], 50)


class PercentileSingleElementTest(unittest.TestCase):
    """원소 1개일 때 버전별 동작을 확인한다."""

    def test_exclusive_single_element(self):
        if sys.version_info >= (3, 13):
            result = statistics.quantiles([5], n=4, method='exclusive')
            self.assertEqual(result, [5, 5, 5])
        else:
            with self.assertRaises(statistics.StatisticsError):
                statistics.quantiles([5], n=4, method='exclusive')

    def test_inclusive_single_element(self):
        if sys.version_info >= (3, 13):
            result = statistics.quantiles([5], n=4, method='inclusive')
            self.assertEqual(result, [5, 5, 5])
        else:
            with self.assertRaises(statistics.StatisticsError):
                statistics.quantiles([5], n=4, method='inclusive')

    def test_nearest_rank_single_element(self):
        result = percentile_nearest_rank([5], 50)
        self.assertEqual(result, 5)
        result = percentile_nearest_rank([5], 100)
        self.assertEqual(result, 5)


class PercentileAllSameTest(unittest.TestCase):
    """모든 값이 동일할 때 동작을 확인한다."""

    def test_all_same_values(self):
        data = [10] * 100
        self.assertEqual(percentile_exclusive(data, 50), 10.0)
        self.assertEqual(percentile_inclusive(data, 50), 10.0)
        self.assertEqual(percentile_nearest_rank(data, 50), 10)
        self.assertEqual(percentile_nearest_rank(data, 100), 10)


class PercentileNearestRankBoundaryTest(unittest.TestCase):
    """nearest-rank의 경계 조건을 확인한다."""

    def test_p100_returns_max(self):
        data = [1, 2, 3, 4, 5]
        result = percentile_nearest_rank(data, 100)
        self.assertEqual(result, 5)

    def test_p1_returns_actual_element(self):
        data = [1, 2, 3, 4, 5]
        result = percentile_nearest_rank(data, 1)
        self.assertEqual(result, 1)

    def test_p50_returns_actual_element(self):
        data = [1, 2, 3, 4, 5]
        result = percentile_nearest_rank(data, 50)
        self.assertEqual(result, 3)


class PercentileTypeTest(unittest.TestCase):
    """입력 타입과 결과 타입을 확인한다."""

    def test_int_input_float_output(self):
        data = [1, 2, 3, 4]
        result = statistics.quantiles(data, n=4, method='exclusive')
        for val in result:
            self.assertIsInstance(val, float)

    def test_rejects_none_in_data(self):
        with self.assertRaises(TypeError):
            percentile_exclusive([1, 2, None, 4], 50)

    def test_rejects_string_in_data(self):
        with self.assertRaises(TypeError):
            percentile_exclusive([1, 2, "3", 4], 50)

    def test_bool_data_treated_as_int(self):
        result = percentile_nearest_rank([True, False, True, True], 50)
        self.assertEqual(result, True)
        result2 = percentile_nearest_rank([False, False, True, True], 50)
        self.assertEqual(result2, False)

    def test_negative_latency_allowed(self):
        result = percentile_nearest_rank([-10, -5, 0, 5, 10], 50)
        self.assertEqual(result, 0)


class PercentilePTypeTest(unittest.TestCase):
    """p 타입 검증을 확인한다."""

    def test_exclusive_rejects_bool_p(self):
        with self.assertRaisesRegex(TypeError, r"bool이 아닌 int"):
            percentile_exclusive([1, 2, 3, 4, 5], True)

    def test_exclusive_rejects_float_p(self):
        with self.assertRaisesRegex(TypeError, r"bool이 아닌 int"):
            percentile_exclusive([1, 2, 3, 4, 5], 95.0)

    def test_inclusive_rejects_bool_p(self):
        with self.assertRaisesRegex(TypeError, r"bool이 아닌 int"):
            percentile_inclusive([1, 2, 3, 4, 5], True)

    def test_inclusive_rejects_float_p(self):
        with self.assertRaisesRegex(TypeError, r"bool이 아닌 int"):
            percentile_inclusive([1, 2, 3, 4, 5], 95.0)

    def test_nearest_rank_rejects_bool_p(self):
        with self.assertRaisesRegex(TypeError, r"bool이 될 수 없다"):
            percentile_nearest_rank([1, 2, 3, 4, 5], True)

    def test_nearest_rank_accepts_float_p(self):
        result = percentile_nearest_rank([1, 2, 3, 4, 5], 50.0)
        self.assertEqual(result, 3)

    def test_nearest_rank_rejects_string_p(self):
        with self.assertRaisesRegex(TypeError, r"숫자여야 한다"):
            percentile_nearest_rank([1, 2, 3, 4, 5], "50")

    def test_percentiles_once_exclusive_rejects_bool_p(self):
        with self.assertRaisesRegex(TypeError, r"bool이 아닌 int"):
            percentiles_once([1, 2, 3, 4, 5], [50, True], method="exclusive")

    def test_percentiles_once_nearest_rank_rejects_bool_p(self):
        with self.assertRaisesRegex(TypeError, r"bool이 될 수 없다"):
            percentiles_once([1, 2, 3, 4, 5], [50, True], method="nearest-rank")

    def test_checked_percentile_exclusive_rejects_bool_p(self):
        data = list(range(100))
        with self.assertRaisesRegex(TypeError, r"bool이 아닌 int"):
            checked_percentile(data, True, min_samples=20, method="exclusive")


class PercentileQuantilesEdgeCaseTest(unittest.TestCase):
    """quantiles의 경계 조건을 확인한다."""

    def test_quantiles_n1_returns_empty(self):
        result = statistics.quantiles([1, 2, 3], n=1)
        self.assertEqual(result, [])


class CheckedPercentileTest(unittest.TestCase):
    """checked_percentile의 표본 하한 검사를 확인한다."""

    def test_sufficient_samples(self):
        rng = random.Random(20261202)
        data = [rng.randint(5, 500) for _ in range(100)]
        result = checked_percentile(data, 95, min_samples=20)
        self.assertEqual(result, 448)

    def test_insufficient_samples(self):
        data = [1, 2, 3, 4, 5]
        with self.assertRaisesRegex(InsufficientSamples, r"최소 20개 필요, 실제 5개"):
            checked_percentile(data, 95, min_samples=20)

    def test_exact_min_samples(self):
        data = list(range(20))
        result = checked_percentile(data, 50, min_samples=20)
        self.assertEqual(result, 9)

    def test_one_below_min_samples(self):
        data = list(range(19))
        with self.assertRaises(InsufficientSamples):
            checked_percentile(data, 50, min_samples=20)

    def test_invalid_method(self):
        data = list(range(100))
        with self.assertRaisesRegex(ValueError, r"알 수 없는 method"):
            checked_percentile(data, 50, min_samples=20, method="invalid")

    def test_method_exclusive(self):
        data = list(range(100))
        result = checked_percentile(data, 50, min_samples=20, method="exclusive")
        self.assertEqual(result, 49.5)

    def test_method_inclusive(self):
        data = list(range(100))
        result = checked_percentile(data, 50, min_samples=20, method="inclusive")
        self.assertEqual(result, 49.5)


class PercentilesOnceTest(unittest.TestCase):
    """percentiles_once가 여러 백분위를 한 번에 계산하는지 확인한다."""

    def test_multiple_percentiles_nearest_rank(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        ps = [50, 90, 95, 99]
        result = percentiles_once(lat, ps, method="nearest-rank")
        self.assertEqual(len(result), len(ps))
        for p in ps:
            self.assertIn(p, result)
            self.assertEqual(result[p], percentile_nearest_rank(lat, p))

    def test_multiple_percentiles_exclusive(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        ps = [50, 90, 95, 99]
        result = percentiles_once(lat, ps, method="exclusive")
        self.assertEqual(len(result), len(ps))
        for p in ps:
            self.assertIn(p, result)
            self.assertEqual(result[p], percentile_exclusive(lat, p))

    def test_multiple_percentiles_inclusive(self):
        lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]
        ps = [50, 90, 95, 99]
        result = percentiles_once(lat, ps, method="inclusive")
        self.assertEqual(len(result), len(ps))
        for p in ps:
            self.assertIn(p, result)
            self.assertEqual(result[p], percentile_inclusive(lat, p))

    def test_empty_data_rejected(self):
        with self.assertRaisesRegex(ValueError, r"비어 있다"):
            percentiles_once([], [50], method="nearest-rank")

    def test_p100_with_nearest_rank(self):
        result = percentiles_once([1, 2, 3, 4, 5], [50, 100], method="nearest-rank")
        self.assertEqual(result[100], 5)

    def test_p100_with_quantiles_rejected(self):
        with self.assertRaisesRegex(ValueError, r"p=100을 지원하지 않는다"):
            percentiles_once([1, 2, 3, 4, 5], [50, 100], method="exclusive")


class CompareMethodsTest(unittest.TestCase):
    """compare_methods가 실행 가능한지 확인한다."""

    def test_compare_runs(self):
        result = compare_methods()
        self.assertIsInstance(result, list)
        self.assertGreater(len(result), 0)
        for item in result:
            self.assertIn("name", item)
            self.assertIn("count", item)
            self.assertIn("methods", item)

    def test_identifies_out_of_range(self):
        result = compare_methods()
        lat_10 = next(r for r in result if r["name"] == "latency 10개")
        p95 = lat_10["methods"]["p95"]
        self.assertTrue(p95["out_of_range"]["exclusive"])
        self.assertFalse(p95["out_of_range"]["inclusive"])
        self.assertFalse(p95["out_of_range"]["nearest-rank"])


class PerformanceComparisonTest(unittest.TestCase):
    """measure_recompute_cost가 실행 가능하고 방향을 확인한다."""

    def test_comparison_runs(self):
        result = measure_recompute_cost(repeat=5)
        self.assertIn("recompute_each", result)
        self.assertIn("once_exclusive", result)
        self.assertIn("once_nearest_rank", result)
        self.assertIn("ratio_recompute_vs_once", result)
        self.assertGreater(result["recompute_each"], 0)
        self.assertGreater(result["once_exclusive"], 0)
        self.assertGreater(result["once_nearest_rank"], 0)

    def test_recompute_slower_than_once(self):
        result = measure_recompute_cost(repeat=10)
        self.assertGreater(result["recompute_each"], result["once_exclusive"])


if __name__ == "__main__":
    unittest.main()
