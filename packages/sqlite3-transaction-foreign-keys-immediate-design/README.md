# sqlite3 외래키·연결 수명·DEFERRED vs BEGIN IMMEDIATE 설계 비교

`sqlite3`로 계정·이체 원장을 만들 때 스키마에 `REFERENCES ... ON DELETE CASCADE`를 적어 두어도, 연결마다 `PRAGMA foreign_keys` 기본값이 `0`이면 고아 INSERT가 조용히 성공하고 CASCADE도 무시된다. `with sqlite3.connect(...) as conn:`는 트랜잭션을 커밋/롤백만 하고 연결을 닫지 않는다. 기본 `isolation_level=""`(DEFERRED)에서 두 스레드가 `BEGIN DEFERRED` → `SELECT` → `Barrier` → `UPDATE`로 잠금을 승격하면, `busy_timeout`이 5초여도 `OperationalError: database is locked`가 즉시 난다. 이 폴더는 Naive(기본 connect + with conn + DEFERRED), ForeignKeyClosing(`PRAGMA foreign_keys=ON` + `contextlib.closing`, 여전히 DEFERRED), StrictImmediate(`foreign_keys` + `busy_timeout` + WAL + `closing` + `isolation_level=None` + `BEGIN IMMEDIATE`) 3가지 설계를 같은 스키마로 비교한다.

## 실행 방법

이 폴더에서 실행한다. 외부 패키지는 쓰지 않는다.

**테스트 실행:**
```bash
python3 -m unittest discover -s tests -v
```

저장소 루트에서는 다음으로 동일하게 실행한다.

```bash
python3 -m unittest discover -s packages/sqlite3-transaction-foreign-keys-immediate-design/tests -v
```

CPython 3.12.3, SQLite 3.45.1에서 테스트 22개가 통과했다.

## 파일

- `src/__init__.py`: 패키지 마커
- `src/ledger_store.py`: 3가지 설계 클래스와 경합 헬퍼
  - `NaiveSqliteStore`: 기본 `connect` + `with conn` + DEFERRED, foreign_keys 미설정
  - `ForeignKeyClosingStore`: `PRAGMA foreign_keys=ON` + `contextlib.closing`, DEFERRED 유지
  - `StrictImmediateSqliteStore`: 입력 검증 + foreign_keys + busy_timeout + WAL + closing + `BEGIN IMMEDIATE`
  - `ContentionResult`: 동시 read-then-write 결과(errors, final_balance, elapsed_seconds, success_count, error_count)
- `tests/test_ledger_store.py`: 외래키 기본값/강제, 연결 수명, DEFERRED 즉시 잠금 실패, IMMEDIATE 직렬화, 롤백, 경계·`:memory:`·스레드 누수

## 스키마

```sql
CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    balance INTEGER NOT NULL
);
CREATE TABLE transfers (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    amount INTEGER NOT NULL
);
```

## 시나리오별 기대 결과

### 1. PRAGMA foreign_keys 기본값과 고아 행

| 설계 | `PRAGMA foreign_keys` | 없는 account_id로 INSERT | 부모 DELETE 후 자식 |
|---|---|---|---|
| Naive | 0 | 조용히 성공(고아 1행) | CASCADE 무시, 고아 유지 |
| ForeignKeyClosing | 1 | `IntegrityError: FOREIGN KEY constraint failed` | CASCADE로 0행 |
| StrictImmediate | 1 | 동일 `IntegrityError` | CASCADE로 0행 |

foreign_keys는 연결마다 적용된다. ForeignKeyClosing에서 프라그마를 켠 연결은 `1`이지만, 프라그마 없이 연 새 연결은 다시 `0`이다.

### 2. `with conn` vs `contextlib.closing`

```python
# Naive: with conn는 커밋만 하고 닫지 않는다
retained = store.open_with_conn_without_closing()
retained.execute("SELECT 1").fetchone()  # (1,) 성공

# ForeignKeyClosing / StrictImmediate: closing 후 사용 불가
retained = store.open_and_close_connection()
retained.execute("SELECT 1")  # ProgrammingError: Cannot operate on a closed database.
```

### 3. DEFERRED 동시 read-then-write (busy_timeout=5000)

두 스레드: `BEGIN DEFERRED` → `SELECT balance` → `threading.Barrier(2)` → `UPDATE ... SET balance = ?`.

| 설계 | error_count | 대표 오류 | elapsed (관측) |
|---|---|---|---|
| Naive | ≥1 | `OperationalError: database is locked` | ≈0.001s (< 2.0s) |
| ForeignKeyClosing | ≥1 | 동일 | ≈0.001s (< 2.0s) |

양쪽이 SHARED 잠금을 잡은 뒤 승격하려 하면 SQLite는 교착을 피하려고 `busy_timeout`을 기다리지 않고 즉시 `database is locked`를 돌려준다. 관측에서 성공 1 / 실패 1, 최종 잔액은 한 쪽 delta만 반영됐다(예: 1000+20=1020).

### 4. BEGIN IMMEDIATE 동시 쓰기

StrictImmediate는 Barrier 이후 `BEGIN IMMEDIATE` → SELECT → UPDATE → COMMIT이다. `busy_timeout=5000`에서 두 쓰기가 직렬화된다.

| 항목 | 관측 |
|---|---|
| errors | `[]` |
| success_count | 2 |
| final_balance | `1000 + 10 + 20 = 1030` |
| elapsed | ≈0.002s |

### 5. 중간 예외 롤백과 잠금 해제

StrictImmediate에서 이체 INSERT 후 `RuntimeError`를 던지면 트랜잭션이 롤백되어 transfers는 0행이다. 바로 이어서 INSERT가 성공하며(관측 ≈0.0006s), 쓰기 잠금이 풀린 상태다.

### 6. 입력 검증과 `:memory:`

- `busy_timeout_ms < 0` → `ValueError`
- 계정 이름이 빈 문자열/공백만 → `ValueError`
- 이체 금액 ≤ 0 → `ValueError`
- `:memory:`는 공유 캐시 URI + keeper 연결로 다중 연결에서도 스키마가 유지된다

## 관측 요약 (이 환경)

- Python 3.12.3 / SQLite 3.45.1
- `python3 -m unittest discover -s packages/sqlite3-transaction-foreign-keys-immediate-design/tests -v` → **Ran 22 tests ... OK**
- Naive/ForeignKeyClosing DEFERRED 경합: `OperationalError: database is locked`, elapsed < 2.0s (관측 ≈0.001s)
- StrictImmediate 경합: errors=0, final_balance=1030
- ForeignKeyClosing 고아 INSERT: `IntegrityError FOREIGN KEY constraint failed`
- closing 후 질의: `ProgrammingError: Cannot operate on a closed database.`
