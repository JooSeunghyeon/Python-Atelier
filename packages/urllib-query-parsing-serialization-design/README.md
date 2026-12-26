# urllib 쿼리 파싱·직렬화: 기본값·엄격 stdlib·스키마 바운드 설계 비교

HTTP 쿼리 문자열을 `urllib.parse.parse_qs` / `parse_qsl` / `urlencode` 기본값으로 다루면 빈 값·키-only 토큰이 사라지고, `=` 없는 기형 토큰이 조용히 빠지며, 동일 키에 대해 `parse_qs(...)[k][0]`(first-wins)와 `dict(parse_qsl(...))`(last-wins)가 어긋난다. `errors='replace'`는 `%FF%FE`를 `\ufffd\ufffd`로 바꾸고, `unquote_plus`는 `user+tag@...`·`...+09:00`의 `+`를 공백으로 바꾸며, `urlencode(..., doseq=False)`는 리스트를 `"['a', 'b']"` 문자열로 인코딩한다. `parse_qsl(..., keep_blank_values=True, strict_parsing=True, errors='strict', max_num_fields=...)`와 `urlencode(..., doseq=True)`는 상당수를 고치지만, 여전히 `+`→공백·`%ZZ`/`%2` 통과·키별 중복 정책·키-only 플래그는 부족하다. 이 폴더는 NaiveQueryCodec, StrictStdlibQueryCodec, SchemaBoundQueryCodec 3가지 설계를 같은 입력으로 비교한다.

## 실행 방법

이 폴더에서 실행한다. 외부 패키지는 쓰지 않는다.

**테스트 실행:**
```bash
python3 -m unittest discover -s tests -v
```

저장소 루트에서는 다음으로 동일하게 실행한다.

```bash
python3 -m unittest discover -s packages/urllib-query-parsing-serialization-design/tests -v
```

CPython 3.12.3에서 테스트 30개가 통과했다.

## 파일

- `src/__init__.py`: 패키지 마커
- `src/urllib_query_design/__init__.py`: 공개 API re-export
- `src/urllib_query_design/codecs.py`: 3가지 설계와 오류·정책 타입
  - `NaiveQueryCodec`: `parse_qs` first-wins / `dict(parse_qsl)` last-wins / `urlencode` 기본값
  - `StrictStdlibQueryCodec`: 엄격 `parse_qsl` + `urlencode(doseq=True)`
  - `SchemaBoundQueryCodec`: `FieldRule` / `QuerySchema` / `PlusPolicy` / `QueryLimits` / `QueryParseError`
  - 정책: `DuplicatePolicy`, `BlankPolicy`, `PlusPolicy`
  - 오류: `QueryParseError` + `QueryErrorCode`
- `tests/test_query_codec.py`: 조용한 실패·엄격 개선/한계·스키마 정책·상한·라운드트립

## 시나리오별 기대 결과

### 1. 빈 값·키-only·기형 토큰

| 입력 | Naive | StrictStdlib | SchemaBound |
|---|---|---|---|
| `flag=&q=` | `{}` (삭제) | `[('flag',''),('q','')]` | `ALLOW_EMPTY` → `{'flag':'','q':''}` / `REJECT_EMPTY` → `BLANK_VALUE_NOT_ALLOWED` |
| `debug` | `{}` (삭제) | `ValueError: bad query field` | `KEY_ONLY_FLAG` → `{'debug':''}`, 직렬화 `"debug"` |
| `a=1&broken&b=2` | `a`,`b`만 유지 | `ValueError: bad query field: 'broken'` | `MALFORMED_FIELD` (키-only가 스키마 정책에 안 맞으면) |

### 2. HTTP Parameter Pollution (HPP)

| 설계 | `role=user&role=admin` |
|---|---|
| Naive `parse_qs` `[0]` | `"user"` (first-wins) |
| Naive `dict(parse_qsl)` | `"admin"` (last-wins) |
| SchemaBound `SINGLE_STRICT` | `DUPLICATE_KEY` |
| SchemaBound `FIRST` / `LAST` / `MULTI` | `"user"` / `"admin"` / `["user","admin"]` |

### 3. UTF-8·퍼센트·`+` 디코드

| 입력 | Naive | StrictStdlib | SchemaBound |
|---|---|---|---|
| `q=%FF%FE` | `"\ufffd\ufffd"` | `UnicodeDecodeError` | `INVALID_UTF8` |
| `q=%ZZ` / `q=%2` | 리터럴 통과 | 리터럴 통과 | `INVALID_PERCENT_ENCODING` |
| `email=user+tag@example.com` | `"user tag@..."` | 동일 (`+`→공백) | `FORM_SPACE`→공백 / `RFC3986_LITERAL`→리터럴 `+` |
| `ts=...+09:00` | `"... 09:00"` | 동일 | `RFC3986`는 `%2B09:00`로 보존 |

### 4. 직렬화 doseq·정규형

| 입력 | Naive (`doseq=False`) | Strict (`doseq=True`) | SchemaBound |
|---|---|---|---|
| `{'tag': ['a','b']}` | `tag=%5B%27a%27%2C+%27b%27%5D` | `tag=a&tag=b` | `tag=a&tag=b` (빈 리스트는 키 생략) |
| `{'q': '한글'}` | percent-UTF-8 | 동일 | `q=%ED%95%9C%EA%B8%80` 라운드트립 |
| `{'q': 'a b'}` + RFC3986 | `quote_plus` 경향 | `quote_plus` | `q=a%20b` (`+`는 `%2B`) |

### 5. SchemaBound 상한·오류 코드

- `QueryLimits`: `max_query_bytes`, `max_num_fields`, `max_key_length`, `max_value_length`
- `QueryErrorCode`: `SIZE_LIMIT_EXCEEDED`, `FIELD_LIMIT_EXCEEDED`, `MALFORMED_FIELD`, `INVALID_PERCENT_ENCODING`, `INVALID_UTF8`, `DUPLICATE_KEY`, `BLANK_VALUE_NOT_ALLOWED`, `UNKNOWN_KEY`, `FIELD_LENGTH_EXCEEDED`, `INVALID_INPUT_TYPE`
- 선행 `?` 제거, 빈 쿼리 `""`/`"?"` → `{}`, `token=a=b==` 값 보존, `sort_keys=True` 결정적 직렬화

## 관측 요약 (이 환경)

- Python 3.12.3
- `python3 -m unittest discover -s packages/urllib-query-parsing-serialization-design/tests -v` → **Ran 30 tests ... OK**
- Naive HPP: `parse_qs(...)['role'][0] == 'user'`, `dict(parse_qsl(...))['role'] == 'admin'`
- Naive doseq=False: `urlencode({'tag':['a','b']}) == "tag=%5B%27a%27%2C+%27b%27%5D"`
- Naive UTF-8: `q=%FF%FE` → `"\ufffd\ufffd"`
- Strict: `broken`/`debug` → `ValueError`, `%FF%FE` → `UnicodeDecodeError`, `%ZZ`/`%2`는 리터럴 통과, `+`는 여전히 공백
- SchemaBound: `%ZZ`/`%2`/`%FF%FE` 거절, `RFC3986_LITERAL`로 `user+tag`·`%20` 보존, 한글 라운드트립 `q=%ED%95%9C%EA%B8%80`
