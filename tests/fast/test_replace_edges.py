"""`fast.replace_text` where the stored text and the report need care: matches that cancel out and
the carriage return, which XML stores as a character reference."""

from __future__ import annotations

import pathlib
import re
import subprocess

import pytest
from rusty_pptx import fast

from tests.fast import edit_fixtures, edit_reference, support
from tests.fast.edit_support import changed_between, compat_save, members

SLIDE = "ppt/slides/slide1.xml"
RUN_TEXT = re.compile(rb"<a:t>([^<]*)</a:t>")


def as_dict(report) -> dict:
    return {
        "replacements": report.replacements,
        "per_slide_counts": report.per_slide_counts,
        "addresses": report.addresses_touched,
    }


def stored(path: pathlib.Path) -> list[bytes]:
    return RUN_TEXT.findall(members(path.read_bytes())[SLIDE])


def edit(tmp_path, paragraphs, mapping, **options):
    src = edit_fixtures.build_text(tmp_path / "src.pptx", *paragraphs)
    dst = tmp_path / "out.pptx"
    report = fast.replace_text(src, dst, mapping, **options)
    return src, dst, report


def reference(src, mapping, **options):
    edited, expected = compat_save(
        src, lambda prs: edit_reference.replace_text(prs, mapping, **options)
    )
    return edited, expected


def test_matches_that_cancel_out_are_not_counted_or_addressed(tmp_path):
    mapping = {"a": "ab", "b": ""}
    src, dst, report = edit(tmp_path, ["ab", "a"], mapping)
    assert stored(dst) == [b"ab", b"ab"]
    assert report.replacements == 1
    assert report.per_slide_counts == (1,)
    assert [a[3] for a in report.addresses_touched] == [(0, 1)]
    _, expected = reference(src, mapping)
    assert as_dict(report) == expected


def test_a_deck_whose_matches_all_cancel_out_is_copied_exactly(tmp_path):
    src, dst, report = edit(tmp_path, ["ab", "ab"], {"a": "ab", "b": ""})
    assert report.replacements == 0 and report.per_slide_counts == (0,)
    assert report.addresses_touched == ()
    assert changed_between(src.read_bytes(), dst.read_bytes()) == []


def test_a_carriage_return_in_a_changed_run_is_escaped_like_the_setter(tmp_path):
    mapping = {"b": "c"}
    src, dst, report = edit(tmp_path, ["a\rb"], mapping)
    assert stored(dst) == [b"a_x000D_c"]
    edited, expected = reference(src, mapping)
    assert as_dict(report) == expected
    assert stored_of(edited) == stored(dst)
    pinned = pinned_setter(src, "a\rb", "a\rc")
    assert pinned == stored(dst)


def stored_of(data: bytes) -> list[bytes]:
    return RUN_TEXT.findall(members(data)[SLIDE])


def pinned_setter(src, old: str, new: str) -> list[bytes]:
    """What python-pptx 1.0.2 stores when the run that reads `old` is set to `new`."""
    code = (
        "import io, sys\n"
        "from pptx import Presentation\n"
        "prs = Presentation(sys.argv[1])\n"
        "run = prs.slides[0].shapes[0].text_frame.paragraphs[0].runs[0]\n"
        "assert run.text == sys.argv[2], repr(run.text)\n"
        "run.text = sys.argv[3]\n"
        "prs.save(sys.argv[4])\n"
    )
    out = pathlib.Path(str(src) + ".pinned")
    try:
        subprocess.run(
            [support.oracle_python(), "-I", "-c", code, str(src), old, new, str(out)],
            check=True,
            capture_output=True,
        )
        return stored_of(out.read_bytes())
    finally:
        out.unlink(missing_ok=True)


def test_a_carriage_return_that_matches_its_own_replacement_is_not_an_edit(tmp_path):
    src, dst, report = edit(tmp_path, ["x\ry"], {"\r": "\r"})
    assert report.replacements == 0
    assert changed_between(src.read_bytes(), dst.read_bytes()) == []
    assert stored(dst) == [b"x&#13;y"]


@pytest.mark.parametrize("scope", ["all", "slides"])
def test_a_carriage_return_the_edit_does_not_touch_stays_a_character_reference(
    scope, tmp_path
):
    _, dst, report = edit(tmp_path, ["a\rb", "tok"], {"tok": "T"}, scope=scope)
    assert report.replacements == 1
    assert stored(dst) == [b"a&#13;b", b"T"]
