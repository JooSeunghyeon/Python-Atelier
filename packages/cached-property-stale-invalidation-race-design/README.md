# functools.cached_property 캐시 무효화와 동시 접근 설계 비교

`functools.cached_property`는 계산 결과를 인스턴스 `__dict__`에 저장해 두 번째 접근부터 다시 계산하지 않는다. 그런데 원본 속성이 바뀌어도 캐시를 지우지 않아 오래된 값을 돌려준다. 계산 함수가 예외를 내면 결과를 저장하지 않아 다음 접근이 다시 계산한다. `__slots__`만 선언하고 `__dict__`가 없으면 `TypeError: No '__dict__' attribute ...`가 난다. 첫 접근이 두 스레드에서 겹치면 계산이 두 번 실행될 수 있다. 이 폴더는 4가지 설계(cached_property 그대로, property로 매번 계산, setter 무효화, 잠금 디스크립터)를 비교하고, 각 설계의 조용한 실패와 한계를 테스트로 고정한다.

## 실행 방법

이 폴더에서 실행한다. 외부 패키지는 쓰지 않는다.

**데모 실행:**
```bash
python3 src/cached_property_probe.py
```

**테스트 실행:**
```bash
python3 -W error -m unittest discover -s tests -v
```

CPython 3.12.16, 3.13.5, 3.14.10에서 테스트 29개가 경고 없이 통과했다. 동시 첫 접근 A 테스트는 Python 3.12 이상을 전제로 한다. 3.11 이하의 `cached_property`는 문서화되지 않은 내부 잠금으로 첫 계산을 직렬화했고, 3.12에서 이 잠금이 제거됐다. 그래서 3.11 이하에서는 이 테스트를 건너뛴다.

## 파일

- `src/cached_property_designs.py`: 4가지 설계 클래스와 시나리오 실행 함수
  - A: `StrategyACachedProperty` (cached_property 그대로), `StrategyAWithSlots`, `StrategyAWithSlotsAndDict`, `StrategyAWithException`, `StrategyAWithBarrier`
  - B: `StrategyBProperty` (property로 매번 계산)
  - C: `StrategyCSetterInvalidation` (setter에서 캐시 삭제)
  - D: `StrategyDLockingDescriptor` (잠금 디스크립터), `LockingCachedDescriptor`, `StrategyDWithBarrier`
  - 시나리오 함수: `run_cache_hit_scenario`, `run_stale_after_change_scenario`, `run_del_invalidation_scenario`, `run_exception_not_cached_scenario`, `run_slots_scenario`, `run_concurrent_first_access_scenario`
- `src/cached_property_probe.py`: 같은 시나리오를 A~D에 적용해 표로 출력하는 `compare_strategies()`와 데모
- `tests/test_cached_property_invalidation.py`: 캐시 적중, stale, del 무효화, 예외 미저장, slots, 동시 첫 접근(D가 `LockingCachedDescriptor`를 쓰는지 포함), 경계, 시나리오 함수 실행, 스레드 누수 확인

## 시나리오별 기대 결과

### 1. 캐시 적중

n=5, 두 번째 접근:

| 전략 | 값 | 계산 횟수 | 캐시됨 |
|---|---|---|---|
| A | 10 | 1 | O |
| B | 10 | 2 | X |
| C | 10 | 1 | O |
| D | 10 | 1 | O |

A, C, D는 첫 접근에서 계산하고 캐시한 뒤 두 번째 접근에서 재계산하지 않는다. B는 property이므로 매번 계산한다.

### 2. 원본 변경 후 stale

n=2에서 doubled=4를 캐시한 뒤, n=5로 바꾸고 다시 접근:

| 전략 | 값 | 계산 횟수 | 캐시됨 |
|---|---|---|---|
| A | 4 | 1 | O |
| B | 10 | 2 | X |
| C | 10 | 2 | O |
| D | 4 | 1 | O |

**A와 D:** 원본을 바꿔도 캐시된 옛 값 4를 돌려준다. 계산 횟수는 1회 그대로다.

**B:** 매번 계산하므로 새 값 10을 돌려준다. 계산 횟수는 2회다.

**C:** setter를 거치면 `__dict__.pop("doubled", None)`으로 캐시를 지워 다음 접근이 새 값 10을 계산한다. 계산 횟수는 2회다. 하지만 setter를 우회하고 내부 필드 `_n`을 직접 바꾸면 여전히 stale이다(테스트로 확인).

```python
# C의 setter 무효화
obj = StrategyCSetterInvalidation(2)
obj.doubled  # 4, 계산 1회
obj.n = 5    # setter에서 __dict__.pop("doubled", None)
obj.doubled  # 10, 계산 2회

# setter 우회 시 stale
obj._n = 7   # setter를 거치지 않음
obj.doubled  # 10 (stale), 계산 2회
```

### 3. del 무효화

A와 C는 `del obj.doubled` 후 재계산한다.

| 전략 | n=3, 첫 접근 | del 후 | 계산 횟수 |
|---|---|---|---|
| A | 6 | 6 | 2 |
| C | 6 | 6 | 2 |

B와 D는 del을 지원하지 않는다(B는 캐시 없음, D는 디스크립터 캐시).

### 4. 예외 미저장

계산 함수가 `RuntimeError`를 던지면 cached_property는 결과를 캐시에 저장하지 않는다. 두 번째 접근이 다시 계산하고 다시 예외를 낸다.

```python
obj = StrategyAWithException(True)
obj.result  # RuntimeError, 계산 1회, 캐시 X
obj.result  # RuntimeError, 계산 2회, 캐시 X
```

예외 후 조건을 바꾸면 성공 결과를 캐시한다.

```python
obj.should_fail = False
obj.result  # 42, 계산 2회, 캐시 O
obj.result  # 42, 계산 2회 그대로
```

### 5. __slots__

`__slots__`만 선언하고 `__dict__`가 없으면 `TypeError: No '__dict__' attribute on 'StrategyAWithSlots' instance to cache 'doubled' property.`가 난다.

```python
class StrategyAWithSlots:
    __slots__ = ("n", "_compute_count")
    
    @functools.cached_property
    def doubled(self) -> int:
        return self.n * 2

obj = StrategyAWithSlots(7)
obj.doubled  # TypeError
```

`__slots__`에 `__dict__`를 넣으면 캐시 가능하다.

```python
class StrategyAWithSlotsAndDict:
    __slots__ = ("n", "_compute_count", "__dict__")
    
    @functools.cached_property
    def doubled(self) -> int:
        return self.n * 2

obj = StrategyAWithSlotsAndDict(7)
obj.doubled  # 14, 캐시 O
```

### 6. 동시 첫 접근

A는 계산 함수 안에서 `threading.Barrier(2)`를 기다려 두 스레드가 함께 계산에 들어간 것을 고정한다. D는 두 스레드가 `access_after_barrier()`에서 Barrier를 함께 통과한 직후 같은 `LockingCachedDescriptor`에 접근한다. 계산은 `compute_delay`(기본 0.05초)만큼 머물러 두 번째 스레드가 잠금 앞에 도착할 시간을 준다.

| 전략 | 계산 횟수 | 두 반환값 동일 |
|---|---|---|
| A | 2 | X |
| D | 1 | O |

**A:** Barrier 뒤 각 스레드가 계산을 실행해 계산 횟수는 2회고, 반환값은 `n * 2 + 계산_순서`이므로 서로 다르다.

**D:** double-checked locking으로 첫 스레드만 계산하고, 두 번째 스레드는 lock 안에서 캐시를 확인해 첫 스레드의 결과를 가져온다. 계산 횟수는 1회, 반환값은 동일하다. `StrategyDWithBarrier.doubled`는 `StrategyDLockingDescriptor`와 같은 `LockingCachedDescriptor`이므로 이 테스트가 실제 디스크립터의 잠금을 검증한다. 잠금을 지운 변형과 잠금 안의 재확인을 지운 변형은 각각 계산 2회로 테스트가 실패했다(각 15회 반복). Barrier는 접근 직전에만 쓰므로 캐시된 뒤 단독 접근은 기다리지 않고 20을 돌려준다.

```python
# A의 동시 첫 접근
barrier = threading.Barrier(2)
obj = StrategyAWithBarrier(10, barrier)
t1.start()  # 계산 안에서 barrier.wait() → 계산 → n * 2 + 순서
t2.start()  # 계산 안에서 barrier.wait() → 계산 → n * 2 + 순서
# 계산 횟수: 2, 반환값: 21과 22 (도착 순서에 따라 리스트 순서가 바뀔 수 있다)

# D의 동시 첫 접근
barrier = threading.Barrier(2)
obj = StrategyDWithBarrier(10, barrier)
# 두 스레드 모두 obj.access_after_barrier()를 호출한다.
t1.start()  # barrier.wait() → lock 획득 → 계산 1회 → 20
t2.start()  # barrier.wait() → lock 대기 → 재확인한 캐시 → 20
# 계산 횟수: 1, 반환값: [20, 20]
```

**한계:** Barrier 기반 동시성 재현은 스케줄에 의존하지 않게 Barrier로 고정했지만, 실제 프로덕션에서는 Barrier를 쓰지 않고도 동시 접근이 발생할 수 있다. 디스크립터 잠금이 클래스에 하나이므로 서로 다른 인스턴스의 첫 계산도 직렬화된다. 인스턴스별 잠금을 넣으면 이 문제를 피할 수 있지만, 이 폴더는 단순 설계 비교를 보이는 것이 목적이므로 클래스 잠금만 보인다.

## 실패와 경계

### 조용한 실패

1. **A와 D의 stale:** 원본을 바꿔도 캐시된 옛 값을 돌려준다. 프로그램이 오류를 내지 않고 조용히 옛 값으로 계속 실행된다.
2. **C의 setter 우회:** setter를 거치지 않고 내부 필드 `_n`을 직접 바꾸면 여전히 stale이다.
3. **A의 동시 첫 접근 중복 계산:** 두 스레드가 동시에 계산을 실행해 계산 함수가 비싼 연산이면 비용이 2배가 된다. 반환값도 서로 다를 수 있다.

### 방어

1. **B (property):** 캐시하지 않으므로 stale 없음. 매번 계산하므로 비용이 높다.
2. **C (setter 무효화):** setter를 거치면 캐시를 지워 다음 접근이 새 값을 계산한다. setter를 우회하면 여전히 stale이므로, 내부 필드를 외부에서 직접 바꾸지 않도록 주의한다.
3. **D (잠금 디스크립터):** double-checked locking으로 동시 첫 접근에서 계산 1회를 보장한다. 하지만 원본 변경 후 stale은 여전하다.
4. **del 무효화:** A와 C는 `del obj.doubled`로 캐시를 지워 다음 접근이 재계산한다.
5. **예외 미저장:** cached_property는 계산 예외를 캐시에 저장하지 않아 다음 접근이 다시 시도한다. 조건이 바뀌지 않으면 계속 예외를 낸다.
6. **__slots__ + __dict__:** `__slots__`에 `__dict__`를 넣으면 cached_property를 쓸 수 있다.

### 경계 조건

- **캐시 삭제 대상이 없을 때:** `__dict__.pop(key, None)`은 키가 없어도 조용히 `None`을 돌려준다. 에러가 나지 않는다.
- **여러 번 del:** A에서 캐시를 `del`한 뒤 다시 `del`하면 `AttributeError`가 난다. 첫 `del`은 성공, 두 번째는 실패.
- **빈 값(0, None):** cached_property는 `None`을 포함한 모든 값을 캐시한다. D의 LockingCachedDescriptor는 sentinel을 써서 `None`도 캐시 가능하다.

### 한계

1. **Barrier 기반 동시성 재현:** 스케줄에 의존하지 않게 Barrier로 고정했지만, 실제로는 Barrier 없이도 동시 접근이 발생할 수 있다. 테스트는 timeout으로 무한 대기를 막는다.
2. **디스크립터 클래스 잠금:** LockingCachedDescriptor의 잠금이 클래스에 하나이므로 서로 다른 인스턴스의 첫 계산도 직렬화된다. 인스턴스별 잠금을 넣으면 이 문제를 피할 수 있다.
3. **setter를 우회한 내부 필드 변경:** C도 setter를 거치지 않고 `_n`을 직접 바꾸면 stale이다. Python은 진짜 private이 없어 `_n`에 접근할 수 있다.
4. **D의 stale:** D도 원본 변경 후 stale이다. 잠금은 동시 첫 접근 문제만 해결하고, stale은 해결하지 못한다.

## 정리

1. **cached_property는 캐시 적중하지만 원본 변경 후 stale이다.** 원본을 바꿔도 캐시를 지우지 않아 옛 값을 돌려준다.
2. **property는 매번 계산해 stale 없지만 비용이 높다.** 캐시하지 않으므로 비싼 연산에는 적합하지 않다.
3. **setter 무효화는 setter를 거칠 때만 캐시를 지운다.** setter를 우회하면 여전히 stale이다.
4. **잠금 디스크립터는 동시 첫 접근에서 계산 1회를 보장한다.** double-checked locking으로 첫 스레드만 계산하고, 나머지는 캐시를 가져온다. 하지만 원본 변경 후 stale은 여전하다.
5. **계산 예외는 캐시에 저장되지 않는다.** 다음 접근이 다시 계산하고 다시 예외를 낼 수 있다.
6. **__slots__만 선언하면 TypeError가 난다.** `__dict__`를 `__slots__`에 넣으면 cached_property를 쓸 수 있다.
7. **del로 캐시를 지울 수 있다.** A와 C는 `del obj.doubled` 후 재계산한다.
8. **동시 첫 접근은 계산을 중복 실행할 수 있다.** A는 Barrier로 두 스레드가 동시 진입하면 계산이 2회 실행된다. D는 1회만 실행된다.
9. **디스크립터 클래스 잠금은 인스턴스 간 직렬화를 유발한다.** 인스턴스별 잠금을 넣으면 이 문제를 피할 수 있다.
10. **setter를 우회한 내부 필드 변경은 C도 stale이다.** Python은 진짜 private이 없어 내부 필드에 접근할 수 있으므로, 규약으로 막아야 한다.
