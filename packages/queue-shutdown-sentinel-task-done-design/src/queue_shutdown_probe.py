"""큐 종료 전략을 비교하고 표로 출력한다."""

import platform
import sys
from typing import Any, Callable, Dict, List

from work_queue_shutdown import (
    QueueShutdownResult,
    run_per_consumer_sentinel,
    run_single_sentinel,
    run_with_finally_task_done,
    run_with_shutdown,
)


def _fail_on_three(item: Any) -> Any:
    """항목 3에서만 ValueError("fail")을 던지는 처리 함수."""
    if item == 3:
        raise ValueError("fail")
    return item


def compare_strategies() -> List[Dict[str, Any]]:
    """
    같은 시나리오를 4가지 전략(A~D)에 모두 적용하고 결과를 표로 정리한다.
    
    시나리오:
    - 정상: 작업 6개, 소비자 3개
    - 처리 중 예외 1건: 작업 6개 중 1개 실패, 소비자 3개
    - 빈 작업: 작업 0개, 소비자 3개
    - 소비자 1개: 작업 6개, 소비자 1개
    
    전략:
    - A: single_sentinel (실패 설계)
    - B: per_consumer_sentinel
    - C: shutdown (3.12는 B로 대체)
    - D: finally_task_done
    
    Returns:
        결과 목록 (각 항목: scenario, consumers, items, strategy, result)
    """
    scenarios = [
        ("정상", 3, [1, 2, 3, 4, 5, 6], lambda x: x),
        ("예외 1건", 3, [1, 2, 3, 4, 5, 6], _fail_on_three),
        ("빈 작업", 3, [], lambda x: x),
        ("소비자 1개", 1, [1, 2, 3, 4, 5, 6], lambda x: x),
    ]
    
    wait_time = 0.3
    results = []
    
    for scenario_name, consumers, items, handler in scenarios:
        for strategy_name in ["A_single_sentinel", "B_per_consumer_sentinel", "C_shutdown", "D_finally_task_done"]:
            if strategy_name == "A_single_sentinel":
                result = run_single_sentinel(items, consumers, wait=wait_time)
            elif strategy_name == "B_per_consumer_sentinel":
                result = run_per_consumer_sentinel(items, consumers, wait=wait_time)
            elif strategy_name == "C_shutdown":
                result = run_with_shutdown(items, consumers, wait=wait_time, immediate=False)
            elif strategy_name == "D_finally_task_done":
                result = run_with_finally_task_done(items, consumers, handler, wait=wait_time)
            
            results.append({
                "scenario": scenario_name,
                "consumers": consumers,
                "total_items": len(items),
                "strategy": strategy_name,
                "processed_count": len(result.processed_items),
                "failed_count": len(result.failed_items),
                "alive_consumers": result.alive_consumers,
                "join_completed": result.join_completed,
                "unfinished_tasks": result.unfinished_tasks,
                "actual_strategy": result.strategy,
            })
    
    return results


def print_comparison_table(results: List[Dict[str, Any]]) -> None:
    """비교 결과를 표로 출력한다."""
    print("=" * 120)
    print(f"{'시나리오':<12} {'전략':<24} {'소비자':<8} {'작업':<6} {'처리':<6} {'실패':<6} {'살아있음':<10} {'join':<8} {'미완료':<8} {'실제 전략':<30}")
    print("=" * 120)
    
    for r in results:
        print(
            f"{r['scenario']:<12} "
            f"{r['strategy']:<24} "
            f"{r['consumers']:<8} "
            f"{r['total_items']:<6} "
            f"{r['processed_count']:<6} "
            f"{r['failed_count']:<6} "
            f"{r['alive_consumers']:<10} "
            f"{'O' if r['join_completed'] else 'X':<8} "
            f"{r['unfinished_tasks']:<8} "
            f"{r['actual_strategy']:<30}"
        )
    
    print("=" * 120)


if __name__ == "__main__":
    print(f"Python {platform.python_version()}")
    print()
    
    results = compare_strategies()
    print_comparison_table(results)
    
    sys.exit(0)
