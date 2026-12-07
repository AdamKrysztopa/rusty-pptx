"""Reading the integer-string limit must not spend the recursion budget.

Before CPython 3.12 a call of a C function counts against the Python recursion limit, so the
native entries of a package that read `sys.get_int_max_str_digits` through a call raised
`RecursionError` out of that read, and the binding reported it as a `ValueError`.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

PROBE = r"""
import sys, traceback
import rusty_pptx
prs = rusty_pptx.Presentation()
shape = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_textbox(0, 0, 10, 10)
limit = 400
found = []
for left in range(0, 14):
    sys.setrecursionlimit(5000)

    def descend(n):
        if n == 0:
            sys.setrecursionlimit(limit)
            try:
                return "ok" if shape.left == 0 else "wrong"
            except RecursionError:
                return "RE"
        return descend(n - 1)

    base = len(traceback.extract_stack())
    try:
        found.append(descend(limit - base - left))
    except RecursionError:
        found.append("outer")
sys.setrecursionlimit(5000)
print(" ".join(found))
"""


@pytest.mark.parametrize("flags", [["-I"], []], ids=["isolated", "plain"])
def test_a_native_read_near_the_recursion_limit_raises_recursion_error_or_answers(
    flags,
):
    done = subprocess.run(
        [sys.executable, *flags, "-c", PROBE],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-400:]
    assert set(done.stdout.split()) <= {"outer", "RE", "ok"}, done.stdout
    assert "ok" in done.stdout.split()
