"""HTTP 쿼리 문자열 파싱·직렬화 3가지 설계를 노출한다."""

from urllib_query_design.codecs import (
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

__all__ = [
    "BlankPolicy",
    "DuplicatePolicy",
    "FieldRule",
    "NaiveQueryCodec",
    "PlusPolicy",
    "QueryErrorCode",
    "QueryLimits",
    "QueryParseError",
    "QuerySchema",
    "SchemaBoundQueryCodec",
    "StrictStdlibQueryCodec",
]
