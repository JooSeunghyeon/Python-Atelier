# statistics.quantiles 백분위 방식 설계 비교

`statistics.quantiles(data, n=100)`은 기본값 `method='exclusive'`에서 표본이 작을 때 관측된 최댓값보다 큰 값으로 외삽한다. 표본 10개에서 최댓값 300ms인데 p95가 417.0ms로 나온다. 같은 이유로 p1은 최솟값보다 작아질 수 있다. 대시보드 경보나 SLO 판정에 이 값을 그대로 쓰면 실제로 일어나지 않은 지연 시간으로 경보가 울린다. 또 Python 3.12에서는 데이터 1개에 `StatisticsError`가 나지만 3.13부터는 같은 값을 반복한 목록을 돌려주는 버전 차이가 있다. 이 폴더는 exclusive(기본값, 작은 표본에서 범위 밖 외삽), inclusive(항상 [최솟값, 최댓값] 안, 보간값), nearest-rank(정렬 후 `ceil(p/100*n)`번째 원소, 항상 실제 관측값), 표본 크기 하한을 두는 검증 래퍼 설계를 비교하고, 백분위마다 `quantiles()`를 다시 부르기 vs 한 번 호출 재사용 vs 한 번 정렬 후 nearest-rank 여러 개의 성능 방향을 확인한다.

## 실행 방법

이 폴더에서 실행한다. 외부 패키지는 쓰지 않는다.

**데모 실행:**
```bash
python3 src/percentile_probe.py
```

**테스트 실행:**
```bash
python3 -W error -m unittest discover -s tests -v
```

CPython 3.12.3에서 테스트 60개가 모두 통과했다.

## 파일

- `src/latency_percentiles.py`: `percentile_exclusive(data, p)`, `percentile_inclusive(data, p)`, `percentile_nearest_rank(data, p)`, `checked_percentile(data, p, *, min_samples=20, method="nearest-rank")`, `percentiles_once(data, ps, method="nearest-rank")` 함수와 `InsufficientSamples` 예외. p 타입 검증(exclusive/inclusive는 bool 아닌 int, nearest-rank는 bool 아닌 int/float), 데이터 규칙(음수 허용, bool은 int로 취급, None/문자열 거절).
- `src/percentile_probe.py`: `compare_methods()`, `measure_recompute_cost(repeat=...)`, `demo_checked_percentile()` 함수와 데모
- `tests/test_statistics_quantiles_percentile.py`: 정상(범위 안, 실제 원소, 큰 표본 수렴, 순서 무관, 뮤테이션 없음), 실패(exclusive가 범위 밖, median이 데이터에 없음), 방어(표본 부족, p 타입 검증, p 범위 밖, 빈 입력, None/문자열 거절), 경계(원소 1개, 모든 값 동일, p=100, bool 데이터 int 취급, 음수 허용, n=1 결과 빈 리스트, int 입력 float 결과), 성능 방향 테스트 (60개)

## 시나리오별 기대 결과

### 1. exclusive가 범위를 벗어나는 조용한 실패

표본 10개 `lat = [12, 15, 11, 40, 13, 14, 12, 16, 300, 13]` (정렬: `[11, 12, 12, 13, 13, 14, 15, 16, 40, 300]`, 최솟값 11, 최댓값 300):

| 백분위 | exclusive | inclusive | nearest-rank | 설명 |
|---|---|---|---|---|
| p50 | 13.5 | 13.5 | 13 | exclusive와 inclusive는 보간값(13.5), nearest-rank는 실제 원소(13) |
| p90 | 274.0 | 66.0 | 40 | exclusive는 외삽(최댓값보다 작지만 과대 추정) |
| p95 | 417.0 | 183.0 | 300 | **exclusive는 417.0으로 최댓값 300을 초과** (조용한 실패) |
| p99 | 531.4 | 276.6 | 300 | **exclusive는 531.4로 최댓값 300을 초과** (조용한 실패) |

- **exclusive(기본값)는 p95와 p99가 실제 최댓값 300ms를 넘어 417.0ms, 531.4ms를 돌려준다.** 이 값으로 SLO를 판정하면 실제로 일어나지 않은 지연 시간으로 경보가 울린다.
- inclusive는 항상 [11, 300] 범위 안이지만 보간값이라 실제 관측값이 아닐 수 있다.
- nearest-rank는 항상 실제 관측값(300)을 돌려준다.

표본 3개 `[10, 20, 30]`:

| 백분위 | exclusive | inclusive | nearest-rank |
|---|---|---|---|
| p1 | 0.4 | 10.2 | 10 |
| p99 | 39.6 | 29.8 | 30 |

- exclusive는 p1이 0.4(최솟값 10 미만), p99가 39.6(최댓값 30 초과)이다.
- inclusive는 항상 [10, 30] 범위 안이다.
- nearest-rank는 항상 실제 원소(10, 30)를 돌려준다.

### 2. 큰 표본에서 수렴

`random.Random(20261202)`로 만든 5~500 정수 20000개의 앞 n개:

| n | exclusive p95 | inclusive p95 | 최댓값 | exclusive 범위 밖? |
|---|---|---|---|---|
| 10 | 473.3 | 460.7 | 467 | **예** (최댓값 초과) |
| 100 | 452.75 | 448.25 | 490 | 아니오 |
| 1000 | 469.9 | 468.1 | 500 | 아니오 |
| 20000 | 476.0 | 476.0 | 500 | 아니오 (수렴) |

- n=10에서는 exclusive가 최댓값을 넘는다.
- n=100 이상에서는 exclusive가 최댓값을 넘지 않는다.
- n=20000에서는 exclusive와 inclusive가 모두 476.0으로 수렴한다.

### 3. 성능 비교

데이터 20000개, 백분위 [50, 90, 95, 99] 4개, 20회 반복:

- 백분위마다 `quantiles()` 호출이 한 번 호출 재사용보다 느리다.
- 한 번 정렬 후 nearest-rank 여러 개는 한 번 `quantiles()` 호출과 비슷하다.
- 데모(`python3 src/percentile_probe.py`)가 실행마다 실제 시간을 출력한다.

### 4. 표본 하한 검증 설계

`checked_percentile(data, p, *, min_samples=20, method="nearest-rank")`:

- 표본이 `min_samples`보다 작으면 `InsufficientSamples` 예외를 낸다.
- 충분한 표본이 있을 때만 백분위를 돌려준다.
- 대시보드에서 표본이 부족할 때 판정을 보류할 수 있다.

```python
rng = random.Random(20261202)
large = [rng.randint(5, 500) for _ in range(100)]
small = [rng.randint(5, 500) for _ in range(10)]

checked_percentile(large, 95, min_samples=20)  # 448 (정상)
checked_percentile(small, 95, min_samples=20)  # InsufficientSamples: 표본 부족: 최소 20개 필요, 실제 10개
```

### 5. median과 quantiles의 차이

`statistics.median([1, 2])`는 1.5(float)를 돌려준다. 데이터에 없는 값이다.

```python
statistics.median([1, 2])  # 1.5
statistics.median_low([1, 2])  # 1
statistics.median_high([1, 2])  # 2
```

- `median`은 중간값을 계산하고, 짝수 개일 때는 보간값(평균)을 돌려준다.
- `median_low`와 `median_high`는 항상 실제 원소를 돌려준다.

### 6. 버전별 차이

빈 리스트:

- Python 3.12: `StatisticsError: must have at least two data points`
- Python 3.13+: `StatisticsError: must have at least one data point`

원소 1개 `[5]`:

- Python 3.12: `statistics.quantiles([5], n=4)` → `StatisticsError`
- Python 3.13+: `statistics.quantiles([5], n=4)` → `[5, 5, 5]`

## 실패와 경계

### 조용한 실패

1. **exclusive가 범위를 벗어남:** 표본 10개에서 p95가 최댓값 300을 넘어 417.0으로 나온다. 이 값으로 SLO를 판정하면 실제로 일어나지 않은 지연 시간으로 경보가 울린다.
2. **median이 데이터에 없음:** `statistics.median([1, 2])`는 1.5를 돌려준다. 실제 관측값이 아니다.

### 방어

1. **inclusive 방식:** 항상 [최솟값, 최댓값] 범위 안이다. 보간값이라 실제 관측값이 아닐 수 있다.
2. **nearest-rank 방식:** 항상 실제 관측값을 돌려준다. `ceil(p/100 * n)`번째 원소다.
3. **checked_percentile:** 표본이 `min_samples`보다 작으면 `InsufficientSamples` 예외를 낸다. 판정을 보류한다.
4. **p 범위 검사:** exclusive와 inclusive는 p가 1~99 범위여야 한다. p=0이나 p=100은 `ValueError`를 낸다. nearest-rank는 p가 0 초과 100 이하여야 한다.

### 경계 조건

- **빈 리스트:** Python 3.12는 `StatisticsError: must have at least two data points`, 3.13+는 `must have at least one data point`. 버전 분기 테스트로 고정했다.
- **원소 1개:** Python 3.12는 `StatisticsError`, 3.13+는 같은 값을 반복한 목록(`[5, 5, 5]`). 버전 분기 테스트로 고정했다.
- **모든 값 동일:** `[10] * 100`의 p50은 모두 10.0 또는 10.
- **p 타입 검증:** exclusive/inclusive는 bool이 아닌 int만 허용(bool은 `TypeError`, float는 `TypeError`). nearest-rank는 bool이 아닌 int/float 허용(bool은 `TypeError`, 문자열은 `TypeError`).
- **p=100:** nearest-rank는 최댓값을 돌려준다. exclusive와 inclusive는 p=100을 거절한다.
- **int 입력, float 결과:** `quantiles([1, 2, 3, 4], n=4)`는 `[1.5, 2.5, 3.5]` (float).
- **데이터 None, 문자열:** `TypeError`를 낸다.
- **데이터 bool:** `True`는 1, `False`는 0으로 취급된다(int의 하위 클래스).
- **음수 지연 시간:** 거절하지 않는다. 음수도 그대로 계산된다.
- **n=1:** `quantiles([1, 2, 3], n=1)`은 빈 리스트 `[]`.

## 정리

1. **exclusive(기본값)는 작은 표본에서 범위를 벗어난다.** 표본 10개에서 p95가 최댓값 300을 넘어 417.0으로 나온다. 이 값으로 SLO를 판정하면 실제로 일어나지 않은 지연 시간으로 경보가 울린다. exclusive는 표본을 모집단 추정으로 보는 정의지만, 대시보드 경보에는 맞지 않는다.
2. **inclusive는 항상 [최솟값, 최댓값] 범위 안이다.** 보간값이라 실제 관측값이 아닐 수 있다. 큰 표본에서 exclusive와 수렴한다.
3. **nearest-rank는 항상 실제 관측값을 돌려준다.** `ceil(p/100 * n)`번째 원소다. 계단형이라 작은 변화에 둔감하지만, 실제로 일어난 값이므로 경보나 SLO 판정에 쓸 수 있다.
4. **checked_percentile은 표본 하한을 검사한다.** 표본이 부족하면 `InsufficientSamples` 예외를 내고 판정을 보류한다. 최소 표본 개수는 `min_samples` 인자로 설정한다.
5. **백분위마다 quantiles를 다시 부르면 느리다.** 한 번 호출 재사용이나 한 번 정렬 후 nearest-rank 여러 개가 빠르다.
6. **입력 순서와 무관하다.** 정렬, 역순, 섞임 모두 같은 결과를 돌려준다.
7. **원본 리스트를 변경하지 않는다.** 내부에서 정렬하더라도 복사본을 쓴다.
8. **p 타입을 검사한다.** exclusive/inclusive는 bool이 아닌 int만 허용(bool이나 float는 `TypeError`). nearest-rank는 bool이 아닌 int/float 허용(bool이나 문자열은 `TypeError`).
9. **p 범위를 검사한다.** exclusive와 inclusive는 1~99, nearest-rank는 0 초과 100 이하.
10. **데이터 규칙:** bool은 int로 취급(True=1, False=0), 음수 지연 시간도 거절하지 않는다, None이나 문자열은 `TypeError`를 낸다.
11. **버전별 차이가 있다.** Python 3.12는 원소 1개에 `StatisticsError`, 3.13+는 같은 값을 반복한 목록을 돌려준다. 버전 분기 테스트로 고정했으며 이 문서는 3.12.3에서 작성했다.
