"""사용자 서식 템플릿 주입과 제한 Formatter 설계를 검증한다."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from notification_templates import (
    SECRET_TOKEN,
    MissingKeyDict,
    TemplateRejected,
    render_restricted,
    render_with_format,
    render_with_format_map,
    render_with_template,
)
from template_injection_probe import (
    User,
    run_probe,
    secret_exposure_by_strategy,
)


class TestStrategyAFormatInjection(unittest.TestCase):
    """A) str.format 실패 고정을 검증한다."""

    def test_global_secret_via_attribute_chain(self) -> None:
        user = User("kim")
        actual = render_with_format(
            "{u.__init__.__globals__[SECRET_TOKEN]}", u=user
        )
        self.assertEqual(actual, SECRET_TOKEN)

    def test_str_attribute_and_index(self) -> None:
        self.assertEqual(
            render_with_format("{n.__class__.__name__}", n="kim"),
            "str",
        )
        self.assertEqual(render_with_format("{n[0]}", n="kim"), "k")

    def test_call_like_upper_raises_attribute_error(self) -> None:
        with self.assertRaises(AttributeError) as ctx:
            render_with_format("{n.upper()}", n="kim")
        self.assertIn("upper()", str(ctx.exception))

    def test_huge_width_length(self) -> None:
        actual = render_with_format("{n:>1000000}", n="x")
        self.assertEqual(len(actual), 1000000)

    def test_nested_width_injection(self) -> None:
        actual = render_with_format("{n:>{w}}", n="x", w=5)
        self.assertEqual(actual, "    x")


class TestStrategyBFormatMap(unittest.TestCase):
    """B) format_map도 속성 탐색을 막지 못함을 고정한다."""

    def test_global_secret_still_exposed(self) -> None:
        user = User("kim")
        actual = render_with_format_map(
            "{u.__init__.__globals__[SECRET_TOKEN]}", {"u": user}
        )
        self.assertEqual(actual, SECRET_TOKEN)

    def test_missing_key_preserved(self) -> None:
        actual = render_with_format_map("hi {nobody}", {})
        self.assertEqual(actual, "hi {nobody}")

    def test_missing_key_dict_subclass(self) -> None:
        mapping = MissingKeyDict(name="kim")
        self.assertEqual("hi {nobody}".format_map(mapping), "hi {nobody}")
        self.assertEqual("{name}".format_map(mapping), "kim")


class TestStrategyCTemplate(unittest.TestCase):
    """C) string.Template 경계를 고정한다."""

    def test_dot_path_in_braces_raises_value_error(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            render_with_template("${u.name}", {"u": User("kim")})
        self.assertIn("Invalid placeholder", str(ctx.exception))

    def test_dollar_name_suffix_boundary(self) -> None:
        user = User("kim")
        actual = render_with_template("$u.name", {"u": user})
        self.assertTrue(actual.endswith(".name"))
        self.assertNotIn(SECRET_TOKEN, actual)
        self.assertNotIn("SECRET", actual)

    def test_missing_key_raises_key_error(self) -> None:
        with self.assertRaises(KeyError) as ctx:
            render_with_template("hi $who", {})
        self.assertEqual(ctx.exception.args[0], "who")

    def test_safe_substitute_keeps_placeholder(self) -> None:
        actual = render_with_template("hi $who", {}, safe=True)
        self.assertEqual(actual, "hi $who")


class TestStrategyDRestricted(unittest.TestCase):
    """D) RestrictedFormatter 거절·허용 경계를 고정한다."""

    def test_normal_render(self) -> None:
        actual = render_restricted(
            "hi {user_name}, order {order_id}",
            {"user_name": "kim", "order_id": 7},
        )
        self.assertEqual(actual, "hi kim, order 7")

    def test_attribute_lookup_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted(
                "{u.__init__.__globals__[SECRET_TOKEN]}",
                {"u": "kim"},
            )
        self.assertIn("attribute or index", str(ctx.exception))

    def test_index_lookup_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{n[0]}", {"n": "kim"})
        self.assertIn("attribute or index", str(ctx.exception))

    def test_auto_numbering_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("hi {}", {"name": "kim"})
        self.assertIn("empty field name", str(ctx.exception))

    def test_positional_field_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{0}", {"0": "nope"})
        message = str(ctx.exception)
        self.assertTrue(
            "positional" in message or "non-identifier" in message
            or "outside allowed" in message
        )

    def test_unknown_key_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("hi {nobody}", {"name": "kim"})
        self.assertIn("outside allowed keys", str(ctx.exception))

    def test_repr_and_ascii_conversion_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx_r:
            render_restricted("{n!r}", {"n": "kim"})
        self.assertIn("conversion rejected", str(ctx_r.exception))
        with self.assertRaises(TemplateRejected) as ctx_a:
            render_restricted("{n!a}", {"n": "kim"})
        self.assertIn("conversion rejected", str(ctx_a.exception))

    def test_str_conversion_allowed(self) -> None:
        actual = render_restricted("{n!s}", {"n": "kim"})
        self.assertEqual(actual, "kim")

    def test_width_over_limit_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{n:>1000000}", {"n": "x"}, max_width=64)
        self.assertIn("exceeds max_width", str(ctx.exception))

    def test_width_boundary_exact_allowed(self) -> None:
        actual = render_restricted("{n:>64}", {"n": "x"}, max_width=64)
        self.assertEqual(len(actual), 64)
        self.assertTrue(actual.endswith("x"))

    def test_width_boundary_plus_one_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{n:>65}", {"n": "x"}, max_width=64)
        self.assertIn("exceeds max_width", str(ctx.exception))

    def test_nested_format_spec_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{n:>{w}}", {"n": "x", "w": 5})
        self.assertIn("nested format_spec", str(ctx.exception))

    def test_object_value_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{u}", {"u": User("kim")})
        self.assertIn("value type rejected", str(ctx.exception))

    def test_allowed_format_specs(self) -> None:
        self.assertEqual(
            render_restricted("{price:,}", {"price": 1234}),
            "1,234",
        )
        self.assertEqual(
            render_restricted("{count:>3}", {"count": 7}),
            "  7",
        )
        self.assertEqual(
            render_restricted("{ratio:.2f}", {"ratio": 1.5}),
            "1.50",
        )
        self.assertEqual(
            render_restricted("{n:_}", {"n": 1234}),
            "1_234",
        )
        actual_zero_width = render_restricted("{n:>064}", {"n": "x"}, max_width=64)
        self.assertEqual(len(actual_zero_width), 64)
        self.assertTrue(actual_zero_width.endswith("x"))
        self.assertEqual(actual_zero_width.count("0"), 63)

    def test_newline_fill_huge_width_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{n:\n>1000000}", {"n": "x"}, max_width=64)
        self.assertIn("exceeds max_width", str(ctx.exception))

    def test_tab_fill_huge_width_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{n:\t>1000000}", {"n": "x"}, max_width=64)
        self.assertIn("exceeds max_width", str(ctx.exception))

    def test_arbitrary_fill_huge_width_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{n:*>1000000}", {"n": "x"}, max_width=64)
        self.assertIn("exceeds max_width", str(ctx.exception))

    def test_huge_precision_float_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx_f:
            render_restricted("{n:.1000000f}", {"n": 1.5})
        self.assertIn("exceeds max_precision", str(ctx_f.exception))
        with self.assertRaises(TemplateRejected) as ctx_e:
            render_restricted("{n:.100000e}", {"n": 1.5})
        self.assertIn("exceeds max_precision", str(ctx_e.exception))

    def test_huge_precision_string_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{n:.1000000}", {"n": "x"})
        self.assertIn("exceeds max_precision", str(ctx.exception))

    def test_precision_boundary_exact_allowed(self) -> None:
        actual = render_restricted(
            "{n:.20f}", {"n": 1.5}, max_precision=20
        )
        self.assertEqual(actual, "1.50000000000000000000")

    def test_precision_boundary_plus_one_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{n:.21f}", {"n": 1.5}, max_precision=20)
        self.assertIn("exceeds max_precision", str(ctx.exception))

    def test_unknown_format_spec_rejected(self) -> None:
        # `>>5`는 fill='>' align='>'라 표준 문법에 맞아 허용된다.
        self.assertEqual(
            render_restricted("{n:>>5}", {"n": "x"}),
            ">>>>x",
        )
        with self.assertRaises(TemplateRejected) as ctx_q:
            render_restricted("{n:5q}", {"n": "x"})
        self.assertIn("unknown format_spec", str(ctx_q.exception))
        with self.assertRaises(TemplateRejected) as ctx_bad:
            render_restricted("{n:hello}", {"n": "x"})
        self.assertIn("unknown format_spec", str(ctx_bad.exception))

    def test_literal_braces(self) -> None:
        actual = render_restricted("use {{ and }} around {name}", {"name": "x"})
        self.assertEqual(actual, "use { and } around x")

    def test_unclosed_brace_propagates_value_error(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            render_restricted("hi {name", {"name": "kim"})
        self.assertNotIsInstance(ctx.exception, TemplateRejected)

    def test_whitespace_field_name_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{ name }", {"name": "kim"})
        self.assertIn("non-identifier", str(ctx.exception))

    def test_nested_width_with_identifier_injection_pattern(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{x!s:>{y}}", {"x": "a", "y": 8})
        self.assertIn("nested format_spec", str(ctx.exception))

    def test_bool_value_rejected(self) -> None:
        with self.assertRaises(TemplateRejected) as ctx:
            render_restricted("{flag}", {"flag": True})
        self.assertIn("value type rejected", str(ctx.exception))

    def test_float_value_allowed(self) -> None:
        actual = render_restricted("{rate:.2f}", {"rate": 1.5})
        self.assertEqual(actual, "1.50")


class TestProbeSecretExposure(unittest.TestCase):
    """probe 결과에서 A/B는 노출, C/D는 비노출을 고정한다."""

    def test_secret_exposure_table(self) -> None:
        rows = run_probe()
        exposure = secret_exposure_by_strategy(rows)
        self.assertTrue(exposure["A"])
        self.assertTrue(exposure["B"])
        self.assertFalse(exposure["C"])
        self.assertFalse(exposure["D"])


class TestFormatterParseShape(unittest.TestCase):
    """표준 Formatter.parse 형태를 참고용으로 고정한다."""

    def test_parse_field_parts(self) -> None:
        import string

        parts = list(string.Formatter().parse("{u.name!r:>10} x {0[1]}"))
        self.assertEqual(
            parts,
            [("", "u.name", ">10", "r"), (" x ", "0[1]", "", None)],
        )


if __name__ == "__main__":
    unittest.main()
