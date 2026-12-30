# 한 패스 스트림 저수지 표본: 접두·고정확률·전체 적재·Algorithm R·우선순위 설계 비교

길이를 모르는 로그 스트림에서 수동 검토용으로 k개 대표 레코드를 고를 때, 앞 k개만 취하거나 고정 확률로 교체하면 뒤쪽 항목이 빠지거나 과대 표집된다. `random.sample`은 시퀀스가 필요해 제너레이터에 직접 호출하면 `TypeError`가 나고, `list(source)` 후 표본을 내면 스트림 길이만큼 메모리를 쓴다. 이 폴더는 PrefixSampler, FixedProbabilitySampler, MaterializedSampler, ReservoirSampler(Algorithm R, 권장), RandomPrioritySampler 5가지 설계를 같은 입력·시드로 비교한다.

## 실행 방법

이 폴더에서 실행한다. 외부 패키지는 쓰지 않는다.

**테스트 실행:**
```bash
python3 -m unittest discover -s tests -v
```

**데모/벤치마크:**
```bash
python3 benchmark.py
```

저장소 루트에서는 다음으로 동일하게 실행한다.

```bash
python3 -m unittest discover -s packages/reservoir-sampling-stream-design/tests -v
python3 packages/reservoir-sampling-stream-design/benchmark.py
```

CPython 3.12.3에서 테스트 31개가 통과했다.

## 파일

- `src/__init__.py`: 패키지 마커
- `src/reservoir_sampling.py`: 5가지 설계와 검증·권장 헬퍼
  - `PrefixSampler`: `itertools.islice`로 앞 k개
  - `FixedProbabilitySampler`: 앞 k개 유지 후 고정 확률 교체(편향)
  - `MaterializedSampler`: `list(source)` + `random.Random.sample` (`sample_generator_directly`로 TypeError 재현)
  - `ReservoirSampler`: Algorithm R, `add()` 증분, `current()`/`sample()`은 복사본 반환
  - `RandomPrioritySampler`: 독립 난수 키 + `heapq` 상위 k
  - `sample_stream(...)`: 권장 진입점(Algorithm R)
- `benchmark.py`: 결정적 비교·편향 빈도·시간/tracemalloc 피크
- `tests/test_reservoir_sampling.py`: 정상·실패·경계·편향·메모리·균등성

## 입력 검증

- `k < 0` → `ValueError`
- `bool` 및 비정수 `k` → `TypeError` (`True`/`False`는 `int` 서브타입이라 별도 거절)
- `str`/`bytes`/`bytearray` 소스 → `TypeError` (문자 단위 표본화 방지)
- 잘못된 `rng`( `random.Random` 아님) → `TypeError`
- 검증은 소스 소비 **전**에 수행한다
- `k == 0`: 빈 리스트를 반환하고 소스를 **소비하지 않는다**

## 시나리오별 기대 결과

### 1. PrefixSampler: 뒤쪽 항목 부재

`range(1000)`, k=10 → `[0, 1, ..., 9]`. 500·999는 표본에 없다.

### 2. FixedProbabilitySampler: 뒤쪽 과대 표집

앞 k개를 채운 뒤 이후 항목을 확률 1/2로 받아 임의 슬롯을 교체한다. 수용 확률이 `i`에 따라 줄어들지 않아 늦게 들어온 항목이 더 자주 남는다.

관측(n=40, k=5, trials=2000, seed=10000+):

| 항목 | 포함 횟수 |
|---|---|
| early `0` | **50** |
| late `39` | **1014** |

### 3. MaterializedSampler: TypeError와 메모리

- 제너레이터에 `random.sample` 직접 호출 → `TypeError`
- `list(source)` 후 `rng.sample`은 동작하지만 피크 메모리가 스트림 길이에 비례

### 4. ReservoirSampler (Algorithm R, 권장)

앞 k개를 채운 뒤, 0-based 인덱스 `i >= k`에서 `j = rng.randrange(i + 1)`를 뽑아 `j < k`이면 `reservoir[j]`를 교체한다. 위치 기준 균등, 메모리 O(k). `current()`/`sample()`은 내부 리스트 복사본을 반환한다.

`range(20)`, k=5, seed=1 → `[18, 9, 2, 16, 8]`

### 5. RandomPrioritySampler

항목마다 독립 난수 키를 주고 상위 k를 `heapq`로 유지한다. Algorithm R과 포함 빈도가 비슷한 규모로 맞는다.

관측(n=40, k=5, trials=2000):

| 설계 | early0 | late39 |
|---|---|---|
| Algorithm R | 252 | 261 |
| RandomPriority | 233 | 252 |

### 6. 결정적 비교표 (`range(20)`, k=5, seed=1)

| 설계 | 결과 |
|---|---|
| PrefixSampler | `[0, 1, 2, 3, 4]` |
| FixedProbabilitySampler | `[18, 15, 17, 14, 12]` |
| MaterializedSampler | `[4, 18, 2, 8, 3]` |
| ReservoirSampler (R) | `[18, 9, 2, 16, 8]` |
| RandomPrioritySampler | `[7, 10, 17, 1, 18]` |

## 한계

- 의사난수(`random.Random`)에 의존한다. 전역 `random` 상태는 바꾸지 않는다(주입 RNG만 사용).
- 표본 대상은 **값**이 아니라 **위치**다. 값이 같아도 서로 다른 위치로 취급한다.
- 가중 표본(weighted sampling)은 제공하지 않는다.
- `k > 0`이면 소스를 끝까지 소비한다. 소스에서 난 예외는 그대로 전파되며, 증분 `add()` 사용 시 예외 직전까지 반영된 저수지 상태는 남는다.
- 순수 파이썬 루프인 Algorithm R/우선순위는 작은 n에서 `list`+C 구현 `sample`보다 느릴 수 있다. 메모리 이득이 핵심이다.

## 벤치마크 관측 (이 환경, 머신 의존)

Python 3.12.3, payload 64 bytes, k=20:

| n | 설계 | time | peak_delta |
|---|---|---|---|
| 1_000 | materialized | 0.000352s | 15801 bytes |
| 1_000 | reservoir_R | 0.001845s | 3984 bytes |
| 1_000 | random_priority | 0.000964s | 5121 bytes |
| 50_000 | materialized | 0.015974s | **451481** bytes |
| 50_000 | reservoir_R | 0.118833s | **3984** bytes |
| 50_000 | random_priority | 0.051530s | **4329** bytes |

n=50_000에서 materialized 피크가 reservoir의 약 113배다. 시간은 materialized가 더 짧지만(시퀀스 구축·C `sample`), 스트림이 길수록 메모리 차이가 커진다.

## 관측 요약 (이 환경)

- Python 3.12.3
- `python3 -m unittest discover -s packages/reservoir-sampling-stream-design/tests -v` → **Ran 31 tests ... OK** (2회)
- FixedProbability bias: early 50 / late 1014 (trials=2000)
- Algorithm R early/late: 252/261, RandomPriority: 233/252
- n=50_000 peak_delta: materialized 451481, reservoir_R 3984, random_priority 4329
