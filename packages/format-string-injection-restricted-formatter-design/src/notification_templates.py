"""사용자 입력 서식 템플릿 주입과 제한 Formatter 설계를 비교한다.

A) str.format 그대로: 필드 이름 속성·인덱스 탐색으로 모듈 전역 비밀 노출
B) format_map + 누락 키 보존: 누락 키는 남지만 속성 탐색은 막지 못함
C) string.Template: 점 경로 거절, 속성 탐색 없음(객체 str() 노출은 가능)
D) RestrictedFormatter: 식별자 키·원시값·변환·너비·정밀도 제한으로 탐색·폭주 거절
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass
from typing import Any, Mapping, Optional


SECRET_TOKEN = "s3cr3t-token"


class TemplateRejected(ValueError):
    """제한 Formatter가 템플릿 또는 값을 거절할 때 사용한다."""


@dataclass(frozen=True)
class RenderOutcome:
    """전략별 렌더 결과를 비교하기 쉽게 담는다."""

    strategy: str
    success: bool
    output: Optional[str]
    exception_type: Optional[str]
    exception_message: Optional[str]
    secret_exposed: bool


class MissingKeyDict(dict):
    """format_map용 dict. 누락 키는 '{key}' 문자열로 남긴다."""

    def __missing__(self, key: str) -> str:
        return "{" + str(key) + "}"


_ALLOWED_VALUE_TYPES = (str, int, float)
_DEFAULT_MAX_WIDTH = 64
_DEFAULT_MAX_PRECISION = 20
# fail-closed: 표준 format_spec 전체만 허용. DOTALL이 있어야 fill에 개행도 파싱된다.
_FORMAT_SPEC = re.compile(
    r"^(?:"
    r"(?P<fill>.)(?P<align>[<>=^])"
    r"|"
    r"(?P<align_only>[<>=^])"
    r")?"
    r"(?P<sign>[+\- ])?"
    r"(?P<z>z)?"
    r"(?P<alt>#)?"
    r"(?P<zero>0)?"
    r"(?P<width>\d+)?"
    r"(?P<grouping>[,_])?"
    r"(?:\.(?P<precision>\d+))?"
    r"(?P<type>[bcdeEfFgGnosxX%])?"
    r"$",
    re.DOTALL,
)


def render_with_format(template: str, **values: Any) -> str:
    """A) str.format을 그대로 호출한다. 속성·인덱스 탐색을 허용한다."""
    return template.format(**values)


def render_with_format_map(template: str, values: Mapping[str, Any]) -> str:
    """B) format_map과 누락 키 보존 dict를 쓴다. 속성 탐색은 막지 못한다."""
    return template.format_map(MissingKeyDict(values))


def render_with_template(
    template: str,
    values: Mapping[str, Any],
    *,
    safe: bool = False,
) -> str:
    """C) string.Template으로 치환한다. 점 경로는 문법 오류다."""
    compiled = string.Template(template)
    if safe:
        return compiled.safe_substitute(values)
    return compiled.substitute(values)


class RestrictedFormatter(string.Formatter):
    """식별자 키만 허용하고 속성·인덱스·위험 변환·과대 너비·정밀도를 거절한다."""

    def __init__(
        self,
        allowed_keys: set[str],
        *,
        max_width: int = _DEFAULT_MAX_WIDTH,
        max_precision: int = _DEFAULT_MAX_PRECISION,
    ) -> None:
        super().__init__()
        self.allowed_keys = allowed_keys
        self.max_width = max_width
        self.max_precision = max_precision

    def get_field(self, field_name: str, args: tuple[Any, ...], kwargs: Mapping[str, Any]) -> tuple[Any, str]:
        if field_name is None or field_name == "":
            raise TemplateRejected("empty field name (auto-numbering) rejected")
        first = field_name.split("[", 1)[0].split(".", 1)[0]
        if first == "":
            raise TemplateRejected("empty field name (auto-numbering) rejected")
        if first.isdigit():
            raise TemplateRejected(f"positional field rejected: {first!r}")
        if not first.isidentifier():
            raise TemplateRejected(f"non-identifier field rejected: {first!r}")
        if first not in self.allowed_keys:
            raise TemplateRejected(f"field name outside allowed keys: {first!r}")
        # 이 검사가 없으면 super().get_field가 속성·인덱스를 따라간다.
        if "." in field_name or "[" in field_name:
            raise TemplateRejected(
                f"attribute or index lookup rejected in field name: {field_name!r}"
            )
        return super().get_field(field_name, args, kwargs)

    def get_value(self, key: Any, args: tuple[Any, ...], kwargs: Mapping[str, Any]) -> Any:
        if isinstance(key, int):
            raise TemplateRejected(f"positional argument rejected: {key!r}")
        if key not in self.allowed_keys:
            raise TemplateRejected(f"field name outside allowed keys: {key!r}")
        return kwargs[key]

    def convert_field(self, value: Any, conversion: Optional[str]) -> Any:
        if conversion is None:
            return value
        if conversion == "s":
            return str(value)
        raise TemplateRejected(f"conversion rejected: !{conversion}")

    def vformat(self, format_string: str, args: tuple[Any, ...], kwargs: Mapping[str, Any]) -> str:
        # parse 시점에 빈 필드·중첩 format_spec을 _vformat 자동번호 변환보다 먼저 거절한다.
        self._reject_parsed_fields(format_string)
        return super().vformat(format_string, args, kwargs)

    def format_field(self, value: Any, format_spec: str) -> str:
        self._reject_invalid_or_excessive_format_spec(format_spec)
        return format(value, format_spec)

    def _reject_parsed_fields(self, format_string: str) -> None:
        for _literal, field_name, format_spec, _conversion in self.parse(format_string):
            if field_name is not None and field_name == "":
                raise TemplateRejected("empty field name (auto-numbering) rejected")
            if format_spec and ("{" in format_spec or "}" in format_spec):
                raise TemplateRejected(
                    f"nested format_spec rejected: {format_spec!r}"
                )

    def _reject_invalid_or_excessive_format_spec(self, format_spec: str) -> None:
        if not format_spec:
            return
        match = _FORMAT_SPEC.fullmatch(format_spec)
        if match is None:
            raise TemplateRejected(f"unknown format_spec rejected: {format_spec!r}")
        width_text = match.group("width")
        if width_text is not None:
            width = int(width_text)
            if width > self.max_width:
                raise TemplateRejected(
                    f"format width {width} exceeds max_width {self.max_width}"
                )
        precision_text = match.group("precision")
        if precision_text is not None:
            precision = int(precision_text)
            if precision > self.max_precision:
                raise TemplateRejected(
                    f"format precision {precision} exceeds max_precision "
                    f"{self.max_precision}"
                )


def _validate_primitive_values(values: Mapping[str, Any]) -> None:
    for key, value in values.items():
        if type(value) not in _ALLOWED_VALUE_TYPES:
            raise TemplateRejected(
                f"value type rejected for {key!r}: {type(value).__name__} "
                f"(only str/int/float allowed)"
            )


def render_restricted(
    template: str,
    values: Mapping[str, Any],
    *,
    max_width: int = _DEFAULT_MAX_WIDTH,
    max_precision: int = _DEFAULT_MAX_PRECISION,
) -> str:
    """D) RestrictedFormatter로 렌더한다. 값은 str/int/float만 허용한다."""
    _validate_primitive_values(values)
    formatter = RestrictedFormatter(
        set(values.keys()),
        max_width=max_width,
        max_precision=max_precision,
    )
    return formatter.format(template, **dict(values))


def outcome_from_call(
    strategy: str,
    secret: str,
    call: Any,
) -> RenderOutcome:
    """호출 결과를 RenderOutcome으로 감싼다."""
    try:
        output = call()
    except Exception as err:
        message = str(err)
        return RenderOutcome(
            strategy=strategy,
            success=False,
            output=None,
            exception_type=type(err).__name__,
            exception_message=message,
            secret_exposed=secret in message,
        )
    text = output if isinstance(output, str) else str(output)
    return RenderOutcome(
        strategy=strategy,
        success=True,
        output=text,
        exception_type=None,
        exception_message=None,
        secret_exposed=secret in text,
    )


def flatten_user_order(user_name: str, order_id: str | int) -> dict[str, str | int]:
    """템플릿 엔진 경계에서 객체를 원시값으로 평탄화하는 예시다."""
    return {"user_name": user_name, "order_id": order_id}
