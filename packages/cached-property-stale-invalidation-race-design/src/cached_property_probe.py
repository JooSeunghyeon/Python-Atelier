"""cached_property 설계를 비교하고 표로 출력한다."""

import platform
import sys
from typing import Any, Dict, List

from cached_property_designs import (
    run_cache_hit_scenario,
    run_concurrent_first_access_scenario,
    run_del_invalidation_scenario,
    run_exception_not_cached_scenario,
    run_slots_scenario,
    run_stale_after_change_scenario,
)


def compare_strategies() -> List[Dict[str, Any]]:
    """
    같은 시나리오를 4가지 전략(A~D)에 적용하고 결과를 표로 정리한다.
    
    시나리오:
    - 캐시 적중: 두 번째 접근에서 재계산하지 않음
    - 원본 변경 후 stale: 원본을 바꾼 뒤 캐시된 값이 오래된 값인지
    - del 무효화: del 후 재계산
    - 예외 미저장: 계산 예외가 캐시에 저장되지 않음
    - __slots__: __dict__ 없으면 TypeError, __dict__ 슬롯이 있으면 성공
    - 동시 첫 접근: Barrier로 두 스레드가 계산에 동시 진입
    
    전략:
    - A: cached_property 그대로
    - B: property (매번 계산)
    - C: setter 무효화
    - D: 잠금 디스크립터
    
    Returns:
        결과 목록 (각 항목: scenario, strategy, result)
    """
    results = []
    
    for strategy in ["A", "B", "C", "D"]:
        result = run_cache_hit_scenario(strategy)
        results.append({
            "scenario": "캐시 적중",
            "strategy": strategy,
            "value": result.value,
            "compute_count": result.compute_count,
            "cached": result.cached,
            "exception_type": result.exception_type,
        })
    
    for strategy in ["A", "B", "C", "D"]:
        result = run_stale_after_change_scenario(strategy)
        results.append({
            "scenario": "원본 변경 후 stale",
            "strategy": strategy,
            "value": result.value,
            "compute_count": result.compute_count,
            "cached": result.cached,
            "exception_type": result.exception_type,
        })
    
    for strategy in ["A", "C"]:
        result = run_del_invalidation_scenario(strategy)
        results.append({
            "scenario": "del 무효화",
            "strategy": strategy,
            "value": result.value,
            "compute_count": result.compute_count,
            "cached": result.cached,
            "exception_type": result.exception_type,
        })
    
    result = run_exception_not_cached_scenario()
    results.append({
        "scenario": "예외 미저장",
        "strategy": "A",
        "value": result.value,
        "compute_count": result.compute_count,
        "cached": result.cached,
        "exception_type": result.exception_type,
    })
    
    result = run_slots_scenario(with_dict=False)
    results.append({
        "scenario": "__slots__ (no __dict__)",
        "strategy": "A",
        "value": result.value,
        "compute_count": result.compute_count,
        "cached": result.cached,
        "exception_type": result.exception_type,
    })
    
    result = run_slots_scenario(with_dict=True)
    results.append({
        "scenario": "__slots__ (with __dict__)",
        "strategy": "A",
        "value": result.value,
        "compute_count": result.compute_count,
        "cached": result.cached,
        "exception_type": result.exception_type,
    })
    
    for strategy in ["A", "D"]:
        result = run_concurrent_first_access_scenario(strategy)
        results.append({
            "scenario": "동시 첫 접근",
            "strategy": strategy,
            "value": "생략",
            "compute_count": result.compute_count,
            "cached": result.cached,
            "exception_type": result.exception_type,
        })
    
    return results


def print_comparison_table(results: List[Dict[str, Any]]) -> None:
    """비교 결과를 표로 출력한다."""
    print("=" * 120)
    print(f"{'시나리오':<30} {'전략':<10} {'값':<15} {'계산 횟수':<12} {'캐시됨':<10} {'예외 타입':<15}")
    print("=" * 120)
    
    for r in results:
        value_str = str(r['value']) if r['value'] != "생략" else "생략"
        cached_str = "O" if r['cached'] else "X"
        exception_str = r['exception_type'] if r['exception_type'] else "-"
        print(
            f"{r['scenario']:<30} "
            f"{r['strategy']:<10} "
            f"{value_str:<15} "
            f"{r['compute_count']:<12} "
            f"{cached_str:<10} "
            f"{exception_str:<15}"
        )
    
    print("=" * 120)


if __name__ == "__main__":
    print(f"Python {platform.python_version()}")
    print()
    
    results = compare_strategies()
    print_comparison_table(results)
    
    sys.exit(0)
