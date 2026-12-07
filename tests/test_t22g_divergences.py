"""DIV-200: where `fit_text`, `FontFiles` and `TextFitter` differ from python-pptx 1.0.2 on inputs
that reach their internals. Each test runs the same call on both libraries, except the size
python-pptx cannot list."""

from __future__ import annotations

import importlib
import inspect
import json
import pathlib
import subprocess
import sys

import PIL
import pytest

FONT = pathlib.Path(__file__).resolve().parent / "corpus" / "fonts" / "DejaVuSans.ttf"
LIBS = ("pptx", "rusty_pptx")
BOX = (10**9, 10**9)


def layout(lib):
    return importlib.import_module(f"{lib}.text.layout")


def fit(lib):
    return layout(lib).TextFitter.best_fit_font_size


@pytest.mark.parametrize(
    "owner, names",
    [
        ("text.layout", "ImageFont"),
        ("text.fonts", "_BaseTable _Font _HeadTable _NameTable _Stream _TableFactory"),
    ],
)
def test_private_names_are_not_created(owner, names):
    for lib, present in zip(LIBS, (True, False)):
        found = importlib.import_module(f"{lib}.{owner}")
        for name in names.split():
            assert hasattr(found, name) is present, (lib, name)


def test_a_cached_font_has_getbbox_alone_of_pillows_members():
    upstream, ours = (layout(lib)._Fonts.font(str(FONT), 12) for lib in LIBS)
    names = ("getbbox", "getlength", "path")
    assert [hasattr(upstream, name) for name in names] == [True, True, True]
    assert [hasattr(ours, name) for name in names] == [True, False, False]
    assert ours.getbbox("Ty") == upstream.getbbox("Ty")


def test_the_line_iterator_and_the_predicates_are_native_objects():
    got = {}
    for lib in LIBS:
        fitter = layout(lib).TextFitter(layout(lib)._LineSource("a b"), BOX, str(FONT))
        got[lib] = [
            inspect.isgenerator(iter(fitter._line_source)),
            inspect.isfunction(fitter._fits_inside_predicate),
        ]
    assert got == {"pptx": [True, True], "rusty_pptx": [False, False]}


def test_a_size_too_large_to_list_is_probed_without_the_list():
    """python-pptx builds `list(range(1, max_size + 1))` first, so it is not run here."""
    with pytest.raises(OSError, match="^invalid pixel size$"):
        fit("rusty_pptx")("a", BOX, 10**15, str(FONT))


@pytest.mark.parametrize(
    "path, ours, older",
    [
        ("a\0b", ("ValueError", "embedded null byte"), "TypeError"),
        ("\udcff.ttf", ("OSError", "cannot open resource"), "UnicodeEncodeError"),
    ],
    ids=["a null byte", "an undecodable byte"],
)
def test_a_path_pillow_cannot_encode_gives_pillow_13_errors(path, ours, older):
    def raised(lib):
        try:
            fit(lib)("a", BOX, 6, path)
        except (OSError, TypeError, ValueError) as error:
            return type(error).__name__, str(error)
        return None

    assert raised("rusty_pptx") == ours
    if int(PIL.__version__.split(".")[0]) >= 13:
        assert raised("pptx") == ours
    else:
        assert raised("pptx")[0] == older


BUFFER = r"""
import importlib, json, pathlib, sys
fit = importlib.import_module(sys.argv[1] + ".text.layout").TextFitter.best_fit_font_size
data = pathlib.Path(sys.argv[2]).read_bytes()
asked = []

class Data:
    def __buffer__(self, flags):
        asked.append(flags)
        return memoryview(data)

class Reader:
    def read(self):
        return Data()

try:
    got = fit("a", (10**9, 10**9), 1, Reader())
except TypeError as error:
    got = type(error).__name__
print(json.dumps([got, asked]))
"""


def test_a_buffer_object_is_asked_for_its_buffer_a_second_time():
    upstream, ours = (run(BUFFER, lib, str(FONT)) for lib in LIBS)
    if sys.version_info < (3, 12):
        assert upstream == ours == ["TypeError", []]
    else:
        assert upstream == [1, [0]]
        assert ours == [1, [0, 284]]


def run(program, lib, *args):
    done = subprocess.run(
        [sys.executable, "-I", "-c", program, lib, *args],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


WALK = r"""
import importlib, json, sys
files = importlib.import_module(sys.argv[1] + ".text.fonts").FontFiles
list(files._iter_font_files_in(sys.argv[2] + "/absent"))
sys.setrecursionlimit(50)
try:
    got = len(list(files._iter_font_files_in(sys.argv[2])))
except RecursionError:
    got = "RecursionError"
sys.setrecursionlimit(1000)
print(json.dumps(got))
"""


def test_a_font_folder_nested_deeper_than_the_recursion_limit(tmp_path):
    """Both walk with `os.walk`, which recurses before CPython 3.12."""
    deepest = tmp_path.joinpath(*["d"] * 100)
    deepest.mkdir(parents=True)
    upstream, ours = (run(WALK, lib, str(tmp_path)) for lib in LIBS)
    expected = "RecursionError" if sys.version_info < (3, 12) else 0
    assert (upstream, ours) == (expected, expected)
