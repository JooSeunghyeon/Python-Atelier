"""백분위 방식 비교와 성능 측정 함수."""

import random
import time

from latency_percentiles import (
    InsufficientSamples,
    checked_percentile,
    percentile_exclusive,
    percentile_inclusive,
    percentile_nearest_rank,
    percentiles_once,
)


def compare_methods():
    """
    같은 데이터셋 목록을 exclusive, inclusive, nearest-rank 방식으로 계산하고 비교한다.
    
    Returns:
        list[dict]: 각 데이터셋의 비교 결과
    """
    datasets = [
        {
            "name": "latency 10개",
            "data": [12, 15, 11, 40, 13, 14, 12, 16, 300, 13],
            "ps": [50, 90, 95, 99],
        },
        {
            "name": "[10, 20, 30]",
            "data": [10, 20, 30],
            "ps": [1, 50, 99],
        },
        {
            "name": "동점 다수",
            "data": [5, 5, 5, 5, 10, 10, 10, 20, 20, 100],
            "ps": [50, 90, 95],
        },
    ]
    rng = random.Random(20261202)
    large = [rng.randint(5, 500) for _ in range(20000)]
    for n in [10, 100, 1000, 20000]:
        datasets.append({
            "name": f"random 20000개 중 앞 {n}개",
            "data": large[:n],
            "ps": [50, 95, 99],
        })
    results = []
    for ds in datasets:
        data = ds["data"]
        ps = ds["ps"]
        sorted_data = sorted(data)
        data_min = min(data)
        data_max = max(data)
        methods_result = {}
        for p in ps:
            try:
                exc = percentile_exclusive(data, p) if 1 <= p <= 99 else None
            except (ValueError, TypeError):
                exc = None
            try:
                inc = percentile_inclusive(data, p) if 1 <= p <= 99 else None
            except (ValueError, TypeError):
                inc = None
            try:
                nr = percentile_nearest_rank(data, p)
            except (ValueError, TypeError):
                nr = None
            out_of_range_exc = (exc is not None and (exc < data_min or exc > data_max))
            out_of_range_inc = (inc is not None and (inc < data_min or inc > data_max))
            out_of_range_nr = (nr is not None and (nr < data_min or nr > data_max))
            methods_result[f"p{p}"] = {
                "exclusive": exc,
                "inclusive": inc,
                "nearest-rank": nr,
                "out_of_range": {
                    "exclusive": out_of_range_exc,
                    "inclusive": out_of_range_inc,
                    "nearest-rank": out_of_range_nr,
                },
            }
        results.append({
            "name": ds["name"],
            "count": len(data),
            "min": data_min,
            "max": data_max,
            "methods": methods_result,
        })
    return results


def measure_recompute_cost(repeat=20):
    """
    백분위마다 quantiles를 다시 부르기 vs 한 번 호출 재사용 vs nearest-rank 여러 개를 비교한다.
    
    Args:
        repeat: 반복 횟수 (기본값 20)
    
    Returns:
        dict: 측정 결과
    """
    rng = random.Random(20261202)
    data = [rng.randint(5, 500) for _ in range(20000)]
    ps = [50, 90, 95, 99]
    t_start = time.perf_counter()
    for _ in range(repeat):
        for p in ps:
            percentile_exclusive(data, p)
    t_recompute = time.perf_counter() - t_start
    t_start = time.perf_counter()
    for _ in range(repeat):
        percentiles_once(data, ps, method="exclusive")
    t_once = time.perf_counter() - t_start
    t_start = time.perf_counter()
    for _ in range(repeat):
        percentiles_once(data, ps, method="nearest-rank")
    t_nearest = time.perf_counter() - t_start
    return {
        "repeat": repeat,
        "data_count": len(data),
        "ps": ps,
        "recompute_each": t_recompute,
        "once_exclusive": t_once,
        "once_nearest_rank": t_nearest,
        "ratio_recompute_vs_once": t_recompute / t_once if t_once > 0 else None,
        "ratio_recompute_vs_nearest": t_recompute / t_nearest if t_nearest > 0 else None,
    }


def demo_checked_percentile():
    """checked_percentile의 표본 하한 검사 동작을 보여준다."""
    rng = random.Random(20261202)
    large = [rng.randint(5, 500) for _ in range(100)]
    small = [rng.randint(5, 500) for _ in range(10)]
    print("checked_percentile 데모:")
    print(f"  large (100개): p95 = {checked_percentile(large, 95, min_samples=20)}")
    try:
        result = checked_percentile(small, 95, min_samples=20)
        print(f"  small (10개): p95 = {result}")
    except InsufficientSamples as e:
        print(f"  small (10개): {e}")


if __name__ == "__main__":
    print("=== 백분위 방식 비교 ===\n")
    comparison = compare_methods()
    for result in comparison:
        print(f"{result['name']} (n={result['count']}, min={result['min']}, max={result['max']}):")
        for pkey, pval in result["methods"].items():
            exc = pval["exclusive"]
            inc = pval["inclusive"]
            nr = pval["nearest-rank"]
            out = pval["out_of_range"]
            print(f"  {pkey}: exclusive={exc} (범위 밖={out['exclusive']}), "
                  f"inclusive={inc} (범위 밖={out['inclusive']}), "
                  f"nearest-rank={nr} (범위 밖={out['nearest-rank']})")
        print()
    print("\n=== 성능 비교 ===\n")
    perf = measure_recompute_cost(repeat=20)
    print(f"데이터: {perf['data_count']}개, 백분위: {perf['ps']}, 반복: {perf['repeat']}회")
    print(f"백분위마다 quantiles 호출: {perf['recompute_each']:.4f}초")
    print(f"한 번 quantiles 호출 재사용: {perf['once_exclusive']:.4f}초")
    print(f"한 번 정렬 + nearest-rank: {perf['once_nearest_rank']:.4f}초")
    print(f"비율 (recompute / once): {perf['ratio_recompute_vs_once']:.2f}배")
    print(f"비율 (recompute / nearest): {perf['ratio_recompute_vs_nearest']:.2f}배")
    print()
    demo_checked_percentile()
