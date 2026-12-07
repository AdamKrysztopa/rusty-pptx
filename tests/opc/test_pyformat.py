"""`template % n` for one int, as `next_partname` evaluates user templates."""

from __future__ import annotations

import random

import pytest

from .opcsupport import REPO, native, outcome, upstream_open

FIXED = [
    "%5%",
    "%*%",
    "%*d",
    "%.*d",
    "%05.3d",
    "%-05d",
    "%+05d",
    "% 05d",
    "%#o",
    "%#x",
    "%#X",
    "%x",
    "%5.1f",
    "%e",
    "%E",
    "%g",
    "%#g",
    "%G",
    "%.0e",
    "%.0g",
    "%#.0f",
    "%c",
    "%r",
    "%a",
    "%.1s",
    "%10.3s",
    "%-6s|",
    "%#5d",
    "%hd",
    "%ld",
    "%Ld",
    "%(x)d",
    "%05s",
    "%+s",
    "%+c",
    "%05c",
    "%.3c",
    "%#.3x",
    "%+.3d",
    "%0#8x",
    "%-#8o|",
    "%.0d",
    "%3.0d",
    "% d",
    "%+ d",
    "% +d",
    "%.10g",
    "%.20f",
    "%.15e",
    "%d%q",
    "%q",
    "%(x)q",
    "%*",
    "%.",
    "%5",
    "%-",
    "%%d",
    "%#5.0e",
    "%#.0e",
    "%.0f",
    "%+5.1f",
    "%-+08.2f|",
    "%+08.2f",
    "% e",
    "%5c",
    "%-3c|",
    "%#c",
    "%#s",
    "%e%d",
    "%s%d",
    "%%%d",
    "%5%%",
    "% %",
    "/ppt/slides/slide%d.xml",
    "/ppt/x42/slide%d.xml",
    "/ppt/100%%/a%d.xml",
    "",
    "no conversion",
    "%d",
]
PIECES = [
    "%",
    "%%",
    "-",
    "+",
    " ",
    "#",
    "0",
    "5",
    "12",
    ".",
    "3",
    "*",
    "h",
    "l",
    "d",
    "i",
    "u",
    "o",
    "x",
    "X",
    "e",
    "E",
    "f",
    "F",
    "g",
    "G",
    "c",
    "s",
    "r",
    "a",
    "q",
    "(k)",
    "/a",
    "é",
    "42",
]


def templates(seed: int, count: int) -> list[str]:
    rng = random.Random(seed)
    return [
        "".join(rng.choice(PIECES) for _ in range(rng.randint(1, 6)))
        for _ in range(count)
    ]


@pytest.mark.parametrize("n", [0, 1, 7, 42, 123456789])
def test_fixed_templates(n):
    for t in FIXED:
        assert outcome(native()._format_int, t, n) == outcome(lambda: t % n), t  # noqa: B023


@pytest.mark.parametrize("seed", range(4))
def test_random_templates(seed):
    for t in templates(seed, 3000):
        for n in (1, 42):
            assert outcome(native()._format_int, t, n) == outcome(lambda: t % n), t  # noqa: B023


NEXT = [
    "/ppt/slides/slide%d.xml",
    "/ppt/slides/slide%x.xml",
    "/ppt/slides/slide%03d.xml",
    "/ppt/slides/slide%s.xml",
    "/ppt/slides/slide%5.1f.xml",
    "/ppt/slides/slide%e",
    "/ppt/slides/slide%+d.xml",
    "/ppt/slides/slide%c",
    "/ppt/slides/slide%*d",
    "/ppt/slides/slide%q",
    "ppt/slides/slide%d.xml",
    "/ppt/slideLayouts/slideLayout%o.xml",
    "/ppt/slideLayouts/slideLayout%#x.xml",
    "/ppt/42/slideLayout%d.xml",
    "/%d",
]


@pytest.mark.parametrize("deck", ["minimal.pptx", "sld-slides.pptx"])
def test_next_partname_templates(deck):
    data = (REPO / "tests" / "corpus" / "upstream" / deck).read_bytes()
    pkg = upstream_open(data)
    for tmpl in NEXT:
        want = outcome(pkg.next_partname, tmpl)
        want = (want[0], str(want[1])) if want[0] == "ok" else want
        assert outcome(native()._pkg_op, data, "next_partname", tmpl, None) == want, (
            tmpl
        )
