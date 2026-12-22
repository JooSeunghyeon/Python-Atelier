"""eval 빈 builtins·literal_eval·경계 AST 평가기 설계를 검증한다."""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from safe_expression import (
    BoundedSafeExpressionEvaluator,
    DisallowedNodeError,
    DivisionByZeroError,
    DuplicateKeyError,
    EvaluatorLimits,
    ExpressionSyntaxError,
    LiteralAndUnboundedAstEval,
    NaiveRestrictedEval,
    ResourceLimitError,
    TypeMismatchError,
    UnknownVariableError,
    _BoundedAstVisitor,
)


class TestNaiveRestrictedEval(unittest.TestCase):
    """빈 __builtins__ eval의 탈출·자원·bool 경계를 고정한다."""

    def setUp(self) -> None:
        self.evaler = NaiveRestrictedEval()

    def test_empty_builtins_subclasses_escape_exposes_loaded_classes(self) -> None:
        result = self.evaler.evaluate("().__class__.__base__.__subclasses__()")
        self.assertIsInstance(result, list)
        self.assertGreater(len(result), 50)
        self.assertTrue(all(isinstance(item, type) for item in result))
        # 이 환경(CPython 3.12.3)에서 관측한 대략 규모를 기록한다.
        self.assertGreaterEqual(len(result), 100)

    def test_empty_builtins_still_allows_attribute_and_call(self) -> None:
        result = self.evaler.evaluate("().__class__.__name__")
        self.assertEqual(result, "tuple")

    def test_unbounded_exponentiation_and_bool_as_int(self) -> None:
        self.assertEqual(self.evaler.evaluate("True + True"), 2)
        self.assertEqual(self.evaler.evaluate("2 ** 20"), 1_048_576)
        self.assertEqual(self.evaler.evaluate("'ab' * 1000"), "ab" * 1000)
        self.assertEqual(self.evaler.evaluate("1 << 20"), 1 << 20)

    def test_env_variables_work_with_empty_builtins(self) -> None:
        self.assertEqual(self.evaler.evaluate("price * qty", {"price": 10, "qty": 3}), 30)


class TestLiteralAndUnboundedAstEval(unittest.TestCase):
    """literal_eval 한계와 무경계 AST 평가기를 고정한다."""

    def setUp(self) -> None:
        self.evaler = LiteralAndUnboundedAstEval()

    def test_literal_eval_rejects_business_rule_with_names(self) -> None:
        expr = "price * qty >= 10000 and tier in ('vip', 'gold')"
        with self.assertRaises(ValueError):
            self.evaler.literal_eval(expr)

    def test_literal_eval_silently_overwrites_duplicate_dict_keys(self) -> None:
        result = self.evaler.literal_eval("{'a': 1, 'a': 2}")
        self.assertEqual(result, {"a": 2})

    def test_unbounded_blocks_attribute_and_call(self) -> None:
        with self.assertRaises(DisallowedNodeError):
            self.evaler.evaluate("().__class__.__name__")
        with self.assertRaises(DisallowedNodeError):
            self.evaler.evaluate("len([1, 2])", {"len": len})

    def test_unbounded_allows_resource_blowups_and_bool_as_int(self) -> None:
        self.assertEqual(self.evaler.evaluate("True + 1"), 2)
        self.assertEqual(self.evaler.evaluate("2 ** 30"), 2**30)
        self.assertEqual(self.evaler.evaluate("1 << 40"), 1 << 40)
        self.assertEqual(self.evaler.evaluate("[0] * 5000"), [0] * 5000)

    def test_unbounded_evaluates_named_business_rule(self) -> None:
        env = {"price": 5000, "qty": 3, "tier": "vip"}
        expr = "price * qty >= 10000 and tier in ('vip', 'gold')"
        self.assertTrue(self.evaler.evaluate(expr, env))


class TestBoundedSafeExpressionEvaluatorSecurity(unittest.TestCase):
    """Bounded 평가기의 보안·허용 목록 거절을 고정한다."""

    def setUp(self) -> None:
        self.evaler = BoundedSafeExpressionEvaluator()

    def test_rejects_attribute_call_subscript_lambda_walrus(self) -> None:
        cases = (
            "().__class__",
            "len([1])",
            "items[0]",
            "(lambda x: x)(1)",
            "(x := 1)",
            "[x for x in items]",
            "{x for x in items}",
            "{k: v for k, v in items}",
            "(x for x in items)",
        )
        for expr in cases:
            with self.subTest(expr=expr):
                with self.assertRaises(DisallowedNodeError):
                    self.evaler.evaluate(expr, {"items": [1], "x": 1, "len": len})

    def test_unknown_variable_including_builtins(self) -> None:
        with self.assertRaises(UnknownVariableError):
            self.evaler.evaluate("len")
        with self.assertRaises(UnknownVariableError):
            self.evaler.evaluate("__import__")
        with self.assertRaises(UnknownVariableError):
            self.evaler.evaluate("missing + 1", {"price": 1})

    def test_rejects_duplicate_dict_literal_keys(self) -> None:
        with self.assertRaises(DuplicateKeyError):
            self.evaler.evaluate("{'a': 1, 'a': 2}")


class TestBoundedSafeExpressionEvaluatorLimits(unittest.TestCase):
    """노드·깊이·지수·시프트·시퀀스·절대값 상한을 고정한다."""

    def test_max_nodes_and_max_depth_checked_before_eval(self) -> None:
        tight = BoundedSafeExpressionEvaluator(
            EvaluatorLimits(max_nodes=5, max_depth=32)
        )
        with self.assertRaises(ResourceLimitError):
            tight.evaluate("1 + 2 + 3 + 4 + 5 + 6")
        shallow = BoundedSafeExpressionEvaluator(
            EvaluatorLimits(max_nodes=200, max_depth=3)
        )
        # 괄호만으로는 AST 깊이가 늘지 않으므로 중첩 BinOp로 깊이를 만든다.
        with self.assertRaises(ResourceLimitError):
            shallow.evaluate("1+(1+(1+(1+(1))))")
        self.assertEqual(
            BoundedSafeExpressionEvaluator(
                EvaluatorLimits(max_nodes=200, max_depth=8)
            ).evaluate("1+(1+(1+(1+(1))))"),
            5,
        )

    def test_max_exponent_and_shift_bits(self) -> None:
        evaler = BoundedSafeExpressionEvaluator(
            EvaluatorLimits(max_exponent=10, max_shift_bits=8, max_abs_number=10**18)
        )
        self.assertEqual(evaler.evaluate("2 ** 10"), 1024)
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("2 ** 11")
        self.assertEqual(evaler.evaluate("1 << 8"), 256)
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("1 << 9")
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("256 >> 9")

    def test_max_sequence_length_for_repeat_both_orders_and_concat(self) -> None:
        evaler = BoundedSafeExpressionEvaluator(
            EvaluatorLimits(max_sequence_length=10, max_abs_number=10**18)
        )
        self.assertEqual(evaler.evaluate("'ab' * 5"), "ababababab")
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("'ab' * 6")
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("6 * 'ab'")
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("[0] * 11")
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("(1, 2) * 6")
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("'abcdefghij' + 'k'")
        self.assertEqual(evaler.evaluate("b'xy' * 5"), b"xy" * 5)
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("b'xy' * 6")

    def test_max_abs_number(self) -> None:
        evaler = BoundedSafeExpressionEvaluator(EvaluatorLimits(max_abs_number=1000))
        self.assertEqual(evaler.evaluate("1000"), 1000)
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("1001")
        with self.assertRaises(ResourceLimitError):
            evaler.evaluate("500 + 501")


class TestBoundedSafeExpressionEvaluatorTypesAndLogic(unittest.TestCase):
    """bool 거절·단락·연쇄 비교·유효 규칙을 고정한다."""

    def setUp(self) -> None:
        self.evaler = BoundedSafeExpressionEvaluator()

    def test_rejects_bool_in_numeric_arithmetic_and_ordering(self) -> None:
        arithmetic = (
            "True + 1",
            "1 + True",
            "True - 1",
            "True * 2",
            "True / 1",
            "True // 1",
            "True % 2",
            "True ** 2",
            "True << 1",
            "1 >> True",
            "+True",
            "-True",
        )
        for expr in arithmetic:
            with self.subTest(expr=expr):
                with self.assertRaises(TypeMismatchError):
                    self.evaler.evaluate(expr)
        ordering = ("True < 1", "True <= 1", "True > 0", "True >= 0")
        for expr in ordering:
            with self.subTest(expr=expr):
                with self.assertRaises(TypeMismatchError):
                    self.evaler.evaluate(expr)

    def test_allows_bool_equality_and_boolean_logic(self) -> None:
        self.assertTrue(self.evaler.evaluate("True == True"))
        self.assertFalse(self.evaler.evaluate("True != True"))
        self.assertTrue(self.evaler.evaluate("True and True"))
        self.assertFalse(self.evaler.evaluate("True and False"))
        self.assertTrue(self.evaler.evaluate("False or True"))
        self.assertFalse(self.evaler.evaluate("not True"))

    def test_short_circuit_and_or_and_ifexp(self) -> None:
        env = {"count": 0, "total": 100}
        self.assertFalse(
            self.evaler.evaluate("count > 0 and total / count >= 10", env)
        )
        self.assertEqual(
            self.evaler.evaluate("count == 0 or total / count", env),
            True,
        )
        self.assertEqual(
            self.evaler.evaluate("0 if count == 0 else total / count", env),
            0,
        )

    def test_chained_comparison_evaluates_middle_once(self) -> None:
        self.assertTrue(self.evaler.evaluate("0 <= score <= 100", {"score": 50}))
        self.assertFalse(self.evaler.evaluate("0 <= score <= 40", {"score": 50}))
        self.assertFalse(self.evaler.evaluate("60 <= score <= 100", {"score": 50}))
        self.assertTrue(self.evaler.evaluate("1 < 2 < 3 < 4"))
        visits: list[str] = []
        visitor = _BoundedAstVisitor({"score": 50}, EvaluatorLimits())
        real_visit_name = visitor.visit_Name

        def tracking_visit_name(node: ast.Name) -> object:
            visits.append(node.id)
            return real_visit_name(node)

        visitor.visit_Name = tracking_visit_name  # type: ignore[method-assign]
        tree = ast.parse("0 <= score <= 100", mode="eval")
        self.assertTrue(visitor.visit(tree.body))
        self.assertEqual(visits, ["score"])

    def test_valid_business_rule_evaluation(self) -> None:
        env = {"price": 5000, "qty": 3, "tier": "vip", "score": 88}
        self.assertTrue(
            self.evaler.evaluate(
                "price * qty >= 10000 and tier in ('vip', 'gold')",
                env,
            )
        )
        self.assertTrue(self.evaler.evaluate("0 <= score <= 100", env))
        self.assertEqual(self.evaler.evaluate("price * qty + 100", env), 15100)
        self.assertEqual(
            self.evaler.evaluate(
                "'ok' if price * qty >= 10000 else 'ng'",
                env,
            ),
            "ok",
        )
        self.assertEqual(self.evaler.evaluate("{'vip': 1, 'gold': 2}"), {"vip": 1, "gold": 2})

    def test_division_by_zero_and_syntax_error(self) -> None:
        with self.assertRaises(DivisionByZeroError):
            self.evaler.evaluate("1 / 0")
        with self.assertRaises(DivisionByZeroError):
            self.evaler.evaluate("1 // 0")
        with self.assertRaises(ExpressionSyntaxError):
            self.evaler.evaluate("1 +")

    def test_in_membership_and_containers(self) -> None:
        env = {"tier": "gold", "tags": ["a", "b"]}
        self.assertTrue(self.evaler.evaluate("tier in ('vip', 'gold')", env))
        self.assertFalse(self.evaler.evaluate("tier not in ('vip', 'gold')", env))
        self.assertEqual(self.evaler.evaluate("[1, 2, 3]"), [1, 2, 3])
        self.assertEqual(self.evaler.evaluate("(1, 2)"), (1, 2))
        self.assertEqual(self.evaler.evaluate("{1, 2}"), {1, 2})
        self.assertEqual(self.evaler.evaluate("{'a': 1, 'b': 2}"), {"a": 1, "b": 2})
        self.assertEqual(self.evaler.evaluate("tags", env), ["a", "b"])


class TestDesignComparisonMatrix(unittest.TestCase):
    """세 설계의 대표 차이를 한곳에서 고정한다."""

    def test_escape_literal_bounded_matrix(self) -> None:
        naive = NaiveRestrictedEval()
        literal = LiteralAndUnboundedAstEval()
        bounded = BoundedSafeExpressionEvaluator(
            EvaluatorLimits(max_exponent=8, max_sequence_length=20)
        )
        escape = "().__class__.__base__.__subclasses__()"
        subclasses = naive.evaluate(escape)
        self.assertGreater(len(subclasses), 50)
        with self.assertRaises(DisallowedNodeError):
            literal.evaluate(escape)
        with self.assertRaises(DisallowedNodeError):
            bounded.evaluate(escape)
        self.assertEqual(literal.evaluate("True + 1"), 2)
        with self.assertRaises(TypeMismatchError):
            bounded.evaluate("True + 1")
        with self.assertRaises(ResourceLimitError):
            bounded.evaluate("2 ** 20")
        with self.assertRaises(ResourceLimitError):
            bounded.evaluate("'x' * 21")


if __name__ == "__main__":
    unittest.main()
