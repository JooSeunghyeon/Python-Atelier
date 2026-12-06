# queue.Queue 종료 신호와 task_done 설계 비교

`queue.Queue`와 소비자 스레드 여러 개로 작업 큐를 만들 때 종료를 `None` 하나로 알리면 소비자 하나만 빠져나가고 나머지는 `get()`에서 영원히 멈춘다. 또 `get()` 뒤 예외로 `task_done()`을 빠뜨리면 생산자의 `q.join()`이 끝나지 않고, 반대로 sentinel까지 세지 않거나 두 번 부르면 `ValueError: task_done() called too many times`가 난다. Python 3.13부터는 `Queue.shutdown()`이 생겼지만 3.12에는 없다. 이 폴더는 단일 sentinel(실패 설계), 소비자별 sentinel, `Queue.shutdown()`(3.13+, 3.12는 B로 대체하는 버전 분기), `try/finally`로 task_done을 보장하는 설계를 비교하고, 테스트에서 절대 무한 대기하지 않는 패턴을 보인다.

## 실행 방법

이 폴더에서 실행한다. 외부 패키지는 쓰지 않는다.

**데모 실행:**
```bash
python3 src/queue_shutdown_probe.py
```

**테스트 실행:**
```bash
python3 -W error -m unittest discover -s tests -v
```

CPython 3.12.16, 3.13.5, 3.14.10에서 테스트 30개가 경고 없이 통과했다. 3.12에서는 `Queue.shutdown()` 전용 테스트 4개를 건너뛴다.

## 파일

- `src/work_queue_shutdown.py`: `run_single_sentinel(items, consumers, *, wait)`, `run_per_consumer_sentinel(items, consumers, *, wait)`, `run_with_shutdown(items, consumers, *, wait, immediate=False)` (3.12는 B로 대체하고 사용 전략을 결과에 표시), `run_with_finally_task_done(items, consumers, handler, *, wait)` (handler 예외를 (item, 예외 타입, 메시지)로 수집) 함수와 `QueueShutdownResult` 데이터 클래스. 네 함수 모두 `wait`초를 마감으로 삼아 `_join_within()`으로 `unfinished_tasks`가 0이 되기를 기다리고, 소비자도 같은 마감까지만 `join(timeout)`한 뒤, 남은 소비자를 sentinel이나 `shutdown(immediate=True)`로 깨워 정리한다.
- `src/queue_shutdown_probe.py`: 같은 시나리오(정상, 처리 중 예외 1건, 빈 작업, 소비자 1개)를 A~D에 모두 돌려 표로 출력하는 `compare_strategies()`와 데모
- `tests/test_queue_shutdown_sentinel.py`: 실패 고정(A에서 살아 남은 소비자, task_done 누락·초과), 정상(B·C·D에서 모든 소비자 종료, join 완료, unfinished_tasks 0, 처리 항목, 원본 불변), D에서 handler 예외 수집, 버전 분기(3.13+ shutdown 동작, 3.12 대체), 경계(빈 작업, 소비자 1개, consumers 0·wait 0 거절, None 포함 거절), 실행 함수가 wait 안에서 돌아오는지와 join 미완료 보고(`SystemExit`으로 소비자가 끝난 경우), 스레드 누수 확인

## 시나리오별 기대 결과

### 1. 단일 sentinel 실패 (A)

소비자 3개, 작업 6개, sentinel 1개:

| 항목 | 결과 |
|---|---|
| 처리 항목 | 6개 모두 |
| 살아 있는 소비자 | 2개 (N-1개가 get에서 멈춤) |
| join 완료 | O |
| unfinished_tasks | 0 |

단일 sentinel은 첫 소비자만 `None`을 받아 종료하고, 나머지 소비자는 `get()`에서 영원히 멈춘다. 소비자 1개일 때는 정상 동작한다.

### 2. 소비자별 sentinel 정상 (B)

소비자 3개, 작업 6개, sentinel 3개:

| 항목 | 결과 |
|---|---|
| 처리 항목 | 6개 모두 |
| 살아 있는 소비자 | 0개 |
| join 완료 | O |
| unfinished_tasks | 0 |

소비자 수만큼 `None`을 넣으면 각 소비자가 `None`을 받아 종료한다. sentinel도 `task_done()`을 호출해야 `unfinished_tasks`가 0이 되고 `join()`이 완료된다.

### 3. Queue.shutdown() (C)

Python 3.13+ (3.12는 B로 대체):

| 항목 | 3.13+ | 3.12 |
|---|---|---|
| 처리 항목 | 모두 | 모두 |
| 살아 있는 소비자 | 0개 | 0개 |
| join 완료 | O | O |
| unfinished_tasks | 0 | 0 |
| 사용 전략 | shutdown | per_consumer_sentinel_as_fallback |

**3.13+ shutdown 동작:**

- `shutdown(immediate=False)`: 남은 항목은 `get()` 가능, 이후 `get()`은 `queue.ShutDown` 예외, `put()`도 `queue.ShutDown` 예외
- `shutdown(immediate=True)`: 남은 항목을 버림, `unfinished_tasks`가 즉시 0, `join()` 즉시 반환, `get()`과 `put()` 모두 `queue.ShutDown` 예외
- 블록된 `get()`도 `shutdown()`으로 `queue.ShutDown`을 받아 깨어남

**3.12 대체:**

- `hasattr(queue.Queue, "shutdown")`이 `False`이므로 `run_per_consumer_sentinel()`로 대체
- 결과의 `strategy`가 `"per_consumer_sentinel_as_fallback"`으로 표시됨

### 4. try/finally task_done 보장 (D)

소비자 3개, 작업 6개 중 1개 실패:

| 항목 | 결과 |
|---|---|
| 처리 항목 | 5개 (실패 1개 제외) |
| 실패 항목 | [(3, "ValueError", "fail")] |
| 살아 있는 소비자 | 0개 |
| join 완료 | O |
| unfinished_tasks | 0 |

`try/finally`로 항목마다 `task_done()`을 보장하면 handler가 예외를 던져도 `join()`이 완료되고, 실패 항목을 잃지 않는다.

```python
def consumer():
    while True:
        item = q.get()
        if item is None:
            q.task_done()
            break
        try:
            handler(item)
            processed.append(item)
        except Exception as e:
            failed.append((item, type(e).__name__, str(e)))
        finally:
            q.task_done()
```

### 5. task_done 누락과 초과

**누락:**

```python
q.put(1)
q.get()
# task_done 호출 안 함
q.join()  # 0.3초 안에 끝나지 않음, unfinished_tasks == 1
```

**초과:**

```python
q = queue.Queue()
q.task_done()  # ValueError: task_done() called too many times

q.put(1)
q.get()
q.task_done()
q.task_done()  # ValueError: task_done() called too many times
```

### 6. 버전별 차이

| 항목 | Python 3.12 | Python 3.13+ |
|---|---|---|
| `hasattr(queue.Queue(), "shutdown")` | False | True |
| `hasattr(queue, "ShutDown")` | False | True |
| `run_with_shutdown()` 전략 | per_consumer_sentinel_as_fallback | shutdown |

## 실패와 경계

### 조용한 실패

1. **단일 sentinel:** 소비자 N-1개가 `get()`에서 영원히 멈춘다. 프로그램이 종료되지 않는다.
2. **task_done 누락:** `join()`이 끝나지 않는다. `unfinished_tasks`가 0이 아니다.
3. **sentinel을 task_done 없이:** `join()`이 끝나지 않는다.

### 방어

1. **소비자별 sentinel (B):** 소비자 수만큼 `None`을 넣고, sentinel도 `task_done()`을 호출한다.
2. **Queue.shutdown() (C):** Python 3.13+에서 `shutdown()`을 쓰면 블록된 `get()`도 깨어난다. 3.12는 B로 대체한다.
3. **try/finally task_done (D):** 항목마다 `task_done()`을 보장하고, 예외를 수집한다.
4. **입력 검증:** `consumers < 1`, `wait <= 0`, `items에 None 포함`을 `ValueError`로 거절한다.
5. **무한 대기 방지:** `q.join()`에는 timeout이 없어서 task_done이 하나라도 빠지면 호출한 쪽이 영원히 멈춘다. 이 폴더의 함수는 `q.join()` 대신 Queue가 join에 쓰는 조건 변수 `all_tasks_done`을 마감 시각까지만 기다리는 `_join_within()`을 쓰고, 마감이 지나면 `join_completed=False`로 보고한다. 테스트의 스레드는 모두 `daemon=True`이고 `join(timeout=...)`, `Event.wait(timeout)`으로만 기다린다. "멈춤"은 timeout 뒤 `is_alive()` 또는 미완료로 단언한다.

### 경계 조건

- **빈 작업:** 모든 전략에서 소비자가 sentinel만 받아 종료한다.
- **소비자 1개:** 단일 sentinel도 정상 동작한다.
- **소비자 수 > 작업 수:** 작업을 모두 처리한 뒤 sentinel을 받아 종료한다.
- **consumers 0, wait 0:** `ValueError`로 거절한다.
- **items에 None:** `ValueError`로 거절한다 (sentinel과 같은 값이므로).

### 한계

1. **timeout 기반 "멈춤" 판정:** 느린 CI에서 거짓 통과 또는 거짓 실패 가능성이 있다. 테스트는 0.2~0.5초 정도의 짧은 timeout을 쓴다.
2. **immediate=True의 항목 유실:** `shutdown(immediate=True)`는 남은 항목을 버린다. 처리 중인 항목만 완료되고 나머지는 유실된다.
3. **정리 단계:** 측정 뒤 남은 소비자는 sentinel이나 `shutdown(immediate=True)`로 깨워 0.5초까지 기다린다. 처리 함수 안에서 멈춘 소비자는 깨울 수 없으므로 daemon 스레드로 남는다.
4. **`all_tasks_done` 사용:** `_join_within()`은 문서에 별도로 설명되지 않은 `Queue.all_tasks_done` 조건 변수를 쓴다. CPython 3.12.16, 3.13.5, 3.14.10에서 동작을 확인했다.

## 정리

1. **단일 sentinel은 소비자 N-1개를 멈춘다.** 소비자 3개에 `None` 1개를 넣으면 첫 소비자만 종료하고 나머지 2개는 `get()`에서 영원히 멈춘다. 프로그램이 종료되지 않는다.
2. **소비자별 sentinel은 모든 소비자를 종료시킨다.** 소비자 수만큼 `None`을 넣고, sentinel도 `task_done()`을 호출해야 `join()`이 완료된다.
3. **Queue.shutdown()은 Python 3.13+에서만 쓸 수 있다.** `shutdown()`은 블록된 `get()`을 `queue.ShutDown` 예외로 깨우고, `put()`도 거절한다. `immediate=True`는 남은 항목을 버린다. 3.12에서는 B로 대체하는 버전 분기를 만들어야 한다.
4. **try/finally로 task_done을 보장하면 한 항목 실패가 join을 막지 않는다.** handler가 예외를 던져도 `task_done()`이 호출되어 `join()`이 완료되고, 실패 항목을 (item, 예외 타입, 메시지) 형식으로 수집한다.
5. **task_done 누락은 join을 막는다.** `get()` 뒤 `task_done()`을 호출하지 않으면 `join()`이 끝나지 않고, `unfinished_tasks`가 0이 아니다.
6. **task_done 초과는 ValueError를 낸다.** 빈 큐에 `task_done()`을 호출하거나 같은 항목에 두 번 호출하면 `ValueError: task_done() called too many times`가 난다.
7. **어떤 경우에도 wait 근처에서 돌아온다.** `q.join()` 대신 마감 있는 `_join_within()`을 써서, task_done이 빠져도 함수는 `join_completed=False`로 돌아온다. 테스트의 스레드는 모두 `daemon=True`, `join(timeout=...)`, `Event.wait(timeout)`으로만 기다린다.
8. **입력을 검증한다.** `consumers < 1`, `wait <= 0`, `items에 None 포함`을 `ValueError`로 거절한다.
9. **원본 items를 변경하지 않는다.** 처리 항목은 정렬해서 결과에 담고, 원본 목록은 그대로 둔다.
10. **버전별 동작을 테스트로 고정한다.** 3.13+ `shutdown()` 동작(get/put ShutDown, immediate=True 항목 버림, 블록된 get 깨어남)과 3.12 대체 전략을 테스트한다.
