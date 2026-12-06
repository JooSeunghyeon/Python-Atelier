"""queue.Queue 종료 신호 설계 비교와 task_done 보장 패턴을 제공한다.

모든 실행 함수는 wait초 안에서만 기다린다. join은 unfinished_tasks가 0이 될 때까지
wait초까지만 기다리고(_join_within), 소비자 스레드도 같은 마감 시각까지만 join(timeout)한다.
측정이 끝나면 남은 소비자를 sentinel 또는 shutdown(immediate=True)으로 깨워 정리한다.
"""

import queue
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, List, Tuple

SENTINEL = None


@dataclass(frozen=True)
class QueueShutdownResult:
    """큐 종료 결과를 담는다."""
    processed_items: List[Any]
    failed_items: List[Tuple[Any, str, str]]
    alive_consumers: int
    join_completed: bool
    unfinished_tasks: int
    strategy: str


def _validate(items: List[Any], consumers: int, wait: float) -> None:
    """공통 입력 검증. consumers < 1, wait <= 0, items에 None 포함을 거절한다."""
    if consumers < 1:
        raise ValueError(f"consumers는 1 이상이어야 한다: {consumers}")
    if wait <= 0:
        raise ValueError(f"wait는 0 초과여야 한다: {wait}")
    if any(item is SENTINEL for item in items):
        raise ValueError("items에 sentinel(None)과 같은 값이 포함되면 안 된다")


def _join_within(q: queue.Queue, deadline: float) -> bool:
    """q.join()과 같은 조건(unfinished_tasks == 0)을 마감 시각까지만 기다린다.

    q.join()은 timeout 인자가 없어 task_done이 빠지면 영원히 멈춘다. Queue가 join에 쓰는
    조건 변수 all_tasks_done을 직접 기다려 마감이 지나면 False를 돌려준다.
    """
    with q.all_tasks_done:
        while q.unfinished_tasks:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            q.all_tasks_done.wait(remaining)
    return True


def _count_alive(threads: List[threading.Thread], deadline: float) -> int:
    """마감 시각까지 각 스레드를 join(timeout)한 뒤 살아 있는 개수를 센다."""
    for t in threads:
        t.join(timeout=max(0.0, deadline - time.monotonic()))
    return sum(1 for t in threads if t.is_alive())


def _wake_with_sentinels(q: queue.Queue, threads: List[threading.Thread]) -> None:
    """측정 뒤 남은 소비자를 sentinel로 깨운다(결과에는 영향을 주지 않는 정리 단계)."""
    for _ in range(sum(1 for t in threads if t.is_alive())):
        q.put(SENTINEL)
    for t in threads:
        t.join(timeout=0.5)


def _sentinel_consumer(q: queue.Queue, processed: List[Any], lock: threading.Lock) -> None:
    while True:
        item = q.get()
        if item is SENTINEL:
            q.task_done()
            break
        with lock:
            processed.append(item)
        q.task_done()


def _start(target: Callable[[], None], consumers: int) -> List[threading.Thread]:
    threads = [threading.Thread(target=target, daemon=True) for _ in range(consumers)]
    for t in threads:
        t.start()
    return threads


def run_single_sentinel(items: List[Any], consumers: int, *, wait: float) -> QueueShutdownResult:
    """sentinel 하나(None)로 종료를 알리는 실패 설계다.

    첫 소비자만 None을 받아 종료하고, 나머지 소비자는 get()에서 멈춘다.
    작업과 sentinel은 모두 task_done되므로 join은 끝나지만 소비자 consumers-1개가 남는다.

    Raises:
        ValueError: consumers < 1, wait <= 0, items에 None 포함
    """
    _validate(items, consumers, wait)
    deadline = time.monotonic() + wait
    q: queue.Queue = queue.Queue()
    processed: List[Any] = []
    lock = threading.Lock()
    threads = _start(lambda: _sentinel_consumer(q, processed, lock), consumers)
    for item in items:
        q.put(item)
    q.put(SENTINEL)
    joined = _join_within(q, deadline)
    alive = _count_alive(threads, deadline)
    result = QueueShutdownResult(sorted(processed), [], alive, joined, q.unfinished_tasks, "single_sentinel")
    _wake_with_sentinels(q, threads)
    return result


def run_per_consumer_sentinel(items: List[Any], consumers: int, *, wait: float) -> QueueShutdownResult:
    """소비자 수만큼 sentinel(None)을 넣는 정상 설계다. sentinel도 task_done()한다.

    Raises:
        ValueError: consumers < 1, wait <= 0, items에 None 포함
    """
    _validate(items, consumers, wait)
    deadline = time.monotonic() + wait
    q: queue.Queue = queue.Queue()
    processed: List[Any] = []
    lock = threading.Lock()
    threads = _start(lambda: _sentinel_consumer(q, processed, lock), consumers)
    for item in items:
        q.put(item)
    for _ in range(consumers):
        q.put(SENTINEL)
    joined = _join_within(q, deadline)
    alive = _count_alive(threads, deadline)
    result = QueueShutdownResult(sorted(processed), [], alive, joined, q.unfinished_tasks, "per_consumer_sentinel")
    _wake_with_sentinels(q, threads)
    return result


def run_with_shutdown(items: List[Any], consumers: int, *, wait: float, immediate: bool = False) -> QueueShutdownResult:
    """Queue.shutdown()(Python 3.13+)으로 종료를 알리는 설계다.

    Queue에 shutdown이 없으면(3.12) run_per_consumer_sentinel로 대체하고
    strategy를 "per_consumer_sentinel_as_fallback"으로 표시한다. 이때 immediate는 무시된다.
    immediate=True면 아직 꺼내지 않은 항목을 버리므로 처리 항목 수가 실행마다 달라질 수 있다.

    Raises:
        ValueError: consumers < 1, wait <= 0, items에 None 포함
    """
    _validate(items, consumers, wait)
    if not hasattr(queue.Queue, "shutdown"):
        r = run_per_consumer_sentinel(items, consumers, wait=wait)
        return QueueShutdownResult(r.processed_items, r.failed_items, r.alive_consumers,
                                   r.join_completed, r.unfinished_tasks, "per_consumer_sentinel_as_fallback")
    shut_down = getattr(queue, "ShutDown")
    deadline = time.monotonic() + wait
    q: queue.Queue = queue.Queue()
    processed: List[Any] = []
    lock = threading.Lock()

    def consumer() -> None:
        while True:
            try:
                item = q.get()
            except shut_down:
                break
            with lock:
                processed.append(item)
            q.task_done()

    threads = _start(consumer, consumers)
    for item in items:
        q.put(item)
    q.shutdown(immediate=immediate)
    joined = _join_within(q, deadline)
    alive = _count_alive(threads, deadline)
    result = QueueShutdownResult(sorted(processed), [], alive, joined, q.unfinished_tasks, "shutdown")
    q.shutdown(immediate=True)
    for t in threads:
        t.join(timeout=0.5)
    return result


def run_with_finally_task_done(
    items: List[Any],
    consumers: int,
    handler: Callable[[Any], Any],
    *,
    wait: float,
) -> QueueShutdownResult:
    """try/finally로 항목마다 task_done을 보장하는 설계다.

    handler가 Exception을 던져도 task_done()이 호출되어 join이 끝나고,
    실패 항목을 (item, 예외 타입 이름, 메시지)로 모은다. 종료는 소비자별 sentinel로 알린다.

    Raises:
        ValueError: consumers < 1, wait <= 0, items에 None 포함
    """
    _validate(items, consumers, wait)
    deadline = time.monotonic() + wait
    q: queue.Queue = queue.Queue()
    processed: List[Any] = []
    failed: List[Tuple[Any, str, str]] = []
    lock = threading.Lock()

    def consumer() -> None:
        while True:
            item = q.get()
            if item is SENTINEL:
                q.task_done()
                break
            try:
                handler(item)
                with lock:
                    processed.append(item)
            except Exception as e:
                with lock:
                    failed.append((item, type(e).__name__, str(e)))
            finally:
                q.task_done()

    threads = _start(consumer, consumers)
    for item in items:
        q.put(item)
    for _ in range(consumers):
        q.put(SENTINEL)
    joined = _join_within(q, deadline)
    alive = _count_alive(threads, deadline)
    result = QueueShutdownResult(sorted(processed), sorted(failed, key=lambda x: x[0]), alive, joined,
                                 q.unfinished_tasks, "finally_task_done")
    _wake_with_sentinels(q, threads)
    return result
