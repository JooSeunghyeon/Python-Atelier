"""functools.cached_property 캐시 무효화와 동시 접근 설계를 검증한다."""

import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cached_property_designs import (
    LockingCachedDescriptor,
    StrategyACachedProperty,
    StrategyAWithBarrier,
    StrategyAWithException,
    StrategyAWithSlots,
    StrategyAWithSlotsAndDict,
    StrategyBProperty,
    StrategyCSetterInvalidation,
    StrategyDLockingDescriptor,
    StrategyDWithBarrier,
    run_cache_hit_scenario,
    run_concurrent_first_access_scenario,
    run_del_invalidation_scenario,
    run_exception_not_cached_scenario,
    run_slots_scenario,
    run_stale_after_change_scenario,
)
from cached_property_probe import compare_strategies


class TestCacheHit(unittest.TestCase):
    """캐시 적중 동작을 고정한다."""
    
    def test_strategy_a_caches_value(self):
        """A는 두 번째 접근에서 재계산하지 않는다."""
        obj = StrategyACachedProperty(5)
        first = obj.doubled
        second = obj.doubled
        self.assertEqual(first, 10)
        self.assertEqual(second, 10)
        self.assertEqual(obj.get_compute_count(), 1)
        self.assertTrue(obj.has_cached_value())
    
    def test_strategy_b_computes_every_time(self):
        """B는 매번 계산한다."""
        obj = StrategyBProperty(5)
        first = obj.doubled
        second = obj.doubled
        self.assertEqual(first, 10)
        self.assertEqual(second, 10)
        self.assertEqual(obj.get_compute_count(), 2)
        self.assertFalse(obj.has_cached_value())
    
    def test_strategy_c_caches_value(self):
        """C는 두 번째 접근에서 재계산하지 않는다."""
        obj = StrategyCSetterInvalidation(5)
        first = obj.doubled
        second = obj.doubled
        self.assertEqual(first, 10)
        self.assertEqual(second, 10)
        self.assertEqual(obj.get_compute_count(), 1)
        self.assertTrue(obj.has_cached_value())
    
    def test_strategy_d_caches_value(self):
        """D는 두 번째 접근에서 재계산하지 않는다."""
        obj = StrategyDLockingDescriptor(5)
        first = obj.doubled
        second = obj.doubled
        self.assertEqual(first, 10)
        self.assertEqual(second, 10)
        self.assertEqual(obj.get_compute_count(), 1)
        self.assertTrue(obj.has_cached_value())


class TestStaleAfterChange(unittest.TestCase):
    """원본 변경 후 stale 동작을 고정한다."""
    
    def test_strategy_a_returns_stale_value(self):
        """A는 원본을 바꿔도 캐시된 옛 값을 돌려준다."""
        obj = StrategyACachedProperty(2)
        first = obj.doubled
        self.assertEqual(first, 4)
        obj.n = 5
        second = obj.doubled
        self.assertEqual(second, 4)
        self.assertEqual(obj.get_compute_count(), 1)
    
    def test_strategy_b_returns_new_value(self):
        """B는 원본을 바꾸면 새 값을 돌려준다."""
        obj = StrategyBProperty(2)
        first = obj.doubled
        self.assertEqual(first, 4)
        obj.n = 5
        second = obj.doubled
        self.assertEqual(second, 10)
        self.assertEqual(obj.get_compute_count(), 2)
    
    def test_strategy_c_returns_new_value_via_setter(self):
        """C는 setter를 거치면 새 값을 계산한다."""
        obj = StrategyCSetterInvalidation(2)
        first = obj.doubled
        self.assertEqual(first, 4)
        obj.n = 5
        second = obj.doubled
        self.assertEqual(second, 10)
        self.assertEqual(obj.get_compute_count(), 2)
    
    def test_strategy_c_stale_on_direct_field_change(self):
        """C는 setter를 우회하고 내부 필드를 직접 바꾸면 stale이다."""
        obj = StrategyCSetterInvalidation(2)
        first = obj.doubled
        self.assertEqual(first, 4)
        obj._n = 5
        second = obj.doubled
        self.assertEqual(second, 4)
        self.assertEqual(obj.get_compute_count(), 1)
    
    def test_strategy_d_returns_stale_value(self):
        """D는 원본을 바꿔도 캐시된 옛 값을 돌려준다."""
        obj = StrategyDLockingDescriptor(2)
        first = obj.doubled
        self.assertEqual(first, 4)
        obj.n = 5
        second = obj.doubled
        self.assertEqual(second, 4)
        self.assertEqual(obj.get_compute_count(), 1)


class TestDelInvalidation(unittest.TestCase):
    """del 무효화 동작을 고정한다."""
    
    def test_strategy_a_del_invalidates(self):
        """A는 del 후 재계산한다."""
        obj = StrategyACachedProperty(3)
        first = obj.doubled
        self.assertEqual(first, 6)
        self.assertEqual(obj.get_compute_count(), 1)
        del obj.doubled
        second = obj.doubled
        self.assertEqual(second, 6)
        self.assertEqual(obj.get_compute_count(), 2)
    
    def test_strategy_c_del_invalidates(self):
        """C는 del 후 재계산한다."""
        obj = StrategyCSetterInvalidation(3)
        first = obj.doubled
        self.assertEqual(first, 6)
        self.assertEqual(obj.get_compute_count(), 1)
        del obj.doubled
        second = obj.doubled
        self.assertEqual(second, 6)
        self.assertEqual(obj.get_compute_count(), 2)
    
    def test_strategy_c_setter_invalidates_before_del(self):
        """C는 setter 무효화 후 del 없이도 재계산한다."""
        obj = StrategyCSetterInvalidation(3)
        first = obj.doubled
        self.assertEqual(first, 6)
        self.assertTrue(obj.has_cached_value())
        obj.n = 7
        self.assertFalse(obj.has_cached_value())
        second = obj.doubled
        self.assertEqual(second, 14)
        self.assertEqual(obj.get_compute_count(), 2)


class TestExceptionNotCached(unittest.TestCase):
    """예외 미저장 동작을 고정한다."""
    
    def test_exception_not_cached(self):
        """계산 예외는 캐시에 저장되지 않는다."""
        obj = StrategyAWithException(True)
        with self.assertRaises(RuntimeError):
            _ = obj.result
        self.assertEqual(obj.get_compute_count(), 1)
        self.assertFalse(obj.has_cached_value())
        with self.assertRaises(RuntimeError):
            _ = obj.result
        self.assertEqual(obj.get_compute_count(), 2)
        self.assertFalse(obj.has_cached_value())
    
    def test_success_after_exception(self):
        """예외 후 조건을 바꾸면 성공 결과를 캐시한다."""
        obj = StrategyAWithException(True)
        with self.assertRaises(RuntimeError):
            _ = obj.result
        self.assertEqual(obj.get_compute_count(), 1)
        obj.should_fail = False
        result = obj.result
        self.assertEqual(result, 42)
        self.assertEqual(obj.get_compute_count(), 2)
        self.assertTrue(obj.has_cached_value())
        result2 = obj.result
        self.assertEqual(result2, 42)
        self.assertEqual(obj.get_compute_count(), 2)


class TestSlots(unittest.TestCase):
    """__slots__ 동작을 고정한다."""
    
    def test_slots_without_dict_raises_typeerror(self):
        """__slots__만 선언하고 __dict__가 없으면 TypeError가 난다."""
        obj = StrategyAWithSlots(7)
        with self.assertRaisesRegex(TypeError, r"No '__dict__' attribute"):
            _ = obj.doubled
    
    def test_slots_with_dict_works(self):
        """__slots__에 __dict__를 넣으면 캐시 가능하다."""
        obj = StrategyAWithSlotsAndDict(7)
        result = obj.doubled
        self.assertEqual(result, 14)
        self.assertEqual(obj.get_compute_count(), 1)
        self.assertTrue(obj.has_cached_value())
        result2 = obj.doubled
        self.assertEqual(result2, 14)
        self.assertEqual(obj.get_compute_count(), 1)


class TestConcurrentFirstAccess(unittest.TestCase):
    """동시 첫 접근 동작을 고정한다."""
    
    @unittest.skipIf(sys.version_info < (3, 12), "3.11 이하 cached_property는 내부 잠금으로 첫 계산을 직렬화한다")
    def test_strategy_a_computes_twice(self):
        """A는 동시 첫 접근 시 계산이 2회 실행된다."""
        barrier = threading.Barrier(2)
        obj = StrategyAWithBarrier(10, barrier)
        results = []
        
        def accessor():
            results.append(obj.doubled)
        
        t1 = threading.Thread(target=accessor, daemon=True)
        t2 = threading.Thread(target=accessor, daemon=True)
        t1.start()
        t2.start()
        t1.join(timeout=1.0)
        t2.join(timeout=1.0)
        
        self.assertEqual(obj.get_compute_count(), 2)
        self.assertFalse(t1.is_alive())
        self.assertFalse(t2.is_alive())
        self.assertEqual(len(results), 2)
        self.assertNotEqual(results[0], results[1])
    
    def test_strategy_d_computes_once(self):
        """D는 동시 첫 접근 시 계산이 1회만 실행된다."""
        barrier = threading.Barrier(2)
        obj = StrategyDWithBarrier(10, barrier)
        results = []
        
        def accessor():
            results.append(obj.access_after_barrier())
        
        t1 = threading.Thread(target=accessor, daemon=True)
        t2 = threading.Thread(target=accessor, daemon=True)
        t1.start()
        t2.start()
        t1.join(timeout=1.0)
        t2.join(timeout=1.0)
        
        self.assertEqual(obj.get_compute_count(), 1)
        self.assertFalse(t1.is_alive())
        self.assertFalse(t2.is_alive())
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], 20)
        # 캐시된 뒤의 접근은 Barrier 없이 바로 캐시를 돌려준다.
        self.assertEqual(obj.doubled, 20)
        self.assertEqual(obj.get_compute_count(), 1)

    def test_strategy_d_uses_locking_descriptor(self):
        """동시 접근 검증 대상은 StrategyDLockingDescriptor와 같은 디스크립터 클래스다."""
        self.assertIsInstance(StrategyDWithBarrier.__dict__["doubled"], LockingCachedDescriptor)
        self.assertIsInstance(StrategyDLockingDescriptor.__dict__["doubled"], LockingCachedDescriptor)


class TestBoundary(unittest.TestCase):
    """경계 조건을 고정한다."""
    
    def test_cache_pop_on_missing_key_silent(self):
        """캐시 삭제 대상이 없을 때 pop이 조용히 통과한다."""
        obj = StrategyCSetterInvalidation(10)
        self.assertFalse(obj.has_cached_value())
        obj.n = 20
        self.assertFalse(obj.has_cached_value())
        result = obj.doubled
        self.assertEqual(result, 40)
        self.assertEqual(obj.get_compute_count(), 1)
    
    def test_multiple_del_on_a(self):
        """A에서 캐시를 여러 번 del해도 에러가 나지 않는다."""
        obj = StrategyACachedProperty(5)
        result = obj.doubled
        self.assertEqual(result, 10)
        del obj.doubled
        self.assertFalse(obj.has_cached_value())
        with self.assertRaises(AttributeError):
            del obj.doubled


class TestScenarioFunctions(unittest.TestCase):
    """시나리오 실행 함수를 고정한다."""
    
    def test_run_cache_hit_scenario(self):
        """run_cache_hit_scenario가 실행된다."""
        for strategy in ["A", "B", "C", "D"]:
            result = run_cache_hit_scenario(strategy)
            self.assertEqual(result.strategy, strategy)
            self.assertIsNotNone(result.value)
            self.assertIsInstance(result.compute_count, int)
    
    def test_run_stale_after_change_scenario(self):
        """run_stale_after_change_scenario가 실행된다."""
        for strategy in ["A", "B", "C", "D"]:
            result = run_stale_after_change_scenario(strategy)
            self.assertEqual(result.strategy, strategy)
    
    def test_run_del_invalidation_scenario(self):
        """run_del_invalidation_scenario가 실행된다."""
        for strategy in ["A", "C"]:
            result = run_del_invalidation_scenario(strategy)
            self.assertEqual(result.strategy, strategy)
            self.assertEqual(result.compute_count, 2)
    
    def test_run_exception_not_cached_scenario(self):
        """run_exception_not_cached_scenario가 실행된다."""
        result = run_exception_not_cached_scenario()
        self.assertEqual(result.strategy, "A_exception")
        self.assertEqual(result.compute_count, 2)
        self.assertFalse(result.cached)
        self.assertEqual(result.exception_type, "RuntimeError")
    
    def test_run_slots_scenario(self):
        """run_slots_scenario가 실행된다."""
        result_no_dict = run_slots_scenario(with_dict=False)
        self.assertEqual(result_no_dict.exception_type, "TypeError")
        result_with_dict = run_slots_scenario(with_dict=True)
        self.assertEqual(result_with_dict.value, 14)
        self.assertTrue(result_with_dict.cached)
    
    def test_run_concurrent_first_access_scenario(self):
        """run_concurrent_first_access_scenario가 실행된다."""
        for strategy in ["A", "D"]:
            result = run_concurrent_first_access_scenario(strategy)
            self.assertEqual(result.strategy, strategy)
            self.assertIsInstance(result.compute_count, int)


class TestCompareStrategiesExecutable(unittest.TestCase):
    """compare_strategies가 실행 가능한지 확인한다."""
    
    def test_compare_runs(self):
        """compare_strategies가 결과를 돌려준다."""
        results = compare_strategies()
        self.assertIsInstance(results, list)
        self.assertGreater(len(results), 0)
        for item in results:
            self.assertIn("scenario", item)
            self.assertIn("strategy", item)
            self.assertIn("compute_count", item)


class TestThreadCleanup(unittest.TestCase):
    """테스트 사이 스레드 누수가 없는지 확인한다."""
    
    def test_thread_count_stable(self):
        """여러 테스트를 실행해도 스레드 수가 증가하지 않는다."""
        initial_count = threading.active_count()
        
        for _ in range(3):
            barrier = threading.Barrier(2)
            obj_a = StrategyAWithBarrier(10, barrier)
            
            def access_a():
                _ = obj_a.doubled
            
            def access_d():
                _ = obj_d.access_after_barrier()
            
            t1 = threading.Thread(target=access_a, daemon=True)
            t2 = threading.Thread(target=access_a, daemon=True)
            t1.start()
            t2.start()
            t1.join(timeout=0.5)
            t2.join(timeout=0.5)
            
            barrier = threading.Barrier(2)
            obj_d = StrategyDWithBarrier(10, barrier)
            t3 = threading.Thread(target=access_d, daemon=True)
            t4 = threading.Thread(target=access_d, daemon=True)
            t3.start()
            t4.start()
            t3.join(timeout=0.5)
            t4.join(timeout=0.5)
        
        deadline = time.monotonic() + 1.0
        while threading.active_count() != initial_count and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(threading.active_count(), initial_count)


if __name__ == "__main__":
    unittest.main()
