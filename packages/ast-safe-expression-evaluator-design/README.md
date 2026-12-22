# ast 안전 표현식 평가: 빈 builtins eval·literal_eval·경계 AST 설계 비교

비즈니스 규칙을 문자열로 받아 평가할 때 `eval(expr, {"__builtins__": {}}, env)`처럼 builtins만 비우면 안전하다고 착각하기 쉽다. 실제로는 `().__class__.__base__.__subclasses__()`처럼 속성·호출로 객체 계층을 따라가 로드된 클래스를 노출할 수 있고, 큰 거듭제곱·비트 시프트·시퀀스 반복으로 자원을 폭주시킬 수 있으며, `True + True == 2`처럼 bool이 int로 조용히 섞인다. `ast.literal_eval()`은 리터럴만 허용해 `price * qty >= 10000 and tier in ('vip', 'gold')` 같은 규칙을 `ValueError`로 거절하고, `{'a': 1, 'a': 2}`는 `{'a': 2}`로 조용히 덮어쓴다. Attribute/Call만 막는 무경계 AST 평가기도 지수·시프트·시퀀스 폭주와 bool-as-int는 그대로 둔다. 이 폴더는 NaiveRestrictedEval, LiteralAndUnboundedAstEval, BoundedSafeExpressionEvaluator 3가지 설계를 같은 표현식 묶음으로 비교한다.

## 실행 방법

이 폴더에서 실행한다. 외부 패키지는 쓰지 않는다.

**테스트 실행:**
```bash
python3 -m unittest discover -s tests -v
```

저장소 루트에서는 다음으로 동일하게 실행한다.

```bash
python3 -m unittest discover -s packages/ast-safe-expression-evaluator-design/tests -v
```

CPython 3.12.3에서 테스트 24개가 통과했다.

## 파일

- `src/__init__.py`: 패키지 마커
- `src/safe_expression.py`: 3가지 설계와 오류 계층
  - `NaiveRestrictedEval`: `eval(expr, {"__builtins__": {}}, env)`
  - `LiteralAndUnboundedAstEval`: `ast.literal_eval` + Attribute/Call만 거절하는 무경계 AST 평가기
  - `BoundedSafeExpressionEvaluator`: 허용 노드 사전 검증 + `EvaluatorLimits`
  - 오류: `ExpressionError` 및 `ExpressionSyntaxError`, `DisallowedNodeError`, `ResourceLimitError`, `UnknownVariableError`, `TypeMismatchError`, `DuplicateKeyError`, `DivisionByZeroError`
- `tests/test_safe_expression.py`: 탈출·literal_eval·자원 상한·bool 거절·단락·연쇄 비교·유효 규칙

## 시나리오별 기대 결과

### 1. 빈 builtins eval 탈출

| 설계 | `().__class__.__base__.__subclasses__()` | 관측 |
|---|---|---|
| NaiveRestrictedEval | 로드된 클래스 `list` 반환 | 길이 ≥ 100 (로드 모듈에 따라 변동, 관측 예 162+) |
| LiteralAndUnboundedAstEval | `DisallowedNodeError` (Attribute/Call) | 거절 |
| BoundedSafeExpressionEvaluator | `DisallowedNodeError` (허용 목록 밖) | 거절 |

### 2. literal_eval 한계

| 입력 | literal_eval | Bounded |
|---|---|---|
| `price * qty >= 10000 and tier in ('vip', 'gold')` | `ValueError` | env로 `True`/`False` 평가 |
| `{'a': 1, 'a': 2}` | `{'a': 2}` (조용히 덮어씀) | `DuplicateKeyError` |

### 3. 자원 폭주와 bool-as-int

| 입력 | Naive | Unbounded AST | Bounded (예: max_exponent=8, max_sequence_length=20) |
|---|---|---|---|
| `True + True` / `True + 1` | `2` | `2` | `TypeMismatchError` |
| `2 ** 20` | `1048576` | `1048576` | `ResourceLimitError` |
| `'x' * 21` | 길이 21 | 길이 21 | `ResourceLimitError` |
| `1 << 40` | 큰 정수 | 큰 정수 | `ResourceLimitError` (max_shift_bits 초과 시) |

### 4. Bounded 허용·거절 요약

- 허용 노드: `Expression`, `Constant`, `Name`, `Load`, `UnaryOp`, `BinOp`, `BoolOp`, `Compare`, `IfExp`, `Tuple`, `List`, `Set`, `Dict` 및 안전 산술·논리·비교 연산자
- 거절: `Call`, `Attribute`, `Subscript`, `Lambda`, comprehension, `NamedExpr`(:=) → `DisallowedNodeError`
- `len`/`__import__` 등 env에 없는 이름 → `UnknownVariableError`
- 산술·숫자 순서 비교에서 bool → `TypeMismatchError` (`==`/`!=`, `and`/`or`/`not`은 허용)
- `and`/`or`/`IfExp` 단락: `count > 0 and total / count >= 10`는 `count == 0`일 때 `False` (ZeroDivision 없음)
- 연쇄 비교 `0 <= score <= 100`: 중간 피연산자 AST를 한 번만 방문

### 5. 유효 비즈니스 규칙 예

```python
env = {"price": 5000, "qty": 3, "tier": "vip", "score": 88}
BoundedSafeExpressionEvaluator().evaluate(
    "price * qty >= 10000 and tier in ('vip', 'gold')",
    env,
)  # True
```

## 관측 요약 (이 환경)

- Python 3.12.3
- `python3 -m unittest discover -s packages/ast-safe-expression-evaluator-design/tests -v` → **Ran 24 tests ... OK**
- NaiveRestrictedEval `().__class__.__base__.__subclasses__()` 길이: **≥100** (로드된 모듈에 따라 변동; 단독 관측 예 162, unittest import 이후 더 큼)
- literal_eval 중복 키: `{'a': 1, 'a': 2}` → `{'a': 2}`
- Bounded: `True + 1` → `TypeMismatchError`, `2 ** 11`(max_exponent=10) → `ResourceLimitError`, 중복 dict 키 → `DuplicateKeyError`
