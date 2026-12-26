"""urllib.parse 쿼리 파싱·직렬화의 조용한 실패와 엄격 설계를 비교한다.

3가지 설계:
1) NaiveQueryCodec: parse_qs / dict(parse_qsl) / urlencode 기본값
   - keep_blank_values=False, strict_parsing=False, errors='replace', doseq=False
   - 빈 값 삭제, 기형 토큰 무시, HPP first/last 불일치, UTF-8 치환, '+'→공백,
     리스트 doseq=False 문자열화가 조용히 일어난다.
2) StrictStdlibQueryCodec: parse_qsl 엄격 옵션 + urlencode(doseq=True)
   - 빈 값 유지, 기형 토큰·잘못된 UTF-8·필드 수 상한을 드러내거나 거절한다.
   - 여전히 '+'→공백, '%ZZ'/'%2' 통과, 키별 중복 정책·키-only 플래그는 부족하다.
3) SchemaBoundQueryCodec: FieldRule/QuerySchema + PlusPolicy + QueryLimits
   - 퍼센트 트리플릿·UTF-8·크기 상한·중복/빈값 정책·정규 직렬화를 강제한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Mapping, MutableMapping, Optional, Sequence, Tuple, Union
from urllib.parse import parse_qs, parse_qsl, quote, quote_plus, urlencode

QueryValue = Union[str, List[str]]
QueryMapping = Dict[str, QueryValue]
SerializeInput = Mapping[str, Union[str, Sequence[str]]]


class QueryErrorCode(Enum):
    """SchemaBoundQueryCodec이 보고하는 구조화 오류 코드다."""

    SIZE_LIMIT_EXCEEDED = "SIZE_LIMIT_EXCEEDED"
    FIELD_LIMIT_EXCEEDED = "FIELD_LIMIT_EXCEEDED"
    MALFORMED_FIELD = "MALFORMED_FIELD"
    INVALID_PERCENT_ENCODING = "INVALID_PERCENT_ENCODING"
    INVALID_UTF8 = "INVALID_UTF8"
    DUPLICATE_KEY = "DUPLICATE_KEY"
    BLANK_VALUE_NOT_ALLOWED = "BLANK_VALUE_NOT_ALLOWED"
    UNKNOWN_KEY = "UNKNOWN_KEY"
    FIELD_LENGTH_EXCEEDED = "FIELD_LENGTH_EXCEEDED"
    INVALID_INPUT_TYPE = "INVALID_INPUT_TYPE"


class QueryParseError(ValueError):
    """스키마 바운드 쿼리 파싱·직렬화 실패를 나타낸다."""

    def __init__(self, code: QueryErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class DuplicatePolicy(Enum):
    """동일 키 중복 출현에 대한 정책이다."""

    SINGLE_STRICT = "SINGLE_STRICT"
    FIRST = "FIRST"
    LAST = "LAST"
    MULTI = "MULTI"


class BlankPolicy(Enum):
    """빈 값·키-only 토큰에 대한 정책이다."""

    ALLOW_EMPTY = "ALLOW_EMPTY"
    REJECT_EMPTY = "REJECT_EMPTY"
    KEY_ONLY_FLAG = "KEY_ONLY_FLAG"


class PlusPolicy(Enum):
    """'+' 디코드/인코드 정책이다."""

    FORM_SPACE = "FORM_SPACE"
    RFC3986_LITERAL = "RFC3986_LITERAL"


@dataclass(frozen=True)
class FieldRule:
    """단일 쿼리 키에 대한 중복·빈값 규칙이다."""

    duplicate: DuplicatePolicy = DuplicatePolicy.SINGLE_STRICT
    blank: BlankPolicy = BlankPolicy.ALLOW_EMPTY


@dataclass(frozen=True)
class QueryLimits:
    """파싱 전·중에 강제하는 크기 상한이다."""

    max_query_bytes: int = 8_192
    max_num_fields: int = 100
    max_key_length: int = 256
    max_value_length: int = 2_048


@dataclass(frozen=True)
class QuerySchema:
    """허용 키·정책·상한·알 수 없는 키 허용 여부를 묶는다."""

    fields: Mapping[str, FieldRule] = field(default_factory=dict)
    allow_unknown_keys: bool = False
    unknown_rule: FieldRule = field(
        default_factory=lambda: FieldRule(
            duplicate=DuplicatePolicy.MULTI,
            blank=BlankPolicy.ALLOW_EMPTY,
        )
    )
    plus_policy: PlusPolicy = PlusPolicy.RFC3986_LITERAL
    limits: QueryLimits = field(default_factory=QueryLimits)


_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


def _require_str(value: object, name: str) -> str:
    """문자열이 아니면 TypeError를 낸다."""
    if not isinstance(value, str):
        raise TypeError(f"{name} must be str, got {type(value).__name__}")
    return value


class NaiveQueryCodec:
    """stdlib 기본값으로 조용한 실패를 드러내는 나이브 코덱이다."""

    def parse_qs_first_wins(self, qs: str) -> Dict[str, List[str]]:
        """parse_qs 기본값으로 파싱한다. 중복 키는 리스트이며 [0]이 first-wins다."""
        return parse_qs(_require_str(qs, "qs"))

    def parse_qsl_last_wins(self, qs: str) -> Dict[str, str]:
        """dict(parse_qsl)로 파싱한다. 중복 키는 last-wins로 덮어쓴다."""
        return dict(parse_qsl(_require_str(qs, "qs")))

    def serialize(self, params: SerializeInput) -> str:
        """urlencode 기본값(doseq=False)으로 직렬화한다."""
        if not isinstance(params, Mapping):
            raise TypeError(f"params must be a mapping, got {type(params).__name__}")
        return urlencode(params)


class StrictStdlibQueryCodec:
    """parse_qsl 엄격 옵션과 urlencode(doseq=True)를 쓰는 코덱이다."""

    def __init__(self, max_num_fields: Optional[int] = 100) -> None:
        self.max_num_fields = max_num_fields

    def parse(self, qs: str) -> List[Tuple[str, str]]:
        """keep_blank_values/strict_parsing/errors='strict'/max_num_fields로 파싱한다."""
        text = _require_str(qs, "qs")
        return parse_qsl(
            text,
            keep_blank_values=True,
            strict_parsing=True,
            errors="strict",
            max_num_fields=self.max_num_fields,
        )

    def serialize(self, params: SerializeInput) -> str:
        """시퀀스 값을 doseq=True로 펼쳐 직렬화한다."""
        if not isinstance(params, Mapping):
            raise TypeError(f"params must be a mapping, got {type(params).__name__}")
        return urlencode(params, doseq=True)


class SchemaBoundQueryCodec:
    """스키마·정책·상한을 강제하는 타입 안전 쿼리 코덱이다."""

    def __init__(self, schema: QuerySchema) -> None:
        self.schema = schema

    def parse(self, qs: object) -> QueryMapping:
        """쿼리 문자열을 스키마에 맞춰 파싱한다."""
        if not isinstance(qs, str):
            raise QueryParseError(
                QueryErrorCode.INVALID_INPUT_TYPE,
                f"qs must be str, got {type(qs).__name__}",
            )
        text = self._strip_leading_question(qs)
        self._enforce_query_byte_limit(text)
        if text == "":
            return {}
        raw_fields = text.split("&")
        if len(raw_fields) > self.schema.limits.max_num_fields:
            raise QueryParseError(
                QueryErrorCode.FIELD_LIMIT_EXCEEDED,
                f"field count {len(raw_fields)} exceeds "
                f"max_num_fields={self.schema.limits.max_num_fields}",
            )
        collected: Dict[str, List[str]] = {}
        for raw_field in raw_fields:
            key, value, is_key_only = self._split_raw_field(raw_field)
            decoded_key = self._decode_component(key, which="key")
            decoded_value = self._decode_component(value, which="value")
            self._enforce_field_lengths(decoded_key, decoded_value)
            rule = self._resolve_rule(decoded_key)
            self._apply_blank_policy(rule, decoded_key, decoded_value, is_key_only)
            self._collect_value(collected, decoded_key, decoded_value, rule)
        return self._finalize_collected(collected)

    def serialize(
        self,
        params: object,
        *,
        sort_keys: bool = False,
    ) -> str:
        """시퀀스를 펼치고 PlusPolicy에 맞춰 정규 직렬화한다."""
        if not isinstance(params, Mapping):
            raise QueryParseError(
                QueryErrorCode.INVALID_INPUT_TYPE,
                f"params must be a mapping, got {type(params).__name__}",
            )
        items: List[Tuple[str, str, bool]] = []
        keys: List[object] = list(params.keys())
        if sort_keys:
            for key in keys:
                if not isinstance(key, str):
                    raise QueryParseError(
                        QueryErrorCode.INVALID_INPUT_TYPE,
                        f"param key must be str, got {type(key).__name__}",
                    )
            keys = sorted(keys)  # type: ignore[type-var]
        for key in keys:
            if not isinstance(key, str):
                raise QueryParseError(
                    QueryErrorCode.INVALID_INPUT_TYPE,
                    f"param key must be str, got {type(key).__name__}",
                )
            raw_value = params[key]
            rule = self._resolve_rule(key)
            if isinstance(raw_value, str):
                items.extend(self._pairs_for_serialize(key, raw_value, rule))
                continue
            if isinstance(raw_value, Sequence) and not isinstance(
                raw_value, (str, bytes, bytearray)
            ):
                if len(raw_value) == 0:
                    continue
                if rule.duplicate == DuplicatePolicy.SINGLE_STRICT and len(raw_value) > 1:
                    raise QueryParseError(
                        QueryErrorCode.DUPLICATE_KEY,
                        f"duplicate values for single key {key!r}",
                    )
                for item in raw_value:
                    if not isinstance(item, str):
                        raise QueryParseError(
                            QueryErrorCode.INVALID_INPUT_TYPE,
                            f"sequence values must be str, got {type(item).__name__}",
                        )
                    items.extend(self._pairs_for_serialize(key, item, rule))
                continue
            raise QueryParseError(
                QueryErrorCode.INVALID_INPUT_TYPE,
                f"param value must be str or sequence of str, got {type(raw_value).__name__}",
            )
        return self._serialize_items(items)

    def _serialize_items(
        self,
        items: Sequence[Tuple[str, str, bool]],
    ) -> str:
        """키-only 플래그를 반영해 최종 쿼리 문자열을 만든다."""
        parts: List[str] = []
        for key, value, is_key_only in items:
            encoded_key = self._encode_component(key)
            if is_key_only:
                parts.append(encoded_key)
            else:
                parts.append(f"{encoded_key}={self._encode_component(value)}")
        return "&".join(parts)

    def _pairs_for_serialize(
        self,
        key: str,
        value: str,
        rule: FieldRule,
    ) -> List[Tuple[str, str, bool]]:
        """직렬화용 (key, value, is_key_only) 목록을 만든다."""
        if value == "" and rule.blank == BlankPolicy.REJECT_EMPTY:
            raise QueryParseError(
                QueryErrorCode.BLANK_VALUE_NOT_ALLOWED,
                f"blank value not allowed for key {key!r}",
            )
        is_key_only = value == "" and rule.blank == BlankPolicy.KEY_ONLY_FLAG
        return [(key, value, is_key_only)]

    def _strip_leading_question(self, qs: str) -> str:
        """선행 '?' 하나를 제거한다."""
        if qs.startswith("?"):
            return qs[1:]
        return qs

    def _enforce_query_byte_limit(self, text: str) -> None:
        """쿼리 바이트 상한을 검사한다."""
        size = len(text.encode("utf-8"))
        if size > self.schema.limits.max_query_bytes:
            raise QueryParseError(
                QueryErrorCode.SIZE_LIMIT_EXCEEDED,
                f"query size {size} exceeds "
                f"max_query_bytes={self.schema.limits.max_query_bytes}",
            )

    def _split_raw_field(self, raw_field: str) -> Tuple[str, str, bool]:
        """필드를 key/value로 분리한다. '=' 없으면 키-only다."""
        if raw_field == "":
            raise QueryParseError(
                QueryErrorCode.MALFORMED_FIELD,
                "empty field token is not allowed",
            )
        if "=" not in raw_field:
            return raw_field, "", True
        key, value = raw_field.split("=", 1)
        return key, value, False

    def _decode_component(self, raw: str, *, which: str) -> str:
        """PlusPolicy와 엄격 퍼센트·UTF-8 규칙으로 컴포넌트를 디코드한다."""
        text = raw
        if self.schema.plus_policy == PlusPolicy.FORM_SPACE:
            text = text.replace("+", " ")
        out = bytearray()
        index = 0
        length = len(text)
        while index < length:
            char = text[index]
            if char == "%":
                if index + 2 >= length:
                    raise QueryParseError(
                        QueryErrorCode.INVALID_PERCENT_ENCODING,
                        f"incomplete percent encoding in {which}: {raw!r}",
                    )
                hi = text[index + 1]
                lo = text[index + 2]
                if hi not in _HEX_DIGITS or lo not in _HEX_DIGITS:
                    raise QueryParseError(
                        QueryErrorCode.INVALID_PERCENT_ENCODING,
                        f"non-hex percent encoding in {which}: {raw!r}",
                    )
                out.append(int(hi + lo, 16))
                index += 3
                continue
            out.extend(char.encode("utf-8"))
            index += 1
        try:
            return out.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise QueryParseError(
                QueryErrorCode.INVALID_UTF8,
                f"invalid UTF-8 in {which}: {raw!r}",
            ) from exc

    def _encode_component(self, value: str) -> str:
        """PlusPolicy에 맞춰 컴포넌트를 인코드한다."""
        if self.schema.plus_policy == PlusPolicy.FORM_SPACE:
            return quote_plus(value, safe="")
        return quote(value, safe="")

    def _enforce_field_lengths(self, key: str, value: str) -> None:
        """키·값 길이 상한을 검사한다."""
        if len(key) > self.schema.limits.max_key_length:
            raise QueryParseError(
                QueryErrorCode.FIELD_LENGTH_EXCEEDED,
                f"key length {len(key)} exceeds "
                f"max_key_length={self.schema.limits.max_key_length}",
            )
        if len(value) > self.schema.limits.max_value_length:
            raise QueryParseError(
                QueryErrorCode.FIELD_LENGTH_EXCEEDED,
                f"value length {len(value)} exceeds "
                f"max_value_length={self.schema.limits.max_value_length}",
            )

    def _resolve_rule(self, key: str) -> FieldRule:
        """스키마 규칙을 찾거나 unknown 정책을 적용한다."""
        if key in self.schema.fields:
            return self.schema.fields[key]
        if self.schema.allow_unknown_keys:
            return self.schema.unknown_rule
        raise QueryParseError(
            QueryErrorCode.UNKNOWN_KEY,
            f"unknown query key: {key!r}",
        )

    def _apply_blank_policy(
        self,
        rule: FieldRule,
        key: str,
        value: str,
        is_key_only: bool,
    ) -> None:
        """BlankPolicy에 따라 키-only·빈 값을 검사한다."""
        if is_key_only:
            if rule.blank != BlankPolicy.KEY_ONLY_FLAG:
                raise QueryParseError(
                    QueryErrorCode.MALFORMED_FIELD,
                    f"key-only field not allowed for key {key!r}",
                )
            return
        if value == "" and rule.blank == BlankPolicy.REJECT_EMPTY:
            raise QueryParseError(
                QueryErrorCode.BLANK_VALUE_NOT_ALLOWED,
                f"blank value not allowed for key {key!r}",
            )

    def _collect_value(
        self,
        collected: MutableMapping[str, List[str]],
        key: str,
        value: str,
        rule: FieldRule,
    ) -> None:
        """DuplicatePolicy에 따라 값을 수집한다."""
        if key not in collected:
            collected[key] = [value]
            return
        if rule.duplicate == DuplicatePolicy.SINGLE_STRICT:
            raise QueryParseError(
                QueryErrorCode.DUPLICATE_KEY,
                f"duplicate key not allowed: {key!r}",
            )
        if rule.duplicate == DuplicatePolicy.FIRST:
            return
        if rule.duplicate == DuplicatePolicy.LAST:
            collected[key] = [value]
            return
        collected[key].append(value)

    def _finalize_collected(
        self,
        collected: Mapping[str, List[str]],
    ) -> QueryMapping:
        """MULTI는 list, 그 외는 단일 str로 정규화한다."""
        result: QueryMapping = {}
        for key, values in collected.items():
            rule = self._resolve_rule(key)
            if rule.duplicate == DuplicatePolicy.MULTI:
                result[key] = list(values)
            else:
                result[key] = values[0]
        return result
