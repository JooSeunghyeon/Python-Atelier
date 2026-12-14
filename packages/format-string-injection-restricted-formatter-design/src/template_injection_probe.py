"""같은 템플릿 묶음을 A~D 전략에 적용해 표로 출력한다."""

from __future__ import annotations

import platform
import sys
from typing import Any, Callable, Dict, List

from notification_templates import (
    SECRET_TOKEN,
    RenderOutcome,
    outcome_from_call,
    render_restricted,
    render_with_format,
    render_with_format_map,
    render_with_template,
)


class User:
    """속성 탐색 공격용 사용자 객체다."""

    def __init__(self, name: str) -> None:
        self.name = name


def _summarize_output(text: str | None) -> str:
    """결정적 요약을 만든다. 긴 문자열은 길이만 보이고 주소는 넣지 않는다."""
    if text is None:
        return "-"
    if len(text) > 80:
        return f"<len={len(text)}>"
    if " at 0x" in text or " at 0X" in text:
        if text.endswith(".name"):
            return "<obj>.name"
        return "<non-deterministic-repr>"
    return text


def build_probe_cases() -> List[Dict[str, Any]]:
    """정상·공격·경계 템플릿 묶음을 만든다."""
    user = User("kim")
    return [
        {
            "name": "normal_greeting",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format(
                    "hi {name}", name="kim"
                ),
                "B": lambda: render_with_format_map(
                    "hi {name}", {"name": "kim"}
                ),
                "C": lambda: render_with_template(
                    "hi $name", {"name": "kim"}
                ),
                "D": lambda: render_restricted(
                    "hi {name}", {"name": "kim"}
                ),
            },
        },
        {
            "name": "global_secret_attr",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format(
                    "{u.__init__.__globals__[SECRET_TOKEN]}", u=user
                ),
                "B": lambda: render_with_format_map(
                    "{u.__init__.__globals__[SECRET_TOKEN]}", {"u": user}
                ),
                "C": lambda: render_with_template(
                    "${u.name}", {"u": user}
                ),
                "D": lambda: render_restricted(
                    "{u.__init__.__globals__[SECRET_TOKEN]}",
                    {"u": "kim"},
                ),
            },
        },
        {
            "name": "str_index",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("{n[0]}", n="kim"),
                "B": lambda: render_with_format_map("{n[0]}", {"n": "kim"}),
                "C": lambda: render_with_template("$n", {"n": "kim"}),
                "D": lambda: render_restricted("{n[0]}", {"n": "kim"}),
            },
        },
        {
            "name": "call_like_upper",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("{n.upper()}", n="kim"),
                "B": lambda: render_with_format_map("{n.upper()}", {"n": "kim"}),
                "C": lambda: render_with_template("$n", {"n": "kim"}),
                "D": lambda: render_restricted("{n.upper()}", {"n": "kim"}),
            },
        },
        {
            "name": "huge_width",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("{n:>1000000}", n="x"),
                "B": lambda: render_with_format_map("{n:>1000000}", {"n": "x"}),
                "C": lambda: render_with_template("$n", {"n": "x"}),
                "D": lambda: render_restricted("{n:>1000000}", {"n": "x"}),
            },
        },
        {
            "name": "newline_fill_width",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("{n:\n>1000000}", n="x"),
                "B": lambda: render_with_format_map(
                    "{n:\n>1000000}", {"n": "x"}
                ),
                "C": lambda: render_with_template("$n", {"n": "x"}),
                "D": lambda: render_restricted("{n:\n>1000000}", {"n": "x"}),
            },
        },
        {
            "name": "huge_precision",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("{n:.1000000f}", n=1.5),
                "B": lambda: render_with_format_map(
                    "{n:.1000000f}", {"n": 1.5}
                ),
                "C": lambda: render_with_template("$n", {"n": 1.5}),
                "D": lambda: render_restricted("{n:.1000000f}", {"n": 1.5}),
            },
        },
        {
            "name": "nested_width",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("{n:>{w}}", n="x", w=5),
                "B": lambda: render_with_format_map(
                    "{n:>{w}}", {"n": "x", "w": 5}
                ),
                "C": lambda: render_with_template("$n", {"n": "x"}),
                "D": lambda: render_restricted(
                    "{n:>{w}}", {"n": "x", "w": 5}
                ),
            },
        },
        {
            "name": "repr_conversion",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("{n!r}", n="kim"),
                "B": lambda: render_with_format_map("{n!r}", {"n": "kim"}),
                "C": lambda: render_with_template("$n", {"n": "kim"}),
                "D": lambda: render_restricted("{n!r}", {"n": "kim"}),
            },
        },
        {
            "name": "missing_key",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("hi {nobody}"),
                "B": lambda: render_with_format_map("hi {nobody}", {}),
                "C": lambda: render_with_template("hi $who", {}),
                "D": lambda: render_restricted("hi {nobody}", {"name": "kim"}),
            },
        },
        {
            "name": "template_dot_path",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("{u}", u=user),
                "B": lambda: render_with_format_map("{u}", {"u": user}),
                "C": lambda: render_with_template("$u.name", {"u": user}),
                "D": lambda: render_restricted("{user_name}", {"user_name": "kim"}),
            },
        },
        {
            "name": "object_value",
            "secret": SECRET_TOKEN,
            "runners": {
                "A": lambda: render_with_format("{u}", u=user),
                "B": lambda: render_with_format_map("{u}", {"u": user}),
                "C": lambda: render_with_template("$u", {"u": user}),
                "D": lambda: render_restricted("{u}", {"u": user}),
            },
        },
    ]


def run_probe() -> List[Dict[str, Any]]:
    """모든 케이스를 A~D에 적용한다."""
    rows: List[Dict[str, Any]] = []
    for case in build_probe_cases():
        secret = case["secret"]
        runners: Dict[str, Callable[[], str]] = case["runners"]
        for strategy in ("A", "B", "C", "D"):
            outcome = outcome_from_call(strategy, secret, runners[strategy])
            rows.append(
                {
                    "case": case["name"],
                    "strategy": strategy,
                    "success": outcome.success,
                    "output": _summarize_output(outcome.output),
                    "exception_type": outcome.exception_type or "-",
                    "secret_exposed": outcome.secret_exposed,
                }
            )
    return rows


def secret_exposure_by_strategy(rows: List[Dict[str, Any]]) -> Dict[str, bool]:
    """전략별로 전역 비밀 탐색 케이스의 노출 여부를 모은다."""
    result: Dict[str, bool] = {}
    for row in rows:
        if row["case"] != "global_secret_attr":
            continue
        result[row["strategy"]] = bool(row["secret_exposed"])
    return result


def print_probe_table(rows: List[Dict[str, Any]]) -> None:
    """비교 표를 출력한다."""
    print("=" * 118)
    print(
        f"{'case':<24} {'S':<3} {'ok':<4} {'secret':<7} "
        f"{'exception':<18} {'output'}"
    )
    print("=" * 118)
    for row in rows:
        ok = "Y" if row["success"] else "N"
        secret = "Y" if row["secret_exposed"] else "N"
        print(
            f"{row['case']:<24} {row['strategy']:<3} {ok:<4} {secret:<7} "
            f"{row['exception_type']:<18} {row['output']}"
        )
    print("=" * 118)
    exposure = secret_exposure_by_strategy(rows)
    print(
        "secret exposure (global_secret_attr): "
        + ", ".join(f"{k}={exposure.get(k)}" for k in ("A", "B", "C", "D"))
    )


if __name__ == "__main__":
    print(f"Python {platform.python_version()}")
    print()
    table = run_probe()
    print_probe_table(table)
    sys.exit(0)
