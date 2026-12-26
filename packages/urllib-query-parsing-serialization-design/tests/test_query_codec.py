"""urllib 쿼리 파싱·직렬화 3가지 설계를 검증한다."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from urllib_query_design import (
    BlankPolicy,
    DuplicatePolicy,
    FieldRule,
    NaiveQueryCodec,
    PlusPolicy,
    QueryErrorCode,
    QueryLimits,
    QueryParseError,
    QuerySchema,
    SchemaBoundQueryCodec,
    StrictStdlibQueryCodec,
)


def _schema_codec(
    fields: dict | None = None,
    *,
    allow_unknown_keys: bool = False,
    plus_policy: PlusPolicy = PlusPolicy.RFC3986_LITERAL,
    limits: QueryLimits | None = None,
    unknown_rule: FieldRule | None = None,
) -> SchemaBoundQueryCodec:
    """테스트용 SchemaBoundQueryCodec을 만든다."""
    kwargs = {
        "fields": fields or {},
        "allow_unknown_keys": allow_unknown_keys,
        "plus_policy": plus_policy,
        "limits": limits or QueryLimits(),
    }
    if unknown_rule is not None:
        kwargs["unknown_rule"] = unknown_rule
    return SchemaBoundQueryCodec(QuerySchema(**kwargs))


class TestNaiveQueryCodecSilentBugs(unittest.TestCase):
    """NaiveQueryCodec의 조용한 실패 6가지를 고정한다."""

    def setUp(self) -> None:
        self.codec = NaiveQueryCodec()

    def test_keep_blank_values_false_drops_empty_and_key_only(self) -> None:
        self.assertEqual(self.codec.parse_qs_first_wins("flag=&q="), {})
        self.assertEqual(self.codec.parse_qsl_last_wins("flag=&q="), {})
        self.assertEqual(self.codec.parse_qs_first_wins("debug"), {})
        self.assertEqual(self.codec.parse_qsl_last_wins("debug"), {})

    def test_strict_parsing_false_silently_drops_malformed_token(self) -> None:
        self.assertEqual(
            self.codec.parse_qs_first_wins("a=1&broken&b=2"),
            {"a": ["1"], "b": ["2"]},
        )
        self.assertEqual(
            self.codec.parse_qsl_last_wins("a=1&broken&b=2"),
            {"a": "1", "b": "2"},
        )

    def test_hpp_first_wins_vs_last_wins(self) -> None:
        qs = "role=user&role=admin"
        self.assertEqual(self.codec.parse_qs_first_wins(qs)["role"][0], "user")
        self.assertEqual(self.codec.parse_qsl_last_wins(qs)["role"], "admin")

    def test_errors_replace_corrupts_invalid_utf8(self) -> None:
        qs_result = self.codec.parse_qs_first_wins("q=%FF%FE")
        qsl_result = self.codec.parse_qsl_last_wins("q=%FF%FE")
        self.assertEqual(qs_result["q"][0], "\ufffd\ufffd")
        self.assertEqual(qsl_result["q"], "\ufffd\ufffd")

    def test_unquote_plus_turns_plus_into_space(self) -> None:
        email = self.codec.parse_qsl_last_wins("email=user+tag@example.com")
        ts = self.codec.parse_qsl_last_wins("ts=2026-12-26T20:00:00+09:00")
        self.assertEqual(email["email"], "user tag@example.com")
        self.assertEqual(ts["ts"], "2026-12-26T20:00:00 09:00")

    def test_urlencode_doseq_false_stringifies_list(self) -> None:
        encoded = self.codec.serialize({"tag": ["a", "b"]})
        self.assertEqual(encoded, "tag=%5B%27a%27%2C+%27b%27%5D")


class TestStrictStdlibQueryCodec(unittest.TestCase):
    """StrictStdlibQueryCodec의 개선과 남은 한계를 고정한다."""

    def setUp(self) -> None:
        self.codec = StrictStdlibQueryCodec(max_num_fields=10)

    def test_keeps_blank_values(self) -> None:
        self.assertEqual(
            self.codec.parse("flag=&q="),
            [("flag", ""), ("q", "")],
        )

    def test_rejects_malformed_token_without_equals(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            self.codec.parse("a=1&broken&b=2")
        self.assertIn("bad query field", str(ctx.exception))

    def test_rejects_invalid_utf8_with_errors_strict(self) -> None:
        with self.assertRaises(UnicodeDecodeError):
            self.codec.parse("q=%FF%FE")

    def test_still_decodes_plus_as_space(self) -> None:
        self.assertEqual(
            self.codec.parse("email=user+tag@example.com"),
            [("email", "user tag@example.com")],
        )

    def test_passes_malformed_percent_triplets_literally(self) -> None:
        self.assertEqual(self.codec.parse("q=%ZZ"), [("q", "%ZZ")])
        self.assertEqual(self.codec.parse("q=%2"), [("q", "%2")])

    def test_rejects_key_only_flag_under_strict_parsing(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            self.codec.parse("debug")
        self.assertIn("bad query field", str(ctx.exception))

    def test_max_num_fields_raises(self) -> None:
        limited = StrictStdlibQueryCodec(max_num_fields=2)
        with self.assertRaises(ValueError) as ctx:
            limited.parse("a=1&b=2&c=3")
        self.assertIn("Max number of fields exceeded", str(ctx.exception))

    def test_serialize_doseq_true_expands_list(self) -> None:
        self.assertEqual(
            self.codec.serialize({"tag": ["a", "b"]}),
            "tag=a&tag=b",
        )


class TestSchemaBoundBlankAndDuplicatePolicies(unittest.TestCase):
    """BlankPolicy·DuplicatePolicy 동작을 고정한다."""

    def test_allow_empty_keeps_blank_values(self) -> None:
        codec = _schema_codec(
            {
                "flag": FieldRule(blank=BlankPolicy.ALLOW_EMPTY),
                "q": FieldRule(blank=BlankPolicy.ALLOW_EMPTY),
            }
        )
        self.assertEqual(codec.parse("flag=&q="), {"flag": "", "q": ""})

    def test_reject_empty_raises_blank_value_not_allowed(self) -> None:
        codec = _schema_codec(
            {"flag": FieldRule(blank=BlankPolicy.REJECT_EMPTY)}
        )
        with self.assertRaises(QueryParseError) as ctx:
            codec.parse("flag=")
        self.assertEqual(ctx.exception.code, QueryErrorCode.BLANK_VALUE_NOT_ALLOWED)

    def test_key_only_flag_accepts_debug_without_equals(self) -> None:
        codec = _schema_codec(
            {"debug": FieldRule(blank=BlankPolicy.KEY_ONLY_FLAG)}
        )
        self.assertEqual(codec.parse("debug"), {"debug": ""})
        self.assertEqual(codec.serialize({"debug": ""}), "debug")

    def test_duplicate_policies_single_first_last_multi(self) -> None:
        qs = "role=user&role=admin"
        single = _schema_codec(
            {"role": FieldRule(duplicate=DuplicatePolicy.SINGLE_STRICT)}
        )
        with self.assertRaises(QueryParseError) as ctx:
            single.parse(qs)
        self.assertEqual(ctx.exception.code, QueryErrorCode.DUPLICATE_KEY)
        first = _schema_codec(
            {"role": FieldRule(duplicate=DuplicatePolicy.FIRST)}
        )
        last = _schema_codec(
            {"role": FieldRule(duplicate=DuplicatePolicy.LAST)}
        )
        multi = _schema_codec(
            {"role": FieldRule(duplicate=DuplicatePolicy.MULTI)}
        )
        self.assertEqual(first.parse(qs), {"role": "user"})
        self.assertEqual(last.parse(qs), {"role": "admin"})
        self.assertEqual(multi.parse(qs), {"role": ["user", "admin"]})


class TestSchemaBoundEncodingAndLimits(unittest.TestCase):
    """퍼센트·UTF-8·PlusPolicy·DoS 상한을 고정한다."""

    def test_rejects_incomplete_and_non_hex_percent(self) -> None:
        codec = _schema_codec({"q": FieldRule()})
        with self.assertRaises(QueryParseError) as incomplete:
            codec.parse("q=%2")
        self.assertEqual(
            incomplete.exception.code,
            QueryErrorCode.INVALID_PERCENT_ENCODING,
        )
        with self.assertRaises(QueryParseError) as non_hex:
            codec.parse("q=%ZZ")
        self.assertEqual(
            non_hex.exception.code,
            QueryErrorCode.INVALID_PERCENT_ENCODING,
        )

    def test_rejects_invalid_utf8_percent_bytes(self) -> None:
        codec = _schema_codec({"q": FieldRule()})
        with self.assertRaises(QueryParseError) as ctx:
            codec.parse("q=%FF%FE")
        self.assertEqual(ctx.exception.code, QueryErrorCode.INVALID_UTF8)

    def test_plus_policy_form_space_vs_rfc3986_literal(self) -> None:
        form = _schema_codec(
            {"email": FieldRule()},
            plus_policy=PlusPolicy.FORM_SPACE,
        )
        literal = _schema_codec(
            {"email": FieldRule(), "ts": FieldRule()},
            plus_policy=PlusPolicy.RFC3986_LITERAL,
        )
        self.assertEqual(
            form.parse("email=user+tag@example.com")["email"],
            "user tag@example.com",
        )
        self.assertEqual(
            literal.parse("email=user+tag@example.com")["email"],
            "user+tag@example.com",
        )
        self.assertEqual(
            literal.parse("ts=2026-12-26T20:00:00%2B09:00")["ts"],
            "2026-12-26T20:00:00+09:00",
        )
        self.assertEqual(
            literal.serialize({"email": "user+tag@example.com"}),
            "email=user%2Btag%40example.com",
        )
        self.assertEqual(
            form.serialize({"email": "user tag@example.com"}),
            "email=user+tag%40example.com",
        )

    def test_query_byte_and_field_count_limits(self) -> None:
        tiny = _schema_codec(
            {"a": FieldRule()},
            limits=QueryLimits(max_query_bytes=5, max_num_fields=100),
        )
        with self.assertRaises(QueryParseError) as size_ctx:
            tiny.parse("a=123456")
        self.assertEqual(size_ctx.exception.code, QueryErrorCode.SIZE_LIMIT_EXCEEDED)
        few = _schema_codec(
            {
                "a": FieldRule(),
                "b": FieldRule(),
                "c": FieldRule(),
            },
            limits=QueryLimits(max_num_fields=2),
        )
        with self.assertRaises(QueryParseError) as field_ctx:
            few.parse("a=1&b=2&c=3")
        self.assertEqual(field_ctx.exception.code, QueryErrorCode.FIELD_LIMIT_EXCEEDED)

    def test_key_and_value_length_limits(self) -> None:
        codec = _schema_codec(
            {"k": FieldRule()},
            allow_unknown_keys=True,
            limits=QueryLimits(max_key_length=2, max_value_length=3),
            unknown_rule=FieldRule(duplicate=DuplicatePolicy.SINGLE_STRICT),
        )
        with self.assertRaises(QueryParseError) as key_ctx:
            codec.parse("key=1")
        self.assertEqual(key_ctx.exception.code, QueryErrorCode.FIELD_LENGTH_EXCEEDED)
        with self.assertRaises(QueryParseError) as value_ctx:
            codec.parse("k=abcd")
        self.assertEqual(value_ctx.exception.code, QueryErrorCode.FIELD_LENGTH_EXCEEDED)


class TestSchemaBoundRoundTripAndEdges(unittest.TestCase):
    """라운드트립·선행 ?·빈 쿼리·값 내부 '='·입력 타입을 고정한다."""

    def test_leading_question_mark_and_empty_query(self) -> None:
        codec = _schema_codec({"a": FieldRule()})
        self.assertEqual(codec.parse("?a=1"), {"a": "1"})
        self.assertEqual(codec.parse(""), {})
        self.assertEqual(codec.parse("?"), {})

    def test_equals_inside_value_preserved(self) -> None:
        codec = _schema_codec({"token": FieldRule()})
        self.assertEqual(codec.parse("token=a=b=="), {"token": "a=b=="})

    def test_korean_utf8_round_trip(self) -> None:
        codec = _schema_codec({"q": FieldRule()})
        encoded = codec.serialize({"q": "한글"})
        self.assertEqual(encoded, "q=%ED%95%9C%EA%B8%80")
        self.assertEqual(codec.parse(encoded), {"q": "한글"})

    def test_empty_list_serialization_omits_key(self) -> None:
        codec = _schema_codec(
            {"tag": FieldRule(duplicate=DuplicatePolicy.MULTI)}
        )
        self.assertEqual(codec.serialize({"tag": []}), "")
        self.assertEqual(codec.serialize({"tag": ["a", "b"]}), "tag=a&tag=b")

    def test_sort_keys_deterministic_order(self) -> None:
        codec = _schema_codec(
            {"b": FieldRule(), "a": FieldRule()},
            allow_unknown_keys=False,
        )
        self.assertEqual(
            codec.serialize({"b": "2", "a": "1"}, sort_keys=True),
            "a=1&b=2",
        )

    def test_unknown_key_and_invalid_input_types(self) -> None:
        codec = _schema_codec({"a": FieldRule()})
        with self.assertRaises(QueryParseError) as unknown:
            codec.parse("b=1")
        self.assertEqual(unknown.exception.code, QueryErrorCode.UNKNOWN_KEY)
        with self.assertRaises(QueryParseError) as bad_qs:
            codec.parse(123)  # type: ignore[arg-type]
        self.assertEqual(bad_qs.exception.code, QueryErrorCode.INVALID_INPUT_TYPE)
        with self.assertRaises(QueryParseError) as bad_params:
            codec.serialize(["a", "1"])  # type: ignore[arg-type]
        self.assertEqual(bad_params.exception.code, QueryErrorCode.INVALID_INPUT_TYPE)

    def test_space_as_percent20_round_trip_under_rfc3986(self) -> None:
        codec = _schema_codec(
            {"q": FieldRule()},
            plus_policy=PlusPolicy.RFC3986_LITERAL,
        )
        encoded = codec.serialize({"q": "a b"})
        self.assertEqual(encoded, "q=a%20b")
        self.assertEqual(codec.parse(encoded), {"q": "a b"})
        self.assertEqual(codec.parse("q=a%20b+c"), {"q": "a b+c"})


if __name__ == "__main__":
    unittest.main()
