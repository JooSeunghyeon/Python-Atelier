"""eval 빈 builtins·literal_eval·경계 AST 평가기 설계를 비교한다.

3가지 설계:
1) NaiveRestrictedEval: eval(expr, {"__builtins__": {}}, env)
   - builtins를 비워도 속성·호출로 객체 계층을 탐색할 수 있다.
   - 지수·시퀀스 반복 등 자원 폭주와 bool이 int처럼 더해지는 조용한 실패를 막지 못한다.
2) LiteralAndUnboundedAstEval: ast.literal_eval + Attribute/Call만 막는 무경계 AST 평가기
   - literal_eval은 변수·비교·논리식을 거절하고, dict 중복 키를 조용히 덮어쓴다.
   - 무경계 평가기는 Call/Attribute를 막아도 지수·시프트·시퀀스 반복 폭주와 bool-as-int를 허용한다.
3) BoundedSafeExpressionEvaluator: 허용 노드 사전 검증 + EvaluatorLimits
   - 노드 수·깊이·지수·시프트·시퀀스·절대값 상한을 평가 전에/중에 강제한다.
   - 산술·숫자 비교에서 bool을 거절하고, and/or/IfExp 단락 평가와 연쇄 비교를 지원한다.
"""

from __future__ import annotations

import ast
import operator
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional, Union

Number = Union[int, float]


class ExpressionError(Exception):
    """표현식 평가 오류의 루트다."""


class ExpressionSyntaxError(ExpressionError):
    """구문 파싱 실패를 나타낸다."""


class DisallowedNodeError(ExpressionError):
    """허용하지 않는 AST 노드·연산자를 나타낸다."""


class ResourceLimitError(ExpressionError):
    """노드 수·깊이·지수·시프트·시퀀스·절대값 상한 초과를 나타낸다."""


class UnknownVariableError(ExpressionError):
    """env에 없는 이름을 나타낸다."""


class TypeMismatchError(ExpressionError):
    """허용되지 않는 피연산자 타입 조합을 나타낸다."""


class DuplicateKeyError(ExpressionError):
    """dict 리터럴의 중복 키를 나타낸다."""


class DivisionByZeroError(ExpressionError):
    """0으로 나누기를 나타낸다."""


@dataclass(frozen=True)
class EvaluatorLimits:
    """BoundedSafeExpressionEvaluator의 자원·크기 상한이다."""

    max_nodes: int = 200
    max_depth: int = 32
    max_exponent: int = 64
    max_shift_bits: int = 64
    max_sequence_length: int = 10_000
    max_abs_number: int = 10**12


_UNARY_OPS: Mapping[type, Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}

_BIN_OPS: Mapping[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
}

_CMP_OPS: Mapping[type, Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda left, right: left in right,
    ast.NotIn: lambda left, right: left not in right,
}

_NUMERIC_BIN_OP_TYPES = (
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.LShift,
    ast.RShift,
)

_NUMERIC_CMP_OP_TYPES = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)

_ALLOWED_NODE_TYPES: frozenset[type] = frozenset(
    {
        ast.Expression,
        ast.Constant,
        ast.Name,
        ast.Load,
        ast.UnaryOp,
        ast.BinOp,
        ast.BoolOp,
        ast.Compare,
        ast.IfExp,
        ast.Tuple,
        ast.List,
        ast.Set,
        ast.Dict,
        ast.UAdd,
        ast.USub,
        ast.Not,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.FloorDiv,
        ast.Mod,
        ast.Pow,
        ast.LShift,
        ast.RShift,
        ast.And,
        ast.Or,
        ast.Eq,
        ast.NotEq,
        ast.Lt,
        ast.LtE,
        ast.Gt,
        ast.GtE,
        ast.In,
        ast.NotIn,
    }
)

_SEQUENCE_TYPES = (str, bytes, list, tuple)


class NaiveRestrictedEval:
    """eval에 빈 __builtins__만 넣은 설계다.

    builtins를 비워도 속성 접근과 호출이 가능해
    ``().__class__.__base__.__subclasses__()``로 로드된 클래스를 노출한다.
    큰 거듭제곱·비트 시프트·시퀀스 반복과 ``True + True == 2``도 막지 못한다.
    """

    def evaluate(self, expr: str, env: Optional[Mapping[str, Any]] = None) -> Any:
        """빈 builtins globals와 env locals로 eval한다."""
        locals_env: dict[str, Any] = dict(env) if env is not None else {}
        return eval(expr, {"__builtins__": {}}, locals_env)


class LiteralAndUnboundedAstEval:
    """literal_eval과 Call/Attribute만 막는 무경계 AST 평가기다.

    literal_eval은 변수·비교·논리 비즈니스 규칙을 ValueError로 거절하고,
    dict 리터럴 중복 키는 마지막 값으로 조용히 덮어쓴다.
    무경계 평가기는 Attribute/Call을 거절해도 자원 폭주와 bool-as-int를 허용한다.
    """

    def literal_eval(self, expr: str) -> Any:
        """ast.literal_eval을 그대로 호출한다."""
        return ast.literal_eval(expr)

    def evaluate(self, expr: str, env: Optional[Mapping[str, Any]] = None) -> Any:
        """Attribute/Call만 거절하는 무경계 AST 평가를 수행한다."""
        try:
            tree = ast.parse(expr, mode="eval")
        except SyntaxError as err:
            raise ExpressionSyntaxError(str(err)) from err
        return _UnboundedAstVisitor(dict(env) if env is not None else {}).visit(tree.body)


class BoundedSafeExpressionEvaluator:
    """허용 노드 사전 검증과 EvaluatorLimits를 강제하는 안전 평가기다."""

    def __init__(self, limits: Optional[EvaluatorLimits] = None) -> None:
        self.limits = limits if limits is not None else EvaluatorLimits()

    def evaluate(self, expr: str, env: Optional[Mapping[str, Any]] = None) -> Any:
        """표현식을 사전 검증한 뒤 한계 안에서 평가한다."""
        try:
            tree = ast.parse(expr, mode="eval")
        except SyntaxError as err:
            raise ExpressionSyntaxError(str(err)) from err
        _validate_ast(tree, self.limits)
        return _BoundedAstVisitor(
            dict(env) if env is not None else {},
            self.limits,
        ).visit(tree.body)


class _UnboundedAstVisitor(ast.NodeVisitor):
    """Call/Attribute만 막고 자원·타입 경계를 두지 않는 평가기다."""

    def __init__(self, env: dict[str, Any]) -> None:
        self.env = env

    def visit(self, node: ast.AST) -> Any:
        if isinstance(node, (ast.Attribute, ast.Call)):
            raise DisallowedNodeError(
                f"disallowed node type: {type(node).__name__}"
            )
        method = getattr(self, f"visit_{type(node).__name__}", None)
        if method is None:
            raise DisallowedNodeError(
                f"unsupported node type: {type(node).__name__}"
            )
        return method(node)

    def visit_Constant(self, node: ast.Constant) -> Any:
        return node.value

    def visit_Name(self, node: ast.Name) -> Any:
        if node.id not in self.env:
            raise UnknownVariableError(f"unknown variable: {node.id!r}")
        return self.env[node.id]

    def visit_UnaryOp(self, node: ast.UnaryOp) -> Any:
        operand = self.visit(node.operand)
        op_type = type(node.op)
        if op_type not in _UNARY_OPS:
            raise DisallowedNodeError(f"disallowed unary op: {op_type.__name__}")
        return _UNARY_OPS[op_type](operand)

    def visit_BinOp(self, node: ast.BinOp) -> Any:
        left = self.visit(node.left)
        right = self.visit(node.right)
        op_type = type(node.op)
        if op_type not in _BIN_OPS:
            raise DisallowedNodeError(f"disallowed binary op: {op_type.__name__}")
        try:
            return _BIN_OPS[op_type](left, right)
        except ZeroDivisionError as err:
            raise DivisionByZeroError(str(err)) from err

    def visit_BoolOp(self, node: ast.BoolOp) -> Any:
        if isinstance(node.op, ast.And):
            value: Any = True
            for value_node in node.values:
                value = self.visit(value_node)
                if not value:
                    return value
            return value
        if isinstance(node.op, ast.Or):
            value = False
            for value_node in node.values:
                value = self.visit(value_node)
                if value:
                    return value
            return value
        raise DisallowedNodeError(f"disallowed bool op: {type(node.op).__name__}")

    def visit_Compare(self, node: ast.Compare) -> Any:
        left = self.visit(node.left)
        for op, comparator in zip(node.ops, node.comparators):
            right = self.visit(comparator)
            op_type = type(op)
            if op_type not in _CMP_OPS:
                raise DisallowedNodeError(f"disallowed compare op: {op_type.__name__}")
            if not _CMP_OPS[op_type](left, right):
                return False
            left = right
        return True

    def visit_IfExp(self, node: ast.IfExp) -> Any:
        if self.visit(node.test):
            return self.visit(node.body)
        return self.visit(node.orelse)

    def visit_Tuple(self, node: ast.Tuple) -> tuple[Any, ...]:
        return tuple(self.visit(elt) for elt in node.elts)

    def visit_List(self, node: ast.List) -> list[Any]:
        return [self.visit(elt) for elt in node.elts]

    def visit_Set(self, node: ast.Set) -> set[Any]:
        return {self.visit(elt) for elt in node.elts}

    def visit_Dict(self, node: ast.Dict) -> dict[Any, Any]:
        result: dict[Any, Any] = {}
        for key_node, value_node in zip(node.keys, node.values):
            if key_node is None:
                raise DisallowedNodeError("dict unpacking (**) is disallowed")
            result[self.visit(key_node)] = self.visit(value_node)
        return result


class _BoundedAstVisitor(ast.NodeVisitor):
    """한계와 타입 규칙을 강제하는 AST 평가기다."""

    def __init__(self, env: dict[str, Any], limits: EvaluatorLimits) -> None:
        self.env = env
        self.limits = limits

    def visit(self, node: ast.AST) -> Any:
        method = getattr(self, f"visit_{type(node).__name__}", None)
        if method is None:
            raise DisallowedNodeError(
                f"disallowed node type: {type(node).__name__}"
            )
        return method(node)

    def visit_Constant(self, node: ast.Constant) -> Any:
        value = node.value
        self._check_number_magnitude(value)
        return value

    def visit_Name(self, node: ast.Name) -> Any:
        if node.id not in self.env:
            raise UnknownVariableError(f"unknown variable: {node.id!r}")
        return self.env[node.id]

    def visit_UnaryOp(self, node: ast.UnaryOp) -> Any:
        operand = self.visit(node.operand)
        op_type = type(node.op)
        if op_type not in _UNARY_OPS:
            raise DisallowedNodeError(f"disallowed unary op: {op_type.__name__}")
        if op_type in (ast.UAdd, ast.USub):
            self._reject_bool_numeric(operand, op_type.__name__)
            if not isinstance(operand, (int, float)):
                raise TypeMismatchError(
                    f"unary {op_type.__name__} requires number, got {type(operand).__name__}"
                )
        result = _UNARY_OPS[op_type](operand)
        self._check_number_magnitude(result)
        return result

    def visit_BinOp(self, node: ast.BinOp) -> Any:
        left = self.visit(node.left)
        right = self.visit(node.right)
        op_type = type(node.op)
        if op_type not in _BIN_OPS:
            raise DisallowedNodeError(f"disallowed binary op: {op_type.__name__}")
        if op_type in _NUMERIC_BIN_OP_TYPES:
            if self._is_sequence_repeat(op_type, left, right):
                return self._bounded_sequence_repeat(left, right)
            if op_type is ast.Add and self._is_sequence_concat(left, right):
                return self._bounded_sequence_concat(left, right)
            self._reject_bool_numeric(left, op_type.__name__)
            self._reject_bool_numeric(right, op_type.__name__)
            if op_type is ast.Pow:
                self._check_exponent(right)
            if op_type in (ast.LShift, ast.RShift):
                self._check_shift(right)
            if not isinstance(left, (int, float)) or not isinstance(right, (int, float)):
                raise TypeMismatchError(
                    f"binary {op_type.__name__} requires numbers, "
                    f"got {type(left).__name__} and {type(right).__name__}"
                )
        try:
            result = _BIN_OPS[op_type](left, right)
        except ZeroDivisionError as err:
            raise DivisionByZeroError(str(err)) from err
        except TypeError as err:
            raise TypeMismatchError(str(err)) from err
        self._check_number_magnitude(result)
        self._check_sequence_length(result)
        return result

    def visit_BoolOp(self, node: ast.BoolOp) -> Any:
        if isinstance(node.op, ast.And):
            value: Any = True
            for value_node in node.values:
                value = self.visit(value_node)
                if not value:
                    return value
            return value
        if isinstance(node.op, ast.Or):
            value = False
            for value_node in node.values:
                value = self.visit(value_node)
                if value:
                    return value
            return value
        raise DisallowedNodeError(f"disallowed bool op: {type(node.op).__name__}")

    def visit_Compare(self, node: ast.Compare) -> Any:
        left = self.visit(node.left)
        for op, comparator in zip(node.ops, node.comparators):
            right = self.visit(comparator)
            op_type = type(op)
            if op_type not in _CMP_OPS:
                raise DisallowedNodeError(f"disallowed compare op: {op_type.__name__}")
            if op_type in _NUMERIC_CMP_OP_TYPES:
                self._reject_bool_numeric(left, op_type.__name__)
                self._reject_bool_numeric(right, op_type.__name__)
            try:
                matched = _CMP_OPS[op_type](left, right)
            except TypeError as err:
                raise TypeMismatchError(str(err)) from err
            if not matched:
                return False
            left = right
        return True

    def visit_IfExp(self, node: ast.IfExp) -> Any:
        if self.visit(node.test):
            return self.visit(node.body)
        return self.visit(node.orelse)

    def visit_Tuple(self, node: ast.Tuple) -> tuple[Any, ...]:
        result = tuple(self.visit(elt) for elt in node.elts)
        self._check_sequence_length(result)
        return result

    def visit_List(self, node: ast.List) -> list[Any]:
        result = [self.visit(elt) for elt in node.elts]
        self._check_sequence_length(result)
        return result

    def visit_Set(self, node: ast.Set) -> set[Any]:
        result = {self.visit(elt) for elt in node.elts}
        if len(result) > self.limits.max_sequence_length:
            raise ResourceLimitError(
                f"set length {len(result)} exceeds max_sequence_length "
                f"{self.limits.max_sequence_length}"
            )
        return result

    def visit_Dict(self, node: ast.Dict) -> dict[Any, Any]:
        result: dict[Any, Any] = {}
        for key_node, value_node in zip(node.keys, node.values):
            if key_node is None:
                raise DisallowedNodeError("dict unpacking (**) is disallowed")
            key = self.visit(key_node)
            if key in result:
                raise DuplicateKeyError(f"duplicate dict key: {key!r}")
            result[key] = self.visit(value_node)
        if len(result) > self.limits.max_sequence_length:
            raise ResourceLimitError(
                f"dict length {len(result)} exceeds max_sequence_length "
                f"{self.limits.max_sequence_length}"
            )
        return result

    def _reject_bool_numeric(self, value: Any, op_name: str) -> None:
        if isinstance(value, bool):
            raise TypeMismatchError(
                f"bool is not allowed in numeric operation {op_name}"
            )

    def _check_number_magnitude(self, value: Any) -> None:
        if isinstance(value, bool):
            return
        if isinstance(value, int) and abs(value) > self.limits.max_abs_number:
            raise ResourceLimitError(
                f"absolute value {abs(value)} exceeds max_abs_number "
                f"{self.limits.max_abs_number}"
            )
        if isinstance(value, float) and abs(value) > float(self.limits.max_abs_number):
            raise ResourceLimitError(
                f"absolute value {abs(value)} exceeds max_abs_number "
                f"{self.limits.max_abs_number}"
            )

    def _check_exponent(self, exponent: Any) -> None:
        if isinstance(exponent, bool) or not isinstance(exponent, int):
            raise TypeMismatchError(
                f"exponent must be int, got {type(exponent).__name__}"
            )
        if abs(exponent) > self.limits.max_exponent:
            raise ResourceLimitError(
                f"exponent {exponent} exceeds max_exponent {self.limits.max_exponent}"
            )

    def _check_shift(self, bits: Any) -> None:
        if isinstance(bits, bool) or not isinstance(bits, int):
            raise TypeMismatchError(
                f"shift bits must be int, got {type(bits).__name__}"
            )
        if bits < 0 or bits > self.limits.max_shift_bits:
            raise ResourceLimitError(
                f"shift bits {bits} outside 0..{self.limits.max_shift_bits}"
            )

    def _check_sequence_length(self, value: Any) -> None:
        if isinstance(value, _SEQUENCE_TYPES) and len(value) > self.limits.max_sequence_length:
            raise ResourceLimitError(
                f"sequence length {len(value)} exceeds max_sequence_length "
                f"{self.limits.max_sequence_length}"
            )

    def _is_sequence_repeat(self, op_type: type, left: Any, right: Any) -> bool:
        if op_type is not ast.Mult:
            return False
        left_seq = isinstance(left, _SEQUENCE_TYPES) and isinstance(right, int) and not isinstance(right, bool)
        right_seq = isinstance(right, _SEQUENCE_TYPES) and isinstance(left, int) and not isinstance(left, bool)
        return left_seq or right_seq

    def _is_sequence_concat(self, left: Any, right: Any) -> bool:
        return isinstance(left, _SEQUENCE_TYPES) and isinstance(right, type(left))

    def _bounded_sequence_repeat(self, left: Any, right: Any) -> Any:
        if isinstance(left, _SEQUENCE_TYPES):
            seq, count = left, right
        else:
            seq, count = right, left
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeMismatchError("sequence repeat count must be int")
        if count < 0:
            raise TypeMismatchError("sequence repeat count must be non-negative")
        if len(seq) * count > self.limits.max_sequence_length:
            raise ResourceLimitError(
                f"repeated sequence length {len(seq) * count} exceeds "
                f"max_sequence_length {self.limits.max_sequence_length}"
            )
        return seq * count

    def _bounded_sequence_concat(self, left: Any, right: Any) -> Any:
        total = len(left) + len(right)
        if total > self.limits.max_sequence_length:
            raise ResourceLimitError(
                f"concatenated sequence length {total} exceeds "
                f"max_sequence_length {self.limits.max_sequence_length}"
            )
        return left + right


def _validate_ast(tree: ast.AST, limits: EvaluatorLimits) -> None:
    """허용 노드·노드 수·깊이를 평가 전에 검사한다."""
    node_count = 0
    max_depth_seen = 0
    stack: list[tuple[ast.AST, int]] = [(tree, 1)]
    while stack:
        node, depth = stack.pop()
        node_count += 1
        if node_count > limits.max_nodes:
            raise ResourceLimitError(
                f"AST node count exceeds max_nodes {limits.max_nodes}"
            )
        if depth > limits.max_depth:
            raise ResourceLimitError(
                f"AST depth {depth} exceeds max_depth {limits.max_depth}"
            )
        max_depth_seen = max(max_depth_seen, depth)
        node_type = type(node)
        if node_type not in _ALLOWED_NODE_TYPES:
            raise DisallowedNodeError(f"disallowed node type: {node_type.__name__}")
        for child in ast.iter_child_nodes(node):
            stack.append((child, depth + 1))
    if max_depth_seen > limits.max_depth:
        raise ResourceLimitError(
            f"AST depth {max_depth_seen} exceeds max_depth {limits.max_depth}"
        )
