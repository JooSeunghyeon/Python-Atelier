"""백분위 계산 방식 비교와 표본 하한 검증 설계."""

import math
import statistics


class InsufficientSamples(ValueError):
    """표본 크기가 최소 요구 개수보다 작을 때 발생하는 예외."""
    pass


def percentile_exclusive(data, p):
    """
    exclusive 방식(기본값)으로 p 백분위를 계산한다.
    
    표본이 작을 때 최솟값보다 작거나 최댓값보다 큰 값으로 외삽할 수 있다.
    
    Args:
        data: 숫자 리스트 (최소 2개 필요). 음수 지연 시간도 거절하지 않는다.
              bool 데이터는 int로 취급된다(True=1, False=0).
        p: 백분위 (1~99 정수, bool 불가)
    
    Returns:
        float: p 백분위 값
    
    Raises:
        TypeError: p가 bool이거나 int가 아닐 때
        ValueError: p가 범위 밖일 때
        StatisticsError: 데이터가 1개 이하일 때 (Python 3.12)
        TypeError: 데이터에 None이나 문자열이 섞임
    """
    if isinstance(p, bool) or not isinstance(p, int):
        raise TypeError(f"p는 bool이 아닌 int여야 한다: {type(p).__name__}")
    if not (1 <= p <= 99):
        raise ValueError(f"p는 1~99 범위여야 한다: {p}")
    result = statistics.quantiles(data, n=100, method='exclusive')
    return result[p - 1]


def percentile_inclusive(data, p):
    """
    inclusive 방식으로 p 백분위를 계산한다.
    
    결과는 항상 [최솟값, 최댓값] 범위 안이지만, 보간값이라 실제 관측값이 아닐 수 있다.
    
    Args:
        data: 숫자 리스트 (최소 2개 필요). 음수 지연 시간도 거절하지 않는다.
              bool 데이터는 int로 취급된다(True=1, False=0).
        p: 백분위 (1~99 정수, bool 불가)
    
    Returns:
        float: p 백분위 값
    
    Raises:
        TypeError: p가 bool이거나 int가 아닐 때
        ValueError: p가 범위 밖일 때
        StatisticsError: 데이터가 1개 이하일 때 (Python 3.12)
        TypeError: 데이터에 None이나 문자열이 섞임
    """
    if isinstance(p, bool) or not isinstance(p, int):
        raise TypeError(f"p는 bool이 아닌 int여야 한다: {type(p).__name__}")
    if not (1 <= p <= 99):
        raise ValueError(f"p는 1~99 범위여야 한다: {p}")
    result = statistics.quantiles(data, n=100, method='inclusive')
    return result[p - 1]


def percentile_nearest_rank(data, p):
    """
    nearest-rank 방식으로 p 백분위를 계산한다.
    
    결과는 항상 입력 데이터에 실제로 존재하는 값이다.
    정렬 후 ceil(p/100 * n)번째 원소를 돌려준다.
    
    Args:
        data: 숫자 리스트 (비어 있지 않아야 함). 음수 지연 시간도 거절하지 않는다.
              bool 데이터는 int로 취급된다(True=1, False=0).
        p: 백분위 (0 초과 100 이하, int 또는 float)
    
    Returns:
        float 또는 int: p 백분위 값 (입력 원소)
    
    Raises:
        TypeError: p가 bool이거나 숫자가 아닐 때
        ValueError: 데이터가 비어 있거나 p가 범위 밖일 때
        TypeError: 데이터에 None이나 문자열이 섞임
    
    Examples:
        >>> percentile_nearest_rank([1, 2, 3, 4, 5], 50)
        3
        >>> percentile_nearest_rank([1, 2, 3, 4, 5], 100)
        5
    """
    if not data:
        raise ValueError("데이터가 비어 있다")
    if isinstance(p, bool):
        raise TypeError(f"p는 bool이 될 수 없다: {type(p).__name__}")
    if not isinstance(p, (int, float)):
        raise TypeError(f"p는 숫자여야 한다: {type(p).__name__}")
    if not (0 < p <= 100):
        raise ValueError(f"p는 0 초과 100 이하여야 한다: {p}")
    sorted_data = sorted(data)
    n = len(sorted_data)
    rank = math.ceil(p / 100.0 * n)
    return sorted_data[rank - 1]


def checked_percentile(data, p, *, min_samples=20, method="nearest-rank"):
    """
    표본 크기 하한을 검사한 뒤 백분위를 계산한다.
    
    표본이 min_samples보다 작으면 InsufficientSamples 예외를 낸다.
    충분한 표본이 있을 때만 백분위를 돌려준다.
    
    Args:
        data: 숫자 리스트. 음수 지연 시간도 거절하지 않는다.
              bool 데이터는 int로 취급된다(True=1, False=0).
        p: 백분위 (method에 따라 타입과 범위가 다름:
           exclusive/inclusive는 1~99 정수·bool 불가,
           nearest-rank는 0 초과 100 이하 int/float·bool 불가)
        min_samples: 최소 표본 개수 (기본값 20)
        method: 계산 방식 ("nearest-rank", "exclusive", "inclusive")
    
    Returns:
        float 또는 int: p 백분위 값
    
    Raises:
        InsufficientSamples: 표본이 min_samples보다 작을 때
        TypeError: p가 bool이거나 method에 따라 타입이 잘못됨
        ValueError: p가 범위 밖이거나 method가 잘못됨
        StatisticsError: quantiles에서 오류 (데이터가 1개 이하일 때 등)
        TypeError: 데이터에 None이나 문자열이 섞임
    """
    if len(data) < min_samples:
        raise InsufficientSamples(
            f"표본 부족: 최소 {min_samples}개 필요, 실제 {len(data)}개"
        )
    if method == "nearest-rank":
        return percentile_nearest_rank(data, p)
    elif method == "exclusive":
        return percentile_exclusive(data, p)
    elif method == "inclusive":
        return percentile_inclusive(data, p)
    else:
        raise ValueError(f"알 수 없는 method: {method}")


def percentiles_once(data, ps, method="nearest-rank"):
    """
    여러 백분위를 한 번 정렬 또는 한 번 quantiles 호출로 구한다.
    
    Args:
        data: 숫자 리스트. 음수 지연 시간도 거절하지 않는다.
              bool 데이터는 int로 취급된다(True=1, False=0).
        ps: 백분위 리스트 (예: [50, 90, 95, 99])
        method: "nearest-rank", "exclusive", "inclusive"
    
    Returns:
        dict: {p: 백분위 값}
    
    Raises:
        TypeError: ps의 원소가 bool이거나 method에 따라 타입이 잘못됨
        ValueError: p가 범위 밖이거나 method가 잘못됨
        StatisticsError: quantiles에서 오류
        TypeError: 데이터에 None이나 문자열이 섞임
    """
    if not data:
        raise ValueError("데이터가 비어 있다")
    if method == "nearest-rank":
        sorted_data = sorted(data)
        n = len(sorted_data)
        result = {}
        for p in ps:
            if isinstance(p, bool):
                raise TypeError(f"p는 bool이 될 수 없다: {type(p).__name__}")
            if not isinstance(p, (int, float)):
                raise TypeError(f"p는 숫자여야 한다: {type(p).__name__}")
            if not (0 < p <= 100):
                raise ValueError(f"p는 0 초과 100 이하여야 한다: {p}")
            rank = math.ceil(p / 100.0 * n)
            result[p] = sorted_data[rank - 1]
        return result
    elif method in ("exclusive", "inclusive"):
        for p in ps:
            if isinstance(p, bool) or not isinstance(p, int):
                raise TypeError(f"quantiles 방식에서 p는 bool이 아닌 int여야 한다: {type(p).__name__}")
            if p == 100:
                raise ValueError("quantiles 방식에서는 p=100을 지원하지 않는다")
            if not (1 <= p <= 99):
                raise ValueError(f"quantiles 방식에서는 p가 1~99 범위여야 한다: {p}")
        quantile_result = statistics.quantiles(data, n=100, method=method)
        result = {}
        for p in ps:
            result[p] = quantile_result[p - 1]
        return result
    else:
        raise ValueError(f"알 수 없는 method: {method}")
