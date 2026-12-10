"""functools.cached_property 캐시 무효화와 동시 접근 설계 비교를 제공한다.

4가지 설계:
A) cached_property 그대로: 캐시 적중, 원본 변경 후 stale, 예외는 미저장, slots 제약, 동시 첫 접근 중복 계산
B) property: 매번 계산, stale 없음
C) setter 무효화: 의존 속성 setter에서 캐시를 지움
D) 잠금 디스크립터: double-checked locking으로 동시 첫 접근에서 계산 1회
"""

import functools
import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class CachedPropertyResult:
    """설계 비교 결과를 담는다."""
    value: Any
    compute_count: int
    cached: bool
    strategy: str
    exception_type: Optional[str] = None


class StrategyACachedProperty:
    """A) functools.cached_property를 그대로 쓰는 설계다.
    
    캐시 적중하지만 원본 변경 후 stale이고, 예외는 캐시에 저장되지 않으며,
    __dict__ 없는 __slots__에서 TypeError가 나고, 동시 첫 접근 시 중복 계산된다.
    """
    def __init__(self, n: int) -> None:
        self.n = n
        self._compute_count = 0
    
    @functools.cached_property
    def doubled(self) -> int:
        """n의 2배를 계산하고 캐시한다."""
        self._compute_count += 1
        return self.n * 2
    
    def get_compute_count(self) -> int:
        """계산 횟수를 반환한다."""
        return self._compute_count
    
    def has_cached_value(self) -> bool:
        """캐시에 값이 저장되어 있는지 확인한다."""
        return "doubled" in self.__dict__


class StrategyAWithSlots:
    """A의 __slots__ 버전이다. __dict__가 없어 cached_property가 TypeError를 낸다."""
    __slots__ = ("n", "_compute_count")
    
    def __init__(self, n: int) -> None:
        self.n = n
        self._compute_count = 0
    
    @functools.cached_property
    def doubled(self) -> int:
        self._compute_count += 1
        return self.n * 2
    
    def get_compute_count(self) -> int:
        return self._compute_count


class StrategyAWithSlotsAndDict:
    """A의 __slots__ + __dict__ 버전이다. __dict__가 있어 캐시 가능하다."""
    __slots__ = ("n", "_compute_count", "__dict__")
    
    def __init__(self, n: int) -> None:
        self.n = n
        self._compute_count = 0
    
    @functools.cached_property
    def doubled(self) -> int:
        self._compute_count += 1
        return self.n * 2
    
    def get_compute_count(self) -> int:
        return self._compute_count
    
    def has_cached_value(self) -> bool:
        return "doubled" in self.__dict__


class StrategyAWithException:
    """A의 예외 버전이다. 계산 함수가 예외를 내면 캐시에 저장되지 않는다."""
    def __init__(self, should_fail: bool) -> None:
        self.should_fail = should_fail
        self._compute_count = 0
    
    @functools.cached_property
    def result(self) -> int:
        self._compute_count += 1
        if self.should_fail:
            raise RuntimeError("compute failed")
        return 42
    
    def get_compute_count(self) -> int:
        return self._compute_count
    
    def has_cached_value(self) -> bool:
        return "result" in self.__dict__


class StrategyAWithBarrier:
    """A의 동시 첫 접근 버전이다. Barrier로 두 스레드가 계산에 동시 진입하게 한다."""
    def __init__(self, n: int, barrier: threading.Barrier) -> None:
        self.n = n
        self.barrier = barrier
        self._compute_count = 0
        self._lock = threading.Lock()
    
    @functools.cached_property
    def doubled(self) -> int:
        self.barrier.wait()
        with self._lock:
            self._compute_count += 1
            count = self._compute_count
        return self.n * 2 + count
    
    def get_compute_count(self) -> int:
        with self._lock:
            return self._compute_count


class StrategyBProperty:
    """B) property로 매번 계산하는 설계다. 캐시 없음, stale 없음."""
    def __init__(self, n: int) -> None:
        self.n = n
        self._compute_count = 0
    
    @property
    def doubled(self) -> int:
        """n의 2배를 계산한다(매번)."""
        self._compute_count += 1
        return self.n * 2
    
    def get_compute_count(self) -> int:
        return self._compute_count
    
    def has_cached_value(self) -> bool:
        """property는 캐시하지 않으므로 항상 False다."""
        return False


class StrategyCSetterInvalidation:
    """C) setter에서 캐시를 지우는 설계다. setter를 거치면 다음 접근이 새 값을 계산한다."""
    def __init__(self, n: int) -> None:
        self._n = n
        self._compute_count = 0
    
    @property
    def n(self) -> int:
        return self._n
    
    @n.setter
    def n(self, value: int) -> None:
        """n을 바꾸면 doubled 캐시를 지운다."""
        self._n = value
        self.__dict__.pop("doubled", None)
    
    @functools.cached_property
    def doubled(self) -> int:
        """n의 2배를 계산하고 캐시한다."""
        self._compute_count += 1
        return self._n * 2
    
    def get_compute_count(self) -> int:
        return self._compute_count
    
    def has_cached_value(self) -> bool:
        return "doubled" in self.__dict__


class LockingCachedDescriptor:
    """D) 잠금 + double-checked locking 디스크립터다.
    
    캐시 미스일 때 lock 안에서 다시 확인하고 한 번만 계산한다.
    잠금이 클래스에 하나이므로 서로 다른 인스턴스의 첫 계산도 직렬화된다.
    """
    def __init__(self, func: Callable[[Any], Any]) -> None:
        self.func = func
        self.attr_name = f"_cached_{func.__name__}"
        self.lock = threading.Lock()
        self.sentinel = object()
    
    def __get__(self, obj: Any, objtype: Optional[type] = None) -> Any:
        if obj is None:
            return self
        cached = getattr(obj, self.attr_name, self.sentinel)
        if cached is not self.sentinel:
            return cached
        with self.lock:
            cached = getattr(obj, self.attr_name, self.sentinel)
            if cached is not self.sentinel:
                return cached
            result = self.func(obj)
            setattr(obj, self.attr_name, result)
            return result


class StrategyDLockingDescriptor:
    """D) 잠금 디스크립터를 쓰는 설계다. 동시 첫 접근에서 계산 1회."""
    def __init__(self, n: int) -> None:
        self.n = n
        self._compute_count = 0
        self._count_lock = threading.Lock()
    
    @LockingCachedDescriptor
    def doubled(self) -> int:
        """n의 2배를 계산한다."""
        with self._count_lock:
            self._compute_count += 1
        return self.n * 2
    
    def get_compute_count(self) -> int:
        with self._count_lock:
            return self._compute_count
    
    def has_cached_value(self) -> bool:
        return hasattr(self, "_cached_doubled")


class StrategyDWithBarrier:
    """D의 동시 첫 접근 버전이다. Barrier로 두 스레드가 계산에 동시 진입하려 하지만 계산은 1회다."""
    def __init__(self, n: int, barrier: threading.Barrier) -> None:
        self.n = n
        self.barrier = barrier
        self._compute_count = 0
        self._count_lock = threading.Lock()
        self._cached_doubled_sentinel = object()
        self._cached_doubled = self._cached_doubled_sentinel
        self._doubled_lock = threading.Lock()
    
    @property
    def doubled(self) -> int:
        """double-checked locking으로 동시 첫 접근 시 계산 1회를 보장한다."""
        self.barrier.wait()
        if self._cached_doubled is not self._cached_doubled_sentinel:
            return self._cached_doubled
        with self._doubled_lock:
            if self._cached_doubled is not self._cached_doubled_sentinel:
                return self._cached_doubled
            with self._count_lock:
                self._compute_count += 1
            result = self.n * 2
            self._cached_doubled = result
            return result
    
    def get_compute_count(self) -> int:
        with self._count_lock:
            return self._compute_count
    
    def has_cached_value(self) -> bool:
        return self._cached_doubled is not self._cached_doubled_sentinel


def run_cache_hit_scenario(strategy: str) -> CachedPropertyResult:
    """캐시 적중 시나리오: 두 번째 접근에서 재계산하지 않는다."""
    if strategy == "A":
        obj = StrategyACachedProperty(5)
        first = obj.doubled
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    elif strategy == "B":
        obj = StrategyBProperty(5)
        first = obj.doubled
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    elif strategy == "C":
        obj = StrategyCSetterInvalidation(5)
        first = obj.doubled
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    elif strategy == "D":
        obj = StrategyDLockingDescriptor(5)
        first = obj.doubled
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    else:
        raise ValueError(f"Unknown strategy: {strategy}")


def run_stale_after_change_scenario(strategy: str) -> CachedPropertyResult:
    """원본 변경 후 stale 시나리오: 원본을 바꾼 뒤 캐시된 값이 오래된 값인지 확인한다."""
    if strategy == "A":
        obj = StrategyACachedProperty(2)
        first = obj.doubled
        obj.n = 5
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    elif strategy == "B":
        obj = StrategyBProperty(2)
        first = obj.doubled
        obj.n = 5
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    elif strategy == "C":
        obj = StrategyCSetterInvalidation(2)
        first = obj.doubled
        obj.n = 5
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    elif strategy == "D":
        obj = StrategyDLockingDescriptor(2)
        first = obj.doubled
        obj.n = 5
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    else:
        raise ValueError(f"Unknown strategy: {strategy}")


def run_del_invalidation_scenario(strategy: str) -> CachedPropertyResult:
    """del 무효화 시나리오: del 후 재계산되는지 확인한다."""
    if strategy == "A":
        obj = StrategyACachedProperty(3)
        first = obj.doubled
        del obj.doubled
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    elif strategy == "C":
        obj = StrategyCSetterInvalidation(3)
        first = obj.doubled
        del obj.doubled
        second = obj.doubled
        return CachedPropertyResult(second, obj.get_compute_count(), obj.has_cached_value(), strategy)
    else:
        raise ValueError(f"Strategy {strategy} does not support del invalidation")


def run_exception_not_cached_scenario() -> CachedPropertyResult:
    """예외 미저장 시나리오: 계산 예외가 캐시에 저장되지 않는다."""
    obj = StrategyAWithException(True)
    try:
        _ = obj.result
    except RuntimeError:
        pass
    try:
        _ = obj.result
    except RuntimeError:
        pass
    return CachedPropertyResult(None, obj.get_compute_count(), obj.has_cached_value(), "A_exception", "RuntimeError")


def run_slots_scenario(with_dict: bool) -> CachedPropertyResult:
    """__slots__ 시나리오: __dict__ 없으면 TypeError, __dict__ 슬롯이 있으면 성공."""
    if with_dict:
        obj = StrategyAWithSlotsAndDict(7)
        result = obj.doubled
        return CachedPropertyResult(result, obj.get_compute_count(), obj.has_cached_value(), "A_slots_with_dict")
    else:
        obj = StrategyAWithSlots(7)
        exception_type = None
        try:
            _ = obj.doubled
        except TypeError as e:
            exception_type = "TypeError"
        return CachedPropertyResult(None, obj.get_compute_count(), False, "A_slots", exception_type)


def run_concurrent_first_access_scenario(strategy: str) -> CachedPropertyResult:
    """동시 첫 접근 시나리오: Barrier로 두 스레드가 계산에 동시 진입하게 한다."""
    barrier = threading.Barrier(2)
    if strategy == "A":
        obj = StrategyAWithBarrier(10, barrier)
    elif strategy == "D":
        obj = StrategyDWithBarrier(10, barrier)
    else:
        raise ValueError(f"Unknown strategy: {strategy}")
    
    results = []
    
    def accessor():
        results.append(obj.doubled)
    
    t1 = threading.Thread(target=accessor, daemon=True)
    t2 = threading.Thread(target=accessor, daemon=True)
    t1.start()
    t2.start()
    t1.join(timeout=1.0)
    t2.join(timeout=1.0)
    
    if strategy == "A":
        cached = "doubled" in obj.__dict__
    else:
        cached = obj.has_cached_value()
    
    return CachedPropertyResult(results, obj.get_compute_count(), cached, strategy)
