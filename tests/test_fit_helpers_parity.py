"""`fit_text`'s helpers and font cache against python-pptx 1.0.2.

The helpers are private, so both libraries run in this process and every program is run once on
each; the outcomes must be equal.
"""

from __future__ import annotations

import importlib
import pathlib
import sys
import uuid
from functools import partial

import PIL.ImageFont
import pytest

FONT = pathlib.Path(__file__).resolve().parent / "corpus" / "fonts" / "DejaVuSans.ttf"
CARLITO = FONT.with_name("Carlito-Regular.ttf")
LIBS = ("pptx", "rusty_pptx")
BOX = (10**9, 10**9)
SENTENCE = "Hello brave new world of text fitting"


def module(lib, name="text.layout"):
    return importlib.import_module(f"{lib}.{name}")


def fit(lib):
    return module(lib).TextFitter.best_fit_font_size


def outcome(call):
    try:
        return call()
    except Exception as error:  # noqa: BLE001
        return type(error).__name__, str(error)


def same(program):
    upstream, ours = (outcome(partial(program, lib)) for lib in LIBS)
    assert ours == upstream
    return upstream


@pytest.mark.parametrize(
    "owner, names",
    [
        ("text.layout", "_BinarySearchTree _Fonts _Line _LineSource _rendered_size"),
        ("text.fonts", "os sys"),
        (
            "text.layout:TextFitter",
            (
                "_best_fit_font_size _break_line _fits_inside_predicate _font_file "
                "_fits_in_width_predicate _height _line_source _width _wrap_lines"
            ),
        ),
        ("text.text:TextFrame", "_apply_fit _best_fit_font_size _extents _set_font"),
    ],
)
def test_the_helpers_exist(owner, names):
    name, _, member = owner.partition(":")
    for lib in LIBS:
        found = module(lib, name)
        found = getattr(found, member) if member else found
        assert [n for n in names.split() if not hasattr(found, n)] == [], lib


def test_a_textfitter_subclass_gets_a_line_source_and_its_overrides_run():
    def program(lib):
        seen = []

        class Seeing(module(lib).TextFitter):
            def __new__(cls, line_source, extents, font_file):
                seen.append((type(line_source).__name__, repr(line_source)[:30]))
                return super().__new__(cls, line_source, extents, font_file)

            def _wrap_lines(self, line_source, point_size):
                lines = super()._wrap_lines(line_source, point_size)
                seen.append((point_size, lines))
                return lines

            def _break_line(self, line_source, point_size):
                line = super()._break_line(line_source, point_size)
                seen.append((type(line).__name__, str(line.text)))
                return line

        best = Seeing.best_fit_font_size(SENTENCE, (3 * 10**6, 10**9), 30, str(FONT))
        return best, seen

    assert same(program)[0] > 0


@pytest.mark.parametrize(
    "extents", [(10**6, 10**9), (10**9, 10**5), (10**5, 10**5), (1, 1)]
)
def test_the_members_work_on_a_fitter_built_by_hand(extents):
    def program(lib):
        layout = module(lib)
        source = layout._LineSource(SENTENCE)
        fitter = layout.TextFitter(source, extents, str(FONT))
        predicate = fitter._fits_in_width_predicate(12)
        return (
            [fitter._width, fitter._height, fitter._font_file == str(FONT)],
            fitter._line_source is source,
            [bool(predicate(line)) for line in source],
            fitter._fits_inside_predicate(12),
            outcome(lambda: repr(fitter._break_line(source, 12))),
            outcome(lambda: fitter._wrap_lines(source, 12)),
            outcome(lambda: fitter._best_fit_font_size(20)),
        )

    same(program)


def test_the_line_and_tree_classes():
    def program(lib):
        layout = module(lib)
        source = layout._LineSource("  one two   three ")
        lines = list(source)
        tree = layout._BinarySearchTree.from_ordered_sequence(iter(lines))
        node = layout._BinarySearchTree(5)
        for value in (3, 8, 4):
            node.insert(value)
        return (
            [repr(line) for line in lines],
            [(len(line), line.text, repr(line.remainder)) for line in lines],
            [lines[0] > lines[1], lines[0] < lines[1], max(lines).text],
            [bool(source), bool(layout._LineSource("  ")), source.__nonzero__()],
            source == layout._LineSource("  one two   three "),
            outcome(lambda: hash(source)),
            tree.tree(),
            tree.find_max(lambda line: len(line) < 8).text,
            node.find_max(lambda value: value <= 4),
            node.find_max(lambda value: False, "none"),
            layout._BinarySearchTree._bisect([1, 2, 3, 4]),
            layout._BinarySearchTree._bisect([]),
            outcome(lambda: layout._BinarySearchTree.from_ordered_sequence([])),
            layout._Line.__mro__[1:] == (tuple, object),
            sorted(
                n for n in vars(layout._Line) if n in ("__gt__", "__lt__", "__len__")
            ),
        )

    same(program)


@pytest.mark.parametrize(
    "name", ["_LineSource", "_BinarySearchTree", "_Fonts", "_rendered_size"]
)
def test_a_replaced_module_helper_is_used(monkeypatch, name):
    def program(lib):
        layout = module(lib)
        used = []
        if name == "_rendered_size":

            def replacement(text, point_size, font_file):
                used.append((text, point_size))
                return len(text) * point_size * 1000, point_size * 1000

        elif name == "_Fonts":

            class replacement:
                @classmethod
                def font(cls, font_file, point_size):
                    used.append(point_size)

                    class Fixed:
                        def getsize(self, text):
                            return len(text) * point_size // 2, point_size

                    return Fixed()

        else:

            class replacement(getattr(layout, name)):
                def __init__(self, *args):
                    used.append(1)
                    super().__init__(*args)

        with monkeypatch.context() as patch:
            patch.setattr(layout, name, replacement)
            best = fit(lib)(SENTENCE, (10**6, 10**9), 24, str(FONT))
        return best, used

    assert same(program)[1]


def test_a_replaced_member_is_used(monkeypatch):
    def program(lib):
        layout = module(lib)
        seen = []
        real = layout._LineSource.__iter__

        def every_line(self):
            seen.append(self._text)
            return real(self)

        with monkeypatch.context() as patch:
            patch.setattr(layout._LineSource, "__iter__", every_line)
            best = fit(lib)(SENTENCE, (10**6, 10**9), 24, str(FONT))
        return best, seen

    assert same(program)[1]


def frame(lib, text=SENTENCE):
    root = importlib.import_module(lib)
    deck = root.Presentation()
    box = deck.slides.add_slide(deck.slide_layouts[6]).shapes.add_textbox(
        0, 0, 2_000_000, 600_000
    )
    box.text_frame.text = text
    return box.text_frame


@pytest.mark.parametrize(
    "helper", ["_best_fit_font_size", "_apply_fit", "_extents", "_set_font"]
)
def test_a_text_frame_helper_a_subclass_or_patch_replaces_is_used(monkeypatch, helper):
    def program(lib):
        cls = module(lib, "text.text").TextFrame
        seen = []
        real = cls.__dict__[helper]
        if helper == "_extents":
            replacement = property(
                lambda self: seen.append("extents") or (5_000_000, 5_000_000)
            )
        else:

            def replacement(self, *args):
                seen.append([a for a in args if isinstance(a, (int, str))])
                return real(self, *args)

        with monkeypatch.context() as patch:
            patch.setattr(cls, helper, replacement)
            text_frame = frame(lib)
            text_frame.fit_text(font_file=str(FONT))
        return seen, text_frame.paragraphs[0].runs[0].font.size

    assert same(program)[0]


def test_the_text_frame_helpers_called_directly():
    def program(lib):
        text_frame = frame(lib)
        extents = text_frame._extents
        size = text_frame._best_fit_font_size("Calibri", 18, True, False, str(FONT))
        text_frame._set_font("Arial", 11, False, True)
        first = text_frame.paragraphs[0].runs[0].font
        before = first.name, first.size, first.italic
        text_frame._apply_fit("Courier", size, True, False)
        after = first.name, first.size, first.bold, text_frame.word_wrap
        return tuple(extents), size, before, after, int(text_frame.auto_size)

    same(program)


def test_a_file_like_font_is_read_once_for_each_size():
    def program(lib):
        reads = []

        class Reader:
            def read(self):
                reads.append(1)
                return FONT.read_bytes()

        font = Reader()
        return [fit(lib)("a", BOX, 6, font) for _ in range(3)], len(reads)

    assert same(program) == ([6, 6, 6], 1)


def test_a_stream_read_once_has_nothing_for_the_next_size():
    def program(lib):
        with FONT.open("rb") as stream:
            return outcome(lambda: fit(lib)(SENTENCE, (10**6, 10**9), 30, stream))

    same(program)


def test_a_deleted_font_found_by_its_file_name_still_answers(tmp_path, monkeypatch):
    folder = "Library/Fonts" if sys.platform == "darwin" else "data/fonts"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("WINDIR", str(tmp_path / "data"))

    def program(lib):
        name = f"t30f-{uuid.uuid4().hex}.ttf"
        target = tmp_path / folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(FONT.read_bytes())
        best = partial(fit(lib), "a", BOX, 6, name)
        first = best()
        target.unlink()
        return first, outcome(best)

    assert same(program) == (6, 6)


def test_a_font_replaced_at_its_path_keeps_the_sizes_already_loaded(tmp_path):
    def program(lib):
        path = tmp_path / f"{lib}-{uuid.uuid4().hex}.ttf"
        path.write_bytes(FONT.read_bytes())
        best = partial(fit(lib), "MMMM", (800000, 10**9), 18, str(path))
        first = outcome(best)
        other = path.with_suffix(".new")
        other.write_bytes(CARLITO.read_bytes())
        other.replace(path)
        second = outcome(best)
        larger = outcome(partial(fit(lib), "MMMM", (800000, 10**9), 40, str(path)))
        return first, second, larger

    same(program)


def test_the_cache_is_the_dict_of_fonts_and_clearing_it_loads_again(tmp_path):
    def program(lib):
        layout = module(lib)
        path = str(tmp_path / f"{lib}.ttf")
        pathlib.Path(path).write_bytes(FONT.read_bytes())
        layout._Fonts.fonts.clear()
        fit(lib)("a", BOX, 6, path)
        keys = sorted(size for name, size in layout._Fonts.fonts if name == path)
        kept = layout._Fonts.font(path, 6) is layout._Fonts.font(path, 6)
        box = layout._Fonts.font(path, 20).getbbox("Ty")
        layout._Fonts.fonts.clear()
        pathlib.Path(path).unlink()
        return keys, kept, box, outcome(lambda: fit(lib)("a", BOX, 6, path))[0]

    same(program)


class Word(str):
    calls = 0

    def split(self, *args):
        if args:
            return super().split(*args)
        Word.calls += 1
        return ["a", "b"]


@pytest.mark.parametrize(
    "text",
    [
        lambda: Word("a" * 200),
        lambda: Splits(["aaaaaaaa bbbbbbbb"]),
        lambda: Splits(word for word in ["a", "b"]),
        lambda: Splits(["a", 1]),
        lambda: Splits([]),
        lambda: Splits(("a", "b")),
        lambda: "",
        lambda: "   ",
        lambda: "a\udcff b",
    ],
    ids=[
        "str subclass",
        "a word with a space",
        "a generator",
        "a number",
        "no words",
        "a tuple",
        "empty",
        "blank",
        "surrogate",
    ],
)
def test_the_split_of_a_text_object(text):
    def program(lib):
        Word.calls = 0
        value = text()
        got = outcome(lambda: fit(lib)(value, (1_500_000, 10**9), 18, str(FONT)))
        return got, Word.calls

    same(program)


class Splits:
    def __init__(self, words):
        self.words = words

    def split(self):
        return self.words


@pytest.mark.parametrize("limit", [None, 2, 0, 10**7])
def test_the_text_length_limit_is_pillows(monkeypatch, limit):
    monkeypatch.setattr(PIL.ImageFont, "MAX_STRING_LENGTH", limit)
    long = "x" * 1_000_001 if limit in (None, 10**7) else "abc"
    same(lambda lib: fit(lib)(long, (10**12, 10**12), 1, str(FONT)))


@pytest.mark.parametrize("size", [12.0, 12.25, 12.5, 12.75])
def test_fractional_font_helpers(size):
    def program(lib):
        layout = module(lib)
        path = str(FONT)
        layout._Fonts.fonts.clear()
        source = layout._LineSource("alpha beta")
        fitter = layout.TextFitter(source, BOX, path)
        font = layout._Fonts.font(path, size)
        return (
            layout._rendered_size("Ty", size, path),
            fitter._wrap_lines(source, size),
            font.getbbox("Ty"),
            font is layout._Fonts.font(path, size),
        )

    same(program)


def test_font_cache_shares_equal_numeric_keys_and_distinguishes_fractional_sizes():
    def program(lib):
        fonts = module(lib)._Fonts
        fonts.fonts.clear()
        path = str(FONT)
        whole = fonts.font(path, 12)
        fractional = fonts.font(path, 12.5)
        return (
            whole is fonts.font(path, 12.0),
            fractional is fonts.font(path, 12.5),
            whole is fractional,
            len(fonts.fonts),
        )

    assert same(program) == (True, True, False, 2)


def test_clearing_python_font_cache_during_path_churn(tmp_path):
    for lib in LIBS:
        fonts = module(lib)._Fonts
        fonts.fonts.clear()
        for n in range(256):
            path = tmp_path / f"{lib}-{n}.ttf"
            path.symlink_to(CARLITO)
            fonts.font(str(path), 12)
            fonts.fonts.clear()
            path.unlink()
        assert not fonts.fonts
