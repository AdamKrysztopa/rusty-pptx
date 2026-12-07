"""`fit_text` wraps one line per Python frame upstream, and calls user Python on the way.

Each program runs in a subprocess on python-pptx 1.0.2 and on rusty_pptx: the lowest recursion
limit that answers, the XML left below it and the number of times a callback that calls back in is
reached are the same. Where they are not (DIV-200, DIV-202), both numbers are pinned for the
interpreter. Every re-entry ends in `RecursionError`, never a crash.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

FONT = pathlib.Path(__file__).resolve().parent / "corpus" / "fonts" / "DejaVuSans.ttf"
LIBS = ("pptx", "rusty_pptx")

COMMON = r"""
import importlib, json, sys
root = importlib.import_module(sys.argv[1])
layout = importlib.import_module(sys.argv[1] + ".text.layout")
module = importlib.import_module(sys.argv[1] + ".text.text")
Fitter = layout.TextFitter
F = sys.argv[2]
HUGE = 10**12

def frame_of(text, width=560000):
    prs = root.Presentation()
    box = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_textbox(0, 0, width, 914400)
    box.height = importlib.import_module(sys.argv[1] + ".util").Emu(2**31 - 1)
    box.text_frame.text = text
    return box.text_frame
"""

DEPTHS = (
    COMMON
    + r"""
def answers(call, limit):
    try:
        sys.setrecursionlimit(limit)
    except RecursionError:
        return False
    try:
        call()
        return True
    except RecursionError:
        return False
    finally:
        sys.setrecursionlimit(1000)

def lowest(call):
    low, high = 3, 1400
    assert answers(call, high)
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (low, middle) if answers(call, middle) else (middle, high)
    return high

class Seen:
    widths = []
    def __ge__(self, value):
        self.widths.append(value)
        return True

seen = Seen()
Fitter.best_fit_font_size("aa", (seen, HUGE), 18, F)
one_per_line = seen.widths[0] * 3 // 2
SIZES = (1, 2, 3, 5, 9, 17, 65, 1025)
for size in SIZES + (18,):
    Fitter.best_fit_font_size("a", (HUGE, HUGE), size, F)
    Fitter.best_fit_font_size("aa", (HUGE, HUGE), size, F)

def fit(text, size, width=HUGE):
    return lambda: Fitter.best_fit_font_size(text, (width, HUGE), size, F)

frames = {n: frame_of(" ".join(["aa"] * n)) for n in (1, 40, 150)}
for frame in frames.values():
    frame.fit_text(font_file=F)

class Fixed:
    @classmethod
    def best_fit_font_size(cls, *args):
        return 12

def of(kind):
    frame = frame_of("aa" if kind == "run" else "aa\nbb\ncc", 5000000)
    if kind == "break":
        frame.text = ""
        frame.paragraphs[0].add_line_break()
    if kind == "field":
        frame.text = ""
        parse = importlib.import_module(sys.argv[1] + ".oxml").parse_xml
        frame.paragraphs[0]._p.append(parse(
            '<a:fld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
            ' id="{B}" type="slidenum"><a:t>7</a:t></a:fld>'))
    return frame

# Up to the lowest limit that answers with the font applied: the XML left at each limit.
def below(kind):
    of(kind).fit_text(font_file=F)
    left = []
    for limit in range(4, 60):
        frame = of(kind)
        done = answers(lambda: frame.fit_text(font_file=F), limit)
        xml = str(frame._element.xml)
        xml = xml[xml.index("<a:bodyPr"):xml.index("</p:txBody>")]
        left.append([limit, done, " ".join(xml.split()).replace("> <", "><")])
        if done:
            return left

real = module.TextFitter
module.TextFitter = Fixed
applied = {kind: below(kind) for kind in ("run", "paragraphs", "break", "field")}
module.TextFitter = real

print(json.dumps({
    "sizes": [lowest(fit("a", n)) for n in SIZES],
    "words on a line": [lowest(fit(" ".join(["a"] * n), 1)) for n in SIZES],
    "lines": [
        lowest(fit(" ".join(["aa"] * n), 18, one_per_line))
        for n in (1, 2, 3, 4, 5, 8, 9, 16, 17, 40, 100, 250)
    ],
    "fit_text": [lowest(lambda: frames[n].fit_text(font_file=F)) for n in (1, 40, 150)],
    "applying": applied,
}))
"""
)

REENTRY = (
    COMMON
    + r"""
data = open(F, "rb").read()
frame = frame_of("aa bb", 5000000)
frame.fit_text(font_file=F)
real = module.FontFiles, module.TextFitter
fonts = real[0]
laps = [0]

def lap():
    laps[0] += 1

def best(text="a", font=F, width=10**9):
    return Fitter.best_fit_font_size(text, (width, 10**9), 3, font)

class Find:
    @classmethod
    def find(cls, *args):
        lap(); frame.fit_text(); return F

class Margin(module.TextFrame):
    @property
    def margin_left(self):
        lap(); self.fit_text(font_file=F); return 0

class Fit:
    @classmethod
    def best_fit_font_size(cls, *args):
        lap(); frame.fit_text(font_file=F); return 5

class Width:
    def __ge__(self, value):
        lap(); best(width=self); return True

class FsPath:
    def __fspath__(self):
        lap(); best(font=self); return F

class Read:
    def read(self):
        lap(); best(font=self); return data

class New(Fitter):
    def __new__(cls, text, extents, font):
        lap(); cls.best_fit_font_size(text, extents, 3, font)
        return super().__new__(cls, text, extents, font)

class Split:
    def split(self):
        lap(); best(text=self); return ["a"]

class Catalogue(fonts):
    _font_files = None
    @classmethod
    def _installed_fonts(cls):
        lap(); cls.find("a", 1, 2); return {}

class Directories(fonts):
    @classmethod
    def _font_directories(cls):
        lap(); cls._installed_fonts(); return []

def through(name, replacement, call):
    def run():
        setattr(module, name, replacement)
        try:
            call()
        finally:
            module.FontFiles, module.TextFitter = real
    return run

CASES = {
    "find": through("FontFiles", Find, lambda: frame.fit_text()),
    "margin": lambda: Margin(frame._txBody, frame._parent).fit_text(font_file=F),
    "fitter": through("TextFitter", Fit, lambda: frame.fit_text(font_file=F)),
    "width": lambda: best(width=Width()),
    "fspath": lambda: best(font=FsPath()),
    "read": lambda: best(font=Read()),
    "new": lambda: New.best_fit_font_size("a", (10**9, 10**9), 3, F),
    "split": lambda: best(text=Split()),
    "installed": lambda: Catalogue.find("a", 1, 2),
    "directories": lambda: Directories._installed_fonts(),
}
out = {}
for name, call in CASES.items():
    for limit in (200, 1000):
        laps[0] = 0
        sys.setrecursionlimit(limit)
        try:
            call()
            got = "returned"
        except RecursionError:
            got = "RecursionError"
        finally:
            sys.setrecursionlimit(1000)
        out[f"{name} {limit}"] = [got, laps[0]]
for name in ("find", "margin", "fitter"):
    for limit in range(100, 113):
        laps[0] = 0
        sys.setrecursionlimit(limit)
        try:
            CASES[name]()
            got = "returned"
        except RecursionError:
            got = "RecursionError"
        finally:
            sys.setrecursionlimit(1000)
        out[f"{name} {limit}"] = [got, laps[0]]
print(json.dumps(out))
"""
)


def run(program, lib):
    done = subprocess.run(
        [sys.executable, "-I", "-c", program, lib, str(FONT)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, f"{lib}: {done.returncode} {done.stderr[-2000:]}"
    return json.loads(done.stdout)


def test_the_lowest_limit_that_answers_is_python_pptx_s():
    upstream, ours = (run(DEPTHS, lib) for lib in LIBS)
    assert ours == upstream


@pytest.fixture(scope="module")
def reentry():
    return tuple(run(REENTRY, lib) for lib in LIBS)


def test_every_reentrant_callback_ends_in_recursion_error(reentry):
    for outcomes in reentry:
        assert {got for got, _laps in outcomes.values()} == {"RecursionError"}


SAME = ["find", "margin", "fitter", "new", "installed", "directories"]


@pytest.mark.parametrize("name", SAME)
def test_a_callback_into_fit_text_gets_as_many_laps(reentry, name):
    upstream, ours = (
        {case: got for case, got in outcomes.items() if case.rsplit(" ", 1)[0] == name}
        for outcomes in reentry
    )
    swept = name in ("find", "margin", "fitter")
    assert len(upstream) == (15 if swept else 2)
    assert ours == upstream


# DIV-200: where a callback from inside the size search gets another number of laps than
# python-pptx at recursion limit 200, as (python-pptx, rusty_pptx). Every other number is equal.
ONE_LAP_MORE = {
    9: {"width": (17, 18)},
    10: {"width": (17, 18)},
    11: {"width": (17, 18), "fspath": (11, 12)},
}


@pytest.mark.parametrize("name", ["width", "fspath", "read", "split"])
def test_a_callback_inside_the_search_gets_as_many_laps(reentry, name):
    upstream, ours = (
        [outcomes[f"{name} {limit}"][1] for limit in (200, 1000)]
        for outcomes in reentry
    )
    expected = list(upstream)
    differs = ONE_LAP_MORE.get(sys.version_info[1], {}).get(name)
    if differs:
        assert upstream[0] == differs[0]
        expected[0] = differs[1]
    assert ours == expected


MEMBERS = (
    COMMON
    + r"""
class Fixed:
    @classmethod
    def best_fit_font_size(cls, *args):
        return 12

def of(kind):
    prs = root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    if kind == "placeholder":
        frame = slide.placeholders[1].text_frame
        frame.text = "aa"
        return frame
    box = slide.shapes.add_textbox(0, 0, 5000000, 914400)
    if kind == "empty run":
        box.text_frame.paragraphs[0].add_run()
    return box.text_frame

def lowest(kind):
    of(kind).fit_text(font_file=F)
    for limit in range(4, 60):
        frame = of(kind)
        try:
            sys.setrecursionlimit(limit)
        except RecursionError:
            continue
        try:
            frame.fit_text(font_file=F)
            done = True
        except RecursionError:
            done = False
        finally:
            sys.setrecursionlimit(1000)
        if done:
            return limit

module.TextFitter = Fixed
print(json.dumps({k: lowest(k) for k in ("empty paragraph", "empty run", "placeholder")}))
"""
)

# DIV-202: the lowest limit of (python-pptx, rusty_pptx) for contents whose depth is inside the
# members `fit_text` calls.
MEMBER_LIMITS = {
    9: {"empty paragraph": (11, 7), "empty run": (16, 7), "placeholder": (26, 24)},
    11: {"empty paragraph": (11, 7), "empty run": (16, 7), "placeholder": (25, 29)},
    13: {"empty paragraph": (8, 5), "empty run": (11, 5), "placeholder": (20, 14)},
}
MEMBER_LIMITS[10] = MEMBER_LIMITS[9]
MEMBER_LIMITS[12] = MEMBER_LIMITS[14] = MEMBER_LIMITS[13]


def test_depths_inside_the_members_fit_text_calls():
    upstream, ours = (run(MEMBERS, lib) for lib in LIBS)
    got = {kind: (upstream[kind], ours[kind]) for kind in upstream}
    assert got == MEMBER_LIMITS[min(sys.version_info[1], 14)]
