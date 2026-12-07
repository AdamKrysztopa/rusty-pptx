"""`fast.replace_text` against the compatible save, the pinned python-pptx and its own contract."""

from __future__ import annotations

import io
import os
import pathlib
import subprocess
import sys
import zipfile

import pytest
from rusty_pptx import fast

from tests.fast import edit_fixtures, edit_reference, support
from tests.fast.edit_support import (
    changed_between,
    compat_save,
    members,
    names,
    paragraphs,
    strict_diffs,
    untouched_exactly,
)


@pytest.fixture(scope="module")
def deck(tmp_path_factory) -> pathlib.Path:
    return edit_fixtures.build(tmp_path_factory.mktemp("edit") / "edit.pptx")


@pytest.fixture(scope="module")
def crooked(tmp_path_factory) -> pathlib.Path:
    return edit_fixtures.build(
        tmp_path_factory.mktemp("crooked") / "crooked.pptx", reorder=True
    )


def run(src, tmp_path, mapping, **options):
    dst = tmp_path / "out.pptx"
    report = fast.replace_text(src, dst, mapping, **options)
    return report, dst


def as_dict(report) -> dict:
    return {
        "replacements": report.replacements,
        "per_slide_counts": report.per_slide_counts,
        "addresses": report.addresses_touched,
    }


CASES = {
    "plain": ({"tok": "X"}, {}),
    "slides": ({"tok": "X"}, {"scope": "slides"}),
    "notes": ({"tok": "X"}, {"scope": "notes"}),
    "across runs": ({"bc": "Z"}, {}),
    "across three runs": ({"cd to": "_"}, {}),
    "adjacent": ({"tok": "tok tok"}, {}),
    "competing": ({"b": "1", "ab": "2", "bc": "3"}, {}),
    "no cascade": ({"a": "b", "b": "a"}, {}),
    "deletion": ({"tok": ""}, {}),
    "identity": ({"tok": "tok"}, {}),
    "xml metacharacters": ({"tok": "<&>"}, {}),
    "control character": ({"tok": "a\x0bb\x01"}, {}),
    "newline": ({"tok": "a\nb"}, {}),
    "unicode": ({"𝄞": "g", "Straße": "Strasse"}, {}),
    "fold": ({"café": "KAFE", "straße": "x", "STRASSE": "y"}, {"match_case": False}),
    "regex anchor": ({r"^tok": "H", r"c(.)": r"<\1>"}, {"regex": True}),
    "regex word": ({r"\btok\b": "T"}, {"regex": True}),
    "regex fold": ({r"CAFÉ": "k"}, {"regex": True, "match_case": False}),
    "regex unicode offsets": ({r"𝄞 <&>": "1", r"(?<=𝄞 )<&>": "2"}, {"regex": True}),
    "empty mapping": ({}, {}),
    "no match": ({"nowhere at all": "x"}, {}),
}


SLIDE1, SLIDE2, SLIDE3 = (f"ppt/slides/slide{n}.xml" for n in (1, 2, 3))
NOTES1 = "ppt/notesSlides/notesSlide1.xml"
EVERYWHERE = (NOTES1, SLIDE1, SLIDE2, SLIDE3)

# Counted by hand from the deck: 15 `tok` in the first slide's paragraphs (a field's text is not
# a run), 2 in its notes, 2 in the second slide, 1 in the third.
EXPECTED = {
    "plain": (20, EVERYWHERE),
    "slides": (18, (SLIDE1, SLIDE2, SLIDE3)),
    "notes": (2, (NOTES1,)),
    "across runs": (1, (SLIDE1,)),
    "across three runs": (1, (SLIDE1,)),
    "adjacent": (20, EVERYWHERE),
    "competing": (1, (SLIDE1,)),
    "no cascade": (5, (SLIDE1,)),
    "deletion": (20, EVERYWHERE),
    "identity": (0, ()),
    "xml metacharacters": (20, EVERYWHERE),
    "control character": (20, EVERYWHERE),
    "newline": (20, EVERYWHERE),
    "unicode": (2, (SLIDE1,)),
    "fold": (4, (SLIDE1,)),
    "regex anchor": (13, (SLIDE1, SLIDE2)),
    "regex word": (20, EVERYWHERE),
    "regex fold": (2, (SLIDE1,)),
    "regex unicode offsets": (1, (SLIDE1,)),
    "empty mapping": (0, ()),
    "no match": (0, ()),
}


def test_every_case_has_an_expectation_of_its_own():
    assert EXPECTED.keys() == CASES.keys()


def agree(src, tmp_path, mapping, options):
    """The edit, the compatible edit and the strict comparison of the two, and the pinned
    python-pptx reopening the output. Returns what the edit reported, its output and its bytes."""
    source = src.read_bytes()
    report, dst = run(src, tmp_path, mapping, **options)
    fast_bytes = dst.read_bytes()
    control, _ = compat_save(src)
    edited, expected = compat_save(
        src, lambda prs: edit_reference.replace_text(prs, mapping, **options)
    )
    assert as_dict(report) == expected
    assert report.replacements == sum(report.per_slide_counts)
    diffs, changed = strict_diffs(fast_bytes, edited, control, source)
    assert [str(d) for d in diffs] == []
    assert sorted(changed_between(source, fast_bytes)) == sorted(changed)
    untouched_exactly(source, fast_bytes, changed)
    assert list(paragraphs(fast.parse(dst))) == list(paragraphs(fast.parse(edited)))
    support.differential(dst)
    return report, changed


@pytest.mark.parametrize("case", CASES)
def test_the_edit_agrees_with_the_compatible_save(case, deck, tmp_path):
    mapping, options = CASES[case]
    report, changed = agree(deck, tmp_path, mapping, options)
    replacements, members_changed = EXPECTED[case]
    assert report.replacements == replacements
    assert sorted(changed) == sorted(members_changed)


def planted_edit(deck, mapping):
    """The compatible save with one run's italics turned off in the first slide."""
    edited, _ = compat_save(deck, lambda prs: edit_reference.replace_text(prs, mapping))

    def plant(data: bytes) -> bytes:
        assert data.count(b' i="1"') >= 1
        return data.replace(b' i="1"', b' i="0"', 1)

    bent = {**members(edited), SLIDE1: plant(members(edited)[SLIDE1])}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, body in bent.items():
            z.writestr(name, body)
    return edited, out.getvalue()


def test_a_planted_formatting_difference_is_caught_by_the_strict_comparison(
    deck, tmp_path
):
    mapping = {"tok": "X"}
    source = deck.read_bytes()
    _, dst = run(deck, tmp_path, mapping)
    control, _ = compat_save(deck)
    edited, bent = planted_edit(deck, mapping)
    clean, _ = strict_diffs(dst.read_bytes(), edited, control, source)
    assert [str(d) for d in clean] == []
    planted, changed = strict_diffs(dst.read_bytes(), bent, control, source)
    assert SLIDE1 in changed
    assert planted != [], "strict_diffs dropped the planted formatting difference"
    assert any("slide1" in str(d) for d in planted), [str(d) for d in planted]


def test_the_pinned_python_pptx_opens_the_output(deck, tmp_path):
    for n, (mapping, options) in enumerate(
        (
            ({"tok": "X", "bc": "Z"}, {}),
            ({r"c(.)": r"<\1>"}, {"regex": True}),
        )
    ):
        dst = tmp_path / f"pinned{n}.pptx"
        fast.replace_text(deck, dst, mapping, **options)
        support.differential(dst)


def test_the_edit_changes_what_it_says_and_nothing_else(deck, tmp_path):
    report, dst = run(deck, tmp_path, {"bc": "X", "tok": "T"})
    texts = {(i, w): (t, r) for i, w, t, r in paragraphs(fast.parse(dst))}
    first = texts[(0, (0, 0))]
    assert first == ("aXd T ", ["aX", "d", " T "])
    assert texts[(0, (0, 1))][1] == ["link T", " tail"]
    assert texts[(0, ("notes", 0))][0] == "notes T one"
    layout = members(dst.read_bytes())["ppt/slideLayouts/slideLayout7.xml"]
    assert b"tok in the layout" in layout
    assert report.replacements == sum(report.per_slide_counts)
    assert len(report.addresses_touched) <= report.replacements


def test_the_first_runs_formatting_and_hyperlink_survive_a_cross_run_match(
    deck, tmp_path
):
    _, dst = run(deck, tmp_path, {"bc": "X", "k tok": "K!"})
    slide = fast.parse(dst).slides[0]
    runs = slide.shapes[0].text_frame.paragraphs[0].runs
    assert (runs[0].text, runs[0].bold, runs[0].italic) == ("aX", True, None)
    assert (runs[1].text, runs[1].bold, runs[1].italic) == ("d", None, True)
    link = slide.shapes[0].text_frame.paragraphs[1].runs[0]
    assert link.hyperlink == "https://example.com/tok"


def test_breaks_and_fields_end_a_matchable_segment(deck, tmp_path):
    _, dst = run(deck, tmp_path, {"tok": "X", "to": "T"}, scope="slides")
    texts = {(i, w): (t, r) for i, w, t, r in paragraphs(fast.parse(dst))}
    broken = texts[(0, (0, 2))]
    assert broken[1][0] == "T"
    field = texts[(0, (0, 3))]
    assert "tok" in field[0] and "X" in field[0]


def test_addresses_name_the_stored_part_and_the_notes_part(deck, tmp_path):
    report, _ = run(deck, tmp_path, {"tok": "X"})
    slide_ids = {a[1] for a in report.addresses_touched}
    assert slide_ids <= {256, 257, 258}
    parts = {a[2] for a in report.addresses_touched}
    assert "/ppt/slides/slide1.xml" in parts
    assert any(p.startswith("/ppt/notesSlides/") for p in parts)
    assert not any("slideLayout" in p for p in parts)
    for a in report.addresses_touched:
        assert isinstance(a, tuple) and isinstance(a[3], tuple)


def test_a_reordered_slide_list_keeps_the_stored_names_and_agrees_with_the_compatible_save(
    crooked, tmp_path
):
    source = crooked.read_bytes()
    report, changed = agree(crooked, tmp_path, {"tok": "X"}, {})
    out = (tmp_path / "out.pptx").read_bytes()
    assert names(out)[: len(names(source))] == names(source)
    assert sorted(changed) == sorted(EVERYWHERE)
    listed = fast.parse(crooked).slides
    assert [s.partname for s in listed][-1] == "/ppt/slides/slide1.xml"
    assert [a[0] for a in report.addresses_touched] == sorted(
        a[0] for a in report.addresses_touched
    )
    assert report.per_slide_counts == (2, 1, 17)
    last = [a for a in report.addresses_touched if a[0] == len(listed) - 1]
    assert last and all(
        a[2] in ("/ppt/slides/slide1.xml",) or "notesSlide" in a[2] for a in last
    )


def test_the_pinned_python_pptx_reopens_an_edited_corpus_deck(tmp_path):
    src = support.REPO / "bench" / "fixtures" / "deck10.pptx"
    report, _ = agree(src, tmp_path, {"budget": "forecast"}, {})
    assert report.replacements > 0


def test_a_notes_slide_without_a_body_is_left_alone(deck, tmp_path):
    report, _ = run(deck, tmp_path, {"tok": "X"}, scope="notes")
    assert report.per_slide_counts == (2, 0, 0)
    assert {a[2] for a in report.addresses_touched} == {
        "/ppt/notesSlides/notesSlide1.xml"
    }


# ---------------------------------------------------------------------------- inputs and outputs


def test_every_supported_source_type_gives_the_same_edit(deck, tmp_path):
    data = deck.read_bytes()
    results = []
    sources = {
        "str": str(deck),
        "path": deck,
        "bytes": data,
        "bytearray": bytearray(data),
        "memoryview": memoryview(data),
    }
    for src in sources.values():
        report, dst = run(src, tmp_path, {"tok": "X"})
        results.append((as_dict(report), dst.read_bytes()))
        dst.unlink()
    with open(deck, "rb") as handle:
        report, dst = run(handle, tmp_path, {"tok": "X"})
        results.append((as_dict(report), dst.read_bytes()))
    assert all(r == results[0] for r in results)


def test_a_non_contiguous_memoryview_is_a_type_error(deck, tmp_path):
    view = memoryview(deck.read_bytes())[::2]
    with pytest.raises(TypeError):
        fast.replace_text(view, tmp_path / "o.pptx", {"a": "b"})


def test_an_existing_destination_is_never_replaced(deck, tmp_path):
    existing = tmp_path / "there.pptx"
    existing.write_bytes(b"keep me")
    with pytest.raises(FileExistsError):
        fast.replace_text(deck, existing, {"tok": "X"})
    assert existing.read_bytes() == b"keep me"
    before = deck.read_bytes()
    with pytest.raises(FileExistsError):
        fast.replace_text(deck, deck, {"tok": "X"})
    link = tmp_path / "alias.pptx"
    os.symlink(deck, link)
    with pytest.raises(FileExistsError):
        fast.replace_text(deck, link, {"tok": "X"})
    assert deck.read_bytes() == before


def test_a_write_that_fails_leaves_no_output(deck, tmp_path):
    code = (
        "import resource, signal, sys\n"
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (2000, 2000))\n"
        "from rusty_pptx import fast\n"
        "try:\n"
        "    fast.replace_text(sys.argv[1], sys.argv[2], {'tok': 'X'})\n"
        "except OSError as e:\n"
        "    print('OSError', e.errno)\n"
        "else:\n"
        "    print('no error')\n"
    )
    dst = tmp_path / "limited.pptx"
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(deck), str(dst)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.stdout.startswith("OSError"), done.stdout + done.stderr
    assert not dst.exists()


def test_a_missing_source_and_a_directory_keep_their_os_errors(tmp_path):
    with pytest.raises(FileNotFoundError) as info:
        fast.replace_text(tmp_path / "gone.pptx", tmp_path / "o.pptx", {"a": "b"})
    assert "gone.pptx" in str(info.value)
    with pytest.raises(IsADirectoryError):
        fast.replace_text(tmp_path, tmp_path / "o.pptx", {"a": "b"})
    assert not (tmp_path / "o.pptx").exists()


def test_a_missing_destination_directory_is_a_file_not_found(deck, tmp_path):
    with pytest.raises(FileNotFoundError):
        fast.replace_text(deck, tmp_path / "no" / "o.pptx", {"tok": "X"})


def test_data_that_is_not_a_presentation_is_a_parse_error_and_writes_nothing(tmp_path):
    out = tmp_path / "o.pptx"
    with pytest.raises(fast.ParseError):
        fast.replace_text(b"not a zip", out, {"a": "b"})
    with pytest.raises(fast.ParseError):
        fast.replace_text(b"", out, {"a": "b"})
    assert not out.exists()


def test_a_package_that_is_not_a_presentation_is_a_parse_error(deck, tmp_path):
    data = deck.read_bytes()
    broken = edit_fixtures.rewrite(
        data,
        {
            "[Content_Types].xml": lambda d: d.replace(
                b"presentationml.presentation.main+xml",
                b"wordprocessingml.document.main+xml",
            )
        },
    )
    out = tmp_path / "o.pptx"
    with pytest.raises(fast.ParseError):
        fast.replace_text(broken, out, {"tok": "X"})
    assert not out.exists()


def test_a_selected_part_that_is_missing_is_a_parse_error_before_anything_is_written(
    deck, tmp_path
):
    out = tmp_path / "o.pptx"
    src = io.BytesIO()
    with zipfile.ZipFile(deck) as z, zipfile.ZipFile(src, "w") as w:
        for info in z.infolist():
            if info.filename != "ppt/slides/slide2.xml":
                w.writestr(info, z.read(info))
    with pytest.raises(fast.ParseError):
        fast.replace_text(src.getvalue(), out, {"tok": "X"})
    assert not out.exists()


# ---------------------------------------------------------------------------- arguments


@pytest.mark.parametrize(
    ("mapping", "options", "error"),
    [
        ({"a": 1}, {}, TypeError),
        ({1: "a"}, {}, TypeError),
        ({b"a": "b"}, {}, TypeError),
        ([("a", "b")], {}, TypeError),
        ("ab", {}, TypeError),
        (None, {}, TypeError),
        ({"": "x"}, {}, ValueError),
        ({"a": "b"}, {"scope": "everything"}, ValueError),
        ({"a": "b"}, {"scope": 3}, TypeError),
        ({"a": "b"}, {"regex": "yes"}, TypeError),
        ({"a": "b"}, {"match_case": 1}, TypeError),
        ({"(": "b"}, {"regex": True}, ValueError),
        ({"a\ud800": "b"}, {}, ValueError),
        ({"a": "b\ud800"}, {}, ValueError),
    ],
)
def test_bad_arguments_fail_before_anything_is_written(
    mapping, options, error, deck, tmp_path
):
    out = tmp_path / "o.pptx"
    with pytest.raises(error):
        fast.replace_text(deck, out, mapping, **options)
    assert not out.exists()


@pytest.mark.parametrize("dst", [b"o.pptx", 3, None, ["o.pptx"]])
def test_a_destination_that_is_not_a_path_is_a_type_error(dst, deck):
    with pytest.raises(TypeError):
        fast.replace_text(deck, dst, {"a": "b"})


def test_the_arguments_are_checked_before_the_source_is_read(tmp_path):
    class Stream:
        reads = 0

        def read(self, n=-1):
            Stream.reads += 1
            return b""

    with pytest.raises(ValueError):
        fast.replace_text(Stream(), tmp_path / "o.pptx", {"": "x"})
    with pytest.raises(ValueError):
        fast.replace_text(Stream(), tmp_path / "o.pptx", {"(": "x"}, regex=True)
    assert Stream.reads == 0


def test_a_zero_width_match_is_a_value_error_only_when_a_pattern_finds_one(
    deck, tmp_path
):
    out = tmp_path / "o.pptx"
    with pytest.raises(ValueError):
        fast.replace_text(deck, out, {r"x*": "y"}, regex=True)
    assert not out.exists()
    with pytest.raises(ValueError):
        fast.replace_text(deck, out, {r"$": "y"}, regex=True)
    report, _ = run(deck, tmp_path, {r"(?<=ZZZ)": "y", "tok": "Q"}, regex=True)
    assert report.replacements > 0


def test_the_mapping_is_read_once_in_order(deck, tmp_path):
    class Once(dict):
        calls = 0

        def items(self):
            Once.calls += 1
            return super().items()

    report, _ = run(deck, tmp_path, Once({"tok": "X"}))
    assert Once.calls == 1
    assert report.replacements > 0


def test_a_mapping_that_changes_while_it_is_read_cannot_change_the_edit(deck, tmp_path):
    class Sneaky(dict):
        mutated = False

        def items(self):
            def stream():
                yield "tok", "X"
                self["tok"] = "CHANGED"
                Sneaky.mutated = True
                yield "never matches", "Z"

            return stream()

    mapping = Sneaky({"tok": "X"})
    report, dst = run(deck, tmp_path, mapping)
    assert Sneaky.mutated and mapping["tok"] == "CHANGED"
    assert report.replacements == 20
    text = members(dst.read_bytes())[SLIDE1]
    assert b"CHANGED" not in text and b"<a:t>link X</a:t>" in text


def test_the_report_is_frozen_final_and_prints_its_counts(deck, tmp_path):
    report, _ = run(deck, tmp_path, {"tok": "X"})
    assert type(report) is fast.ReplaceReport
    assert repr(report).startswith("<rusty_pptx.fast.ReplaceReport")
    for field in ("replacements", "per_slide_counts", "addresses_touched"):
        with pytest.raises(AttributeError):
            setattr(report, field, None)
    with pytest.raises(TypeError):
        fast.ReplaceReport()
    with pytest.raises(TypeError):
        type("Sub", (fast.ReplaceReport,), {})
    assert isinstance(report.replacements, int)
    assert all(isinstance(n, int) for n in report.per_slide_counts)
    assert len(report.per_slide_counts) == len(fast.parse(deck).slides)


def test_the_timed_entry_shares_the_implementation(deck, tmp_path):
    from rusty_pptx import _native

    dst = tmp_path / "t.pptx"
    report, phases = _native._fast_replace_text_timed(deck, dst, {"tok": "X"})
    other, _ = run(deck, tmp_path, {"tok": "X"})
    assert as_dict(report) == as_dict(other)
    assert len(phases) == 3 and all(isinstance(p, int) and p >= 0 for p in phases)
    assert dst.read_bytes() == (tmp_path / "out.pptx").read_bytes()


def test_the_edit_is_repeatable_byte_for_byte(deck, tmp_path):
    first = run(deck, tmp_path, {"tok": "X"})[1].read_bytes()
    (tmp_path / "out.pptx").unlink()
    second = run(deck, tmp_path, {"tok": "X"})[1].read_bytes()
    assert first == second


def test_a_copy_without_a_match_keeps_every_member_exactly(deck, tmp_path):
    _, dst = run(deck, tmp_path, {"nowhere at all": "x"})
    assert changed_between(deck.read_bytes(), dst.read_bytes()) == []
    assert names(deck.read_bytes()) == names(dst.read_bytes())


def padded(data: bytes, extra: int) -> bytes:
    """`data` with `extra` empty members after its own, so that indexing the archive takes time."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as dst,
    ):
        for info in src.infolist():
            dst.writestr(info, src.read(info))
        for n in range(extra):
            dst.writestr(f"ppt/extra/{n}.bin", b"")
    return out.getvalue()


def test_the_open_phase_includes_opening_the_archive(deck, tmp_path):
    from rusty_pptx import _native

    small = deck
    large = tmp_path / "large.pptx"
    large.write_bytes(padded(deck.read_bytes(), 100_000))

    def open_ns(src) -> int:
        best = []
        for n in range(5):
            dst = tmp_path / f"timed{n}.pptx"
            _, phases = _native._fast_replace_text_timed(src, dst, {"nowhere": "x"})
            dst.unlink()
            best.append(phases[0])
        return min(best)

    opening_large = open_ns(large)
    assert opening_large > 1_000_000
    assert opening_large > 20 * open_ns(small)
