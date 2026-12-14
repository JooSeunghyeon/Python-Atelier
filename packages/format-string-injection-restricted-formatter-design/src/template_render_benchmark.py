"""A/C/D 렌더 호출당 시간을 timeit으로 측정한다. 데모·테스트와 분리한다."""

from __future__ import annotations

import platform
import timeit


def main() -> None:
    setup = """
from notification_templates import (
    render_restricted,
    render_with_format,
    render_with_template,
)
template_a = "hi {name}, order {order_id}"
template_c = "hi $name, order $order_id"
values = {"name": "kim", "order_id": "42"}
"""
    number = 20000
    repeats = 5
    statements = {
        "A_format": "render_with_format(template_a, **values)",
        "C_template": "render_with_template(template_c, values)",
        "D_restricted": "render_restricted(template_a, values)",
    }
    print(f"Python {platform.python_version()}")
    print(f"timeit number={number}, repeats={repeats}, report=min seconds/call")
    timings: dict[str, float] = {}
    for label, stmt in statements.items():
        samples = timeit.repeat(stmt, setup=setup, number=number, repeat=repeats)
        best = min(samples) / number
        timings[label] = best
        print(f"{label}: {best * 1e6:.3f} us/call")
    base = timings["A_format"]
    print(f"C / A: {timings['C_template'] / base:.2f}x")
    print(f"D / A: {timings['D_restricted'] / base:.2f}x")


if __name__ == "__main__":
    main()
