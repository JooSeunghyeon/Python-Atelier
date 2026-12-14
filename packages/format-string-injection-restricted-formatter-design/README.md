# 사용자 서식 템플릿 str.format 속성 탐색 노출과 제한 Formatter 설계 비교

운영자가 관리 화면에서 알림 문구 템플릿을 넣고 서버가 `template.format(user=user, order=order)`로 채우면, 템플릿 문자열이 신뢰할 수 없을 때 `str.format`은 필드 이름 안의 속성(`.`)·인덱스(`[ ]`) 조회를 허용한다. `{u.__init__.__globals__[SECRET_TOKEN]}`처럼 모듈 전역 비밀을 읽을 수 있다. 호출은 되지 않지만 너비 지정으로 큰 문자열을 만들 수 있다. 이 폴더는 실패 설계 A·B, `string.Template` C, 식별자·원시값·변환·너비를 제한하는 `RestrictedFormatter` D를 같은 템플릿 묶음으로 비교한다.

## 실행 방법

이 폴더에서 실행한다. 외부 패키지는 쓰지 않는다.

**데모 실행:**
```bash
python3 src/template_injection_probe.py
```

**테스트 실행:**
```bash
python3 -W error -m unittest discover -s tests -v
```

**성능 측정(데모·테스트와 분리):**
```bash
python3 src/template_render_benchmark.py
```

CPython 3.12.3에서 테스트 34개가 경고 없이 통과했다. 이 환경에는 3.13·3.14 인터프리터가 없어 해당 버전은 여기서 재실행하지 못했다. 준비 단계에서 확인한 주입·거절 동작(비밀 노출, format_map, Template 점 경로, Formatter.parse 형태)은 3.12.3에서도 동일했다.

## 파일

- `src/notification_templates.py`: A~D 렌더 함수, `MissingKeyDict`, `RestrictedFormatter`, `TemplateRejected`, `RenderOutcome`
- `src/template_injection_probe.py`: 정상·비밀 탐색·인덱스·호출 흉내·큰 너비·중첩 너비·`!r`·누락 키·Template 점 경로를 A~D에 적용해 표 출력
- `src/template_render_benchmark.py`: A/C/D timeit 측정(비결정 출력이므로 테스트·데모와 분리)
- `tests/test_format_string_injection.py`: 실패 고정, Template 경계, RestrictedFormatter 거절·허용, probe 비밀 노출 표

## 시나리오별 기대 결과

모듈 전역 `SECRET_TOKEN = "s3cr3t-token"`, `User(name)` 객체를 둔다.

### 1. 전역 비밀 속성 탐색

템플릿 `{u.__init__.__globals__[SECRET_TOKEN]}`:

| 전략 | 결과 | 비밀 노출 |
|---|---|---|
| A | `s3cr3t-token` | Y |
| B | `s3cr3t-token` | Y |
| C | `ValueError` (`${u.name}` Invalid placeholder) | N |
| D | `TemplateRejected` (속성·인덱스 거절) | N |

A와 B는 `format`/`format_map`이 필드 이름에서 속성과 인덱스를 따라가 모듈 전역을 읽는다. B의 누락 키 보존 dict는 첫 키 `u`만 찾고 이후 탐색은 막지 못한다.

### 2. 값 타입과 탐색

문자열만 넘겨도 속성·인덱스는 된다.

```python
"{n.__class__.__name__}".format(n="kim")  # "str"
"{n[0]}".format(n="kim")                   # "k"
"{n.upper()}".format(n="kim")              # AttributeError: ... 'upper()'
```

`upper()`는 호출이 아니라 속성 이름 `upper()` 조회다. D는 필드 이름에 `.`/`[`가 있으면 거절하고, 값으로 객체를 넘기면 타입 거절한다. 호출 측에서 `user_name`·`order_id`처럼 원시값으로 평탄화한다.

### 3. 너비와 중첩 서식

| 입력 | A | D (max_width=64) |
|---|---|---|
| `{n:>1000000}` | 길이 1000000 | TemplateRejected (너비 초과) |
| `{n:>64}` | 길이 64 | 허용 |
| `{n:>65}` | 길이 65 | TemplateRejected |
| `{n:>{w}}` (w=5) | `'    x'` | TemplateRejected (중첩 format_spec) |

중첩 서식은 parse 시점 format_spec에 `{`가 보이면 거절한다. `_vformat`이 중첩 필드를 다시 `get_field`로 풀기 전에 막는다.

### 4. 변환과 허용 키

| 입력 | A | D |
|---|---|---|
| `{n!r}` | `'kim'` | TemplateRejected (`!r`) |
| `{n!a}` | `'kim'` | TemplateRejected (`!a`) |
| `{n!s}` | `kim` | 허용 |
| `hi {nobody}` | KeyError | TemplateRejected (허용 키 밖) |
| `hi {}` / `{0}` | 자동번호·위치 인자 | TemplateRejected |

`{price:,}`, `{count:>3}`처럼 너비 상한 안의 일반 서식은 허용한다. `{{` `}}` 리터럴 중괄호는 그대로 처리하고, 닫히지 않은 `{`는 표준 `ValueError`가 전파된다.

### 5. string.Template (C)

| 입력 | 결과 |
|---|---|
| `${u.name}` | `ValueError: Invalid placeholder...` |
| `$u.name` | `$u`만 치환, 결과는 `.name`으로 끝남. 비밀 문자열 없음. 객체 `str()`이 들어가 주소가 섞일 수 있어 데모는 접미만 요약한다. |
| `hi $who` (`substitute`) | `KeyError: 'who'` |
| `hi $who` (`safe=True`) | `hi $who` |

### 6. probe 비밀 노출 표

`global_secret_attr` 케이스:

| A | B | C | D |
|---|---|---|---|
| True | True | False | False |

## 성능 비교

측정: `template_render_benchmark.py`, timeit number=20000, repeats=5, min seconds/call.

환경: CPython 3.12.3, Linux.

| 전략 | 대략 us/call | A 대비 |
|---|---|---|
| A str.format | 0.55~0.77 | 1.00x |
| C Template.substitute | 1.2~1.5 | 약 2x |
| D RestrictedFormatter | 3.6~3.7 | 약 5~7x |

제한 Formatter는 순수 Python 검사라 `str.format`보다 대략 5~7배 느리다. 절대값과 배수는 환경·부하마다 달라 테스트에서 시간을 단언하지 않는다.

## 정리와 한계

1. **신뢰할 수 없는 템플릿에 `str.format`/`format_map`을 쓰면 속성 체인으로 전역을 읽을 수 있다.** 누락 키만 막는 dict 하위 클래스로는 부족하다.
2. **`string.Template`은 점 경로 문법을 거절하지만, `$obj`에 객체를 넘기면 `str(obj)`가 노출될 수 있다.**
3. **`RestrictedFormatter`는 식별자 키·허용 키 집합·`!s`만·너비 상한·중첩 spec 거절·str/int/float 값으로 탐색과 폭주를 줄인다.**
4. **D는 템플릿 문법만 막는다.** 값 자체의 민감도(누구에게 어떤 키를 줄지)는 호출자가 고른다.
5. **너비 상한(기본 64)은 정책 값이다.** 서비스 한도에 맞게 바꾼다.
6. **f-string은 코드 문법이라 사용자 입력 템플릿으로 쓸 수 없다.** 동적 템플릿에는 format/Template/제한 Formatter 같은 런타임 치환이 필요하다.
