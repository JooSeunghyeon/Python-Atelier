"""queue.Queue 종료 신호 설계 비교와 task_done 보장 패턴을 제공한다."""

import queue
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple


@dataclass(frozen=True)
class QueueShutdownResult:
    """큐 종료 결과를 담는다."""
    processed_items: List[Any]
    failed_items: List[Tuple[Any, str, str]]
    alive_consumers: int
    join_completed: bool
    unfinished_tasks: int
    strategy: str


def run_single_sentinel(items: List[Any], consumers: int, *, wait: float) -> QueueShutdownResult:
    """
    sentinel 하나(None)로 종료를 알리는 실패 설계다.
    
    첫 소비자만 None을 받아 종료하고, 나머지 소비자는 get()에서 영원히 멈춘다.
    
    Args:
        items: 처리할 항목 목록 (None 포함 금지)
        consumers: 소비자 스레드 개수 (1 이상)
        wait: join 대기 시간 (0 초과)
    
    Returns:
        QueueShutdownResult (strategy="single_sentinel")
    
    Raises:
        ValueError: consumers < 1, wait <= 0, items에 None 포함
    """
    if consumers < 1:
        raise ValueError(f"consumers는 1 이상이어야 한다: {consumers}")
    if wait <= 0:
        raise ValueError(f"wait는 0 초과여야 한다: {wait}")
    if None in items:
        raise ValueError("items에 sentinel(None)과 같은 값이 포함되면 안 된다")
    
    q: queue.Queue = queue.Queue()
    processed: List[Any] = []
    lock = threading.Lock()
    
    def consumer() -> None:
        while True:
            item = q.get()
            if item is None:
                q.task_done()
                break
            with lock:
                processed.append(item)
            q.task_done()
    
    threads = [threading.Thread(target=consumer, daemon=True) for _ in range(consumers)]
    for t in threads:
        t.start()
    
    for item in items:
        q.put(item)
    q.put(None)
    
    q.join()
    
    import time
    time.sleep(wait)
    
    alive = sum(1 for t in threads if t.is_alive())
    return QueueShutdownResult(
        processed_items=sorted(processed) if processed else [],
        failed_items=[],
        alive_consumers=alive,
        join_completed=True,
        unfinished_tasks=q.unfinished_tasks,
        strategy="single_sentinel"
    )


def run_per_consumer_sentinel(items: List[Any], consumers: int, *, wait: float) -> QueueShutdownResult:
    """
    소비자 수만큼 sentinel(None)을 넣는 정상 설계다.
    
    각 소비자가 None을 받아 종료하고, sentinel도 task_done()을 호출한다.
    
    Args:
        items: 처리할 항목 목록 (None 포함 금지)
        consumers: 소비자 스레드 개수 (1 이상)
        wait: join 대기 시간 (0 초과)
    
    Returns:
        QueueShutdownResult (strategy="per_consumer_sentinel")
    
    Raises:
        ValueError: consumers < 1, wait <= 0, items에 None 포함
    """
    if consumers < 1:
        raise ValueError(f"consumers는 1 이상이어야 한다: {consumers}")
    if wait <= 0:
        raise ValueError(f"wait는 0 초과여야 한다: {wait}")
    if None in items:
        raise ValueError("items에 sentinel(None)과 같은 값이 포함되면 안 된다")
    
    q: queue.Queue = queue.Queue()
    processed: List[Any] = []
    lock = threading.Lock()
    
    def consumer() -> None:
        while True:
            item = q.get()
            if item is None:
                q.task_done()
                break
            with lock:
                processed.append(item)
            q.task_done()
    
    threads = [threading.Thread(target=consumer, daemon=True) for _ in range(consumers)]
    for t in threads:
        t.start()
    
    for item in items:
        q.put(item)
    for _ in range(consumers):
        q.put(None)
    
    q.join()
    
    import time
    time.sleep(wait)
    
    alive = sum(1 for t in threads if t.is_alive())
    return QueueShutdownResult(
        processed_items=sorted(processed) if processed else [],
        failed_items=[],
        alive_consumers=alive,
        join_completed=True,
        unfinished_tasks=q.unfinished_tasks,
        strategy="per_consumer_sentinel"
    )


def run_with_shutdown(items: List[Any], consumers: int, *, wait: float, immediate: bool = False) -> QueueShutdownResult:
    """
    Queue.shutdown() (Python 3.13+)을 쓰는 설계다.
    
    Python 3.12에서는 소비자별 sentinel 방식으로 대체하고, 사용 전략을 결과에 표시한다.
    
    Args:
        items: 처리할 항목 목록 (None 포함 금지)
        consumers: 소비자 스레드 개수 (1 이상)
        wait: join 대기 시간 (0 초과)
        immediate: True면 남은 항목을 버림 (3.13+ only)
    
    Returns:
        QueueShutdownResult (strategy="shutdown" 또는 "per_consumer_sentinel_as_fallback")
    
    Raises:
        ValueError: consumers < 1, wait <= 0, items에 None 포함
    """
    if consumers < 1:
        raise ValueError(f"consumers는 1 이상이어야 한다: {consumers}")
    if wait <= 0:
        raise ValueError(f"wait는 0 초과여야 한다: {wait}")
    if None in items:
        raise ValueError("items에 sentinel(None)과 같은 값이 포함되면 안 된다")
    
    has_shutdown = hasattr(queue.Queue, "shutdown")
    
    if not has_shutdown:
        result = run_per_consumer_sentinel(items, consumers, wait=wait)
        return QueueShutdownResult(
            processed_items=result.processed_items,
            failed_items=result.failed_items,
            alive_consumers=result.alive_consumers,
            join_completed=result.join_completed,
            unfinished_tasks=result.unfinished_tasks,
            strategy="per_consumer_sentinel_as_fallback"
        )
    
    q: queue.Queue = queue.Queue()
    processed: List[Any] = []
    lock = threading.Lock()
    ShutDown = getattr(queue, "ShutDown")
    
    def consumer() -> None:
        while True:
            try:
                item = q.get()
            except ShutDown:
                break
            with lock:
                processed.append(item)
            q.task_done()
    
    threads = [threading.Thread(target=consumer, daemon=True) for _ in range(consumers)]
    for t in threads:
        t.start()
    
    for item in items:
        q.put(item)
    
    q.shutdown(immediate=immediate)
    
    q.join()
    
    import time
    time.sleep(wait)
    
    alive = sum(1 for t in threads if t.is_alive())
    return QueueShutdownResult(
        processed_items=sorted(processed) if processed else [],
        failed_items=[],
        alive_consumers=alive,
        join_completed=True,
        unfinished_tasks=q.unfinished_tasks,
        strategy="shutdown"
    )


def run_with_finally_task_done(
    items: List[Any],
    consumers: int,
    handler: Callable[[Any], Any],
    *,
    wait: float
) -> QueueShutdownResult:
    """
    try/finally로 항목마다 task_done을 보장하는 설계다.
    
    handler가 예외를 던져도 task_done()이 호출되어 join()이 완료되고,
    실패 항목을 (item, 예외 타입, 메시지) 형식으로 수집한다.
    
    Args:
        items: 처리할 항목 목록 (None 포함 금지)
        consumers: 소비자 스레드 개수 (1 이상)
        handler: 항목을 처리하는 함수 (예외 가능)
        wait: join 대기 시간 (0 초과)
    
    Returns:
        QueueShutdownResult (strategy="finally_task_done")
    
    Raises:
        ValueError: consumers < 1, wait <= 0, items에 None 포함
    """
    if consumers < 1:
        raise ValueError(f"consumers는 1 이상이어야 한다: {consumers}")
    if wait <= 0:
        raise ValueError(f"wait는 0 초과여야 한다: {wait}")
    if None in items:
        raise ValueError("items에 sentinel(None)과 같은 값이 포함되면 안 된다")
    
    q: queue.Queue = queue.Queue()
    processed: List[Any] = []
    failed: List[Tuple[Any, str, str]] = []
    lock = threading.Lock()
    
    def consumer() -> None:
        while True:
            item = q.get()
            if item is None:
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
    
    threads = [threading.Thread(target=consumer, daemon=True) for _ in range(consumers)]
    for t in threads:
        t.start()
    
    for item in items:
        q.put(item)
    for _ in range(consumers):
        q.put(None)
    
    q.join()
    
    import time
    time.sleep(wait)
    
    alive = sum(1 for t in threads if t.is_alive())
    return QueueShutdownResult(
        processed_items=sorted(processed) if processed else [],
        failed_items=sorted(failed, key=lambda x: x[0]) if failed else [],
        alive_consumers=alive,
        join_completed=True,
        unfinished_tasks=q.unfinished_tasks,
        strategy="finally_task_done"
    )
