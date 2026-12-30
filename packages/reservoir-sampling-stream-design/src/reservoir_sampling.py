"""한 패스 스트림에서 k개 대표 표본을 고르는 설계를 비교한다.

5가지 설계:
1) PrefixSampler: itertools.islice로 앞 k개만 취한다.
   - 뒤쪽 항목은 절대 표본에 들어가지 않는다.
2) FixedProbabilitySampler: 앞 k개를 채운 뒤, 이후 항목을 고정 확률로 받아
   임의 슬롯을 교체한다.
   - 수용 확률이 스트림 길이에 따라 줄어들지 않아 뒤쪽 항목이 과대 표집된다.
3) MaterializedSampler: list(source) 후 random.Random.sample.
   - 제너레이터에 random.sample을 직접 호출하면 TypeError가 난다.
   - 전체 스트림을 메모리에 올린다.
4) ReservoirSampler (권장): Algorithm R.
   - 앞 k개를 채운 뒤, 0-based 인덱스 i >= k에서 j = rng.randrange(i + 1)를
     뽑아 j < k이면 reservoir[j]를 교체한다.
   - 위치 기준으로 균등하며 O(k) 메모리다.
5) RandomPrioritySampler: 항목마다 독립 난수 키를 주고 상위 k개를 heapq로 유지한다.
   - Algorithm R과 포함 빈도가 통계적으로 맞는다.
"""

from __future__ import annotations

import heapq
import itertools
import random
from collections.abc import Iterable, Iterator
from typing import Generic, Optional, TypeVar

T = TypeVar("T")


def _validate_k(k: object) -> int:
    """표본 크기 k를 검증한다. bool·비정수 TypeError, 음수 ValueError."""
    if isinstance(k, bool) or not isinstance(k, int):
        raise TypeError(f"k must be a non-bool int, got {type(k).__name__}")
    if k < 0:
        raise ValueError(f"k must be >= 0, got {k}")
    return k


def _reject_str_bytes(source: object) -> None:
    """str/bytes를 문자 단위로 표본화하지 않도록 거절한다."""
    if isinstance(source, (str, bytes, bytearray)):
        raise TypeError(
            "str/bytes/bytearray sources are rejected; pass an iterable of records"
        )


def _require_rng(rng: object) -> random.Random:
    """주입된 random.Random만 허용한다."""
    if not isinstance(rng, random.Random):
        raise TypeError(
            f"rng must be random.Random, got {type(rng).__name__}"
        )
    return rng


class PrefixSampler:
    """앞 k개만 취하는 단순 접두 표본기."""

    def sample(self, source: Iterable[T], k: int) -> list[T]:
        validated_k = _validate_k(k)
        _reject_str_bytes(source)
        if validated_k == 0:
            return []
        return list(itertools.islice(source, validated_k))


class FixedProbabilitySampler:
    """고정 확률로 후속 항목을 받아 임의 슬롯을 교체하는 편향 설계."""

    def __init__(self, accept_probability: float = 0.5) -> None:
        if not isinstance(accept_probability, (int, float)) or isinstance(
            accept_probability, bool
        ):
            raise TypeError("accept_probability must be a number")
        if not 0.0 < float(accept_probability) <= 1.0:
            raise ValueError("accept_probability must be in (0, 1]")
        self._accept_probability = float(accept_probability)

    @property
    def accept_probability(self) -> float:
        return self._accept_probability

    def sample(
        self,
        source: Iterable[T],
        k: int,
        *,
        rng: random.Random,
    ) -> list[T]:
        validated_k = _validate_k(k)
        _reject_str_bytes(source)
        injected = _require_rng(rng)
        if validated_k == 0:
            return []
        iterator = iter(source)
        reservoir: list[T] = list(itertools.islice(iterator, validated_k))
        if len(reservoir) < validated_k:
            return list(reservoir)
        for item in iterator:
            if injected.random() < self._accept_probability:
                slot = injected.randrange(validated_k)
                reservoir[slot] = item
        return list(reservoir)


class MaterializedSampler:
    """전체를 list로 올린 뒤 random.sample을 호출하는 설계."""

    def sample(
        self,
        source: Iterable[T],
        k: int,
        *,
        rng: random.Random,
    ) -> list[T]:
        validated_k = _validate_k(k)
        _reject_str_bytes(source)
        injected = _require_rng(rng)
        if validated_k == 0:
            return []
        population = list(source)
        if validated_k > len(population):
            return list(population)
        return injected.sample(population, validated_k)

    @staticmethod
    def sample_generator_directly(
        source: Iterator[T],
        k: int,
        *,
        rng: random.Random,
    ) -> list[T]:
        """제너레이터에 random.sample을 직접 호출한다(대개 TypeError)."""
        validated_k = _validate_k(k)
        injected = _require_rng(rng)
        return injected.sample(source, validated_k)  # type: ignore[arg-type]


class ReservoirSampler(Generic[T]):
    """Algorithm R 저수지 표본기. 증분 add()와 일회 sample()을 제공한다."""

    def __init__(self, k: int, *, rng: random.Random) -> None:
        self._k = _validate_k(k)
        self._rng = _require_rng(rng)
        self._reservoir: list[T] = []
        self._seen = 0

    @property
    def k(self) -> int:
        return self._k

    @property
    def seen(self) -> int:
        return self._seen

    def add(self, item: T) -> None:
        """한 항목을 증분 반영한다. k == 0이면 무시한다."""
        if self._k == 0:
            return
        if self._seen < self._k:
            self._reservoir.append(item)
            self._seen += 1
            return
        j = self._rng.randrange(self._seen + 1)
        if j < self._k:
            self._reservoir[j] = item
        self._seen += 1

    def current(self) -> list[T]:
        """내부 상태를 보호하기 위해 복사본을 반환한다."""
        return list(self._reservoir)

    def sample(self, source: Iterable[T], k: Optional[int] = None) -> list[T]:
        """소스를 한 패스로 소비해 Algorithm R 표본을 만든다.

        k를 생략하면 생성자 k를 쓴다. 호출마다 새 상태를 쓰므로
        기존 증분 상태는 건드리지 않는다.
        """
        sample_k = self._k if k is None else _validate_k(k)
        _reject_str_bytes(source)
        if sample_k == 0:
            return []
        sampler = ReservoirSampler[T](sample_k, rng=self._rng)
        for item in source:
            sampler.add(item)
        return sampler.current()


class RandomPrioritySampler:
    """독립 난수 키가 가장 큰 k개 항목을 heapq로 유지하는 설계."""

    def sample(
        self,
        source: Iterable[T],
        k: int,
        *,
        rng: random.Random,
    ) -> list[T]:
        validated_k = _validate_k(k)
        _reject_str_bytes(source)
        injected = _require_rng(rng)
        if validated_k == 0:
            return []
        heap: list[tuple[float, int, T]] = []
        tie_breaker = 0
        for item in source:
            key = injected.random()
            if len(heap) < validated_k:
                heapq.heappush(heap, (key, tie_breaker, item))
            elif key > heap[0][0]:
                heapq.heapreplace(heap, (key, tie_breaker, item))
            tie_breaker += 1
        return [entry[2] for entry in heap]


def sample_stream(
    source: Iterable[T],
    k: int,
    *,
    rng: random.Random,
) -> list[T]:
    """권장 진입점: Algorithm R ReservoirSampler."""
    return ReservoirSampler[T](k, rng=rng).sample(source)
