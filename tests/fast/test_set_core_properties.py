"""`fast.set_core_properties` against the compatible setters and its own contract."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import subprocess
import zipfile

import pytest
from rusty_pptx import fast

from tests.fast import edit_fixtures, support
from tests.fast.edit_support import (
    changed_between,
    compat_save,
    members,
    names,
    strict_diffs,
    untouched_exactly,
)

CORE = "docProps/core.xml"
TEXT = (
    "title",
    "subject",
    "author",
    "keywords",
    "comments",
    "category",
    "last_modified_by",
    "content_status",
    "identifier",
    "language",
    "version",
)


@pytest.fixture(scope="module")
def deck(tmp_path_factory) -> pathlib.Path:
    return edit_fixtures.build(tmp_path_factory.mktemp("props") / "props.pptx")


@pytest.fixture(scope="module")
def bare(deck, tmp_path_factory) -> pathlib.Path:
    """The deck without core properties: no part, no relationship, no override."""
    out = tmp_path_factory.mktemp("bare") / "bare.pptx"
    with (
        zipfile.ZipFile(deck) as z,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as w,
    ):
        for info in z.infolist():
            body = z.read(info)
            if info.filename == CORE:
                continue
            if info.filename == "_rels/.rels":
                text = body.decode()
                import re

                text = re.sub(r"<Relationship [^>]*core-properties[^>]*/>", "", text)
                assert "core-properties" not in text
                body = text.encode()
            if info.filename == "[Content_Types].xml":
                import re

                text = re.sub(
                    r'<Override PartName="/docProps/core.xml"[^>]*/>', "", body.decode()
                )
                assert "docProps/core.xml" not in text
                body = text.encode()
            w.writestr(info, body)
    return out


def core_of(path):
    return fast.parse(path).core_properties


def edit(src, tmp_path, **props):
    dst = tmp_path / "out.pptx"
    assert fast.set_core_properties(src, dst, **props) is None
    return dst


def test_text_properties_set_and_the_rest_keep_their_values(deck, tmp_path):
    before = core_of(deck)
    dst = edit(deck, tmp_path, title="T Ω", author=7, keywords="a, b")
    after = core_of(dst)
    assert (after.title, after.author, after.keywords) == ("T Ω", "7", "a, b")
    for field in TEXT:
        if field not in ("title", "author", "keywords"):
            assert getattr(after, field) == getattr(before, field)
    assert after.revision == before.revision
    assert after.created == before.created
    assert changed_between(deck.read_bytes(), dst.read_bytes()) == [CORE]


@pytest.mark.parametrize("field", TEXT)
def test_every_text_key_is_written(field, deck, tmp_path):
    dst = edit(deck, tmp_path, **{field: f"{field} value"})
    assert getattr(core_of(dst), field) == f"{field} value"


def test_dates_and_revision(deck, tmp_path):
    naive = dt.datetime(2031, 2, 3, 4, 5, 6, 789)
    aware = dt.datetime(2032, 3, 4, 5, 6, 7, tzinfo=dt.timezone(dt.timedelta(hours=5)))
    dst = edit(
        deck,
        tmp_path,
        created=naive,
        modified=aware,
        last_printed=naive,
        revision=2**70,
    )
    core = core_of(dst)
    assert core.created == dt.datetime(2031, 2, 3, 4, 5, 6)
    assert core.modified == dt.datetime(2032, 3, 4, 5, 6, 7)
    assert core.last_printed == dt.datetime(2031, 2, 3, 4, 5, 6)
    xml = members(dst.read_bytes())[CORE]
    assert b'xsi:type="dcterms:W3CDTF"' in xml
    assert_revision(dst, 2**70)


def revision_xml(path) -> bytes:
    found = re.findall(
        rb"<cp:revision>([^<]*)</cp:revision>", members(path.read_bytes())[CORE]
    )
    assert len(found) == 1
    return found[0]


def pinned_revision(path) -> int:
    code = (
        "import sys\nfrom pptx import Presentation\n"
        "print(Presentation(sys.argv[1]).core_properties.revision)\n"
    )
    done = subprocess.run(
        [support.oracle_python(), "-I", "-c", code, str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return int(done.stdout)


def assert_revision(path, value: int) -> None:
    """The exact digits are stored, and both readers give the value back."""
    assert revision_xml(path) == str(value).encode()
    assert core_of(path).revision == value
    assert pinned_revision(path) == value


def test_the_revision_check_rejects_a_truncated_value(deck, tmp_path):
    dst = edit(deck, tmp_path, revision=2**70)
    xml = members(dst.read_bytes())[CORE]
    cut = tmp_path / "cut.pptx"
    cut.write_bytes(
        edit_fixtures.rewrite(
            dst.read_bytes(),
            {CORE: lambda d: d.replace(str(2**70).encode(), str(2**63).encode())},
        )
    )
    assert str(2**70).encode() in xml
    with pytest.raises(AssertionError):
        assert_revision(cut, 2**70)


def test_the_255_character_boundary(deck, tmp_path):
    dst = edit(deck, tmp_path, title="x" * 255)
    assert core_of(dst).title == "x" * 255
    out = tmp_path / "o.pptx"
    with pytest.raises(ValueError):
        fast.set_core_properties(deck, out, title="x" * 256)
    assert not out.exists()


@pytest.mark.parametrize(
    ("props", "error"),
    [
        ({"colour": "red"}, TypeError),
        ({"revision": True}, TypeError),
        ({"revision": 1.5}, TypeError),
        ({"revision": "3"}, TypeError),
        ({"revision": 0}, ValueError),
        ({"revision": -4}, ValueError),
        ({"created": "2020-01-01"}, TypeError),
        ({"modified": dt.date(2020, 1, 1)}, TypeError),
        ({"title": "ok", "colour": 1}, TypeError),
        ({"title": "a\x01b"}, ValueError),
        ({"author": "\x00"}, ValueError),
        ({"keywords": "tab\tkeeps\x0bnot"}, ValueError),
        ({"comments": "a\ufffeb"}, ValueError),
        ({"subject": "x" * 256 + "\x01"}, ValueError),
        ({"title": "ok", "language": "\x1f"}, ValueError),
    ],
)
def test_bad_properties_fail_before_the_source_is_opened(props, error, deck, tmp_path):
    out = tmp_path / "o.pptx"
    with pytest.raises(error):
        fast.set_core_properties(deck, out, **props)
    assert not out.exists()
    with pytest.raises(error):
        fast.set_core_properties(tmp_path / "missing.pptx", out, **props)


def test_empty_properties_make_an_exact_copy(deck, tmp_path):
    dst = edit(deck, tmp_path)
    assert changed_between(deck.read_bytes(), dst.read_bytes()) == []
    assert names(deck.read_bytes()) == names(dst.read_bytes())


def test_a_value_that_changes_nothing_takes_the_copy_path(deck, tmp_path):
    first = tmp_path / "first"
    first.mkdir()
    titled = edit(deck, first, title="Keep", revision=4)
    again = edit(titled, tmp_path, title="Keep", revision=4)
    assert changed_between(titled.read_bytes(), again.read_bytes()) == []
    assert changed_between(deck.read_bytes(), titled.read_bytes()) == [CORE]


def test_the_edit_agrees_with_the_compatible_setters(deck, tmp_path):
    source = deck.read_bytes()
    stamp = dt.datetime(2030, 5, 6, 7, 8, 9)
    props = {"title": "New", "author": "Ann", "revision": 9, "modified": stamp}
    dst = edit(deck, tmp_path, **props)

    def compat(prs):
        for key, value in props.items():
            setattr(prs.core_properties, key, value)

    control, _ = compat_save(deck)
    edited, _ = compat_save(deck, compat)
    diffs, changed = strict_diffs(dst.read_bytes(), edited, control, source)
    assert [str(d) for d in diffs] == []
    assert changed == [CORE]
    untouched_exactly(source, dst.read_bytes(), changed)
    support.differential(dst)


def test_a_missing_part_is_created_with_the_compatible_defaults(bare, tmp_path):
    source = bare.read_bytes()
    assert fast.parse(bare).core_properties is None
    stamp = dt.datetime(2030, 1, 2, 3, 4, 5)
    props = {"author": "Ann", "modified": stamp}
    dst = edit(bare, tmp_path, **props)
    out = dst.read_bytes()
    core = core_of(dst)
    assert (core.title, core.last_modified_by, core.revision) == (
        "PowerPoint Presentation",
        "python-pptx",
        1,
    )
    assert (core.author, core.modified) == ("Ann", stamp)
    assert names(out)[: len(names(source))] == names(source)
    assert names(out)[-1] == CORE
    assert sorted(changed_between(source, out)) == sorted(
        [CORE, "[Content_Types].xml", "_rels/.rels"]
    )

    def compat(prs):
        for key, value in props.items():
            setattr(prs.core_properties, key, value)

    control, _ = compat_save(bare)
    edited, _ = compat_save(bare, compat)
    diffs, changed = strict_diffs(out, edited, control, source)
    assert [str(d) for d in diffs] == []
    assert CORE in changed
    support.differential(dst)


def test_a_created_part_without_explicit_modified_is_stamped_now(bare, tmp_path):
    before = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)
    core = core_of(edit(bare, tmp_path, author="Ann"))
    after = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    assert (
        before - dt.timedelta(seconds=1)
        <= core.modified
        <= after + dt.timedelta(seconds=1)
    )


def test_empty_properties_do_not_create_a_part(bare, tmp_path):
    dst = edit(bare, tmp_path)
    assert fast.parse(dst).core_properties is None
    assert changed_between(bare.read_bytes(), dst.read_bytes()) == []


def test_a_nonstandard_internal_target_is_edited_in_place(deck, tmp_path):
    moved = tmp_path / "moved.pptx"
    with (
        zipfile.ZipFile(deck) as z,
        zipfile.ZipFile(moved, "w", zipfile.ZIP_DEFLATED) as w,
    ):
        for info in z.infolist():
            body = z.read(info)
            if info.filename == CORE:
                info.filename = "docProps/custom-core.xml"
            if info.filename in ("_rels/.rels", "[Content_Types].xml"):
                body = body.replace(b"docProps/core.xml", b"docProps/custom-core.xml")
            w.writestr(info, body)
    dst = edit(moved, tmp_path, title="Moved")
    assert core_of(dst).title == "Moved"
    assert changed_between(moved.read_bytes(), dst.read_bytes()) == [
        "docProps/custom-core.xml"
    ]


def test_an_unreferenced_part_in_the_way_of_a_new_one_is_a_parse_error(bare, tmp_path):
    clash = tmp_path / "clash.pptx"
    with zipfile.ZipFile(bare) as z, zipfile.ZipFile(clash, "w") as w:
        for info in z.infolist():
            w.writestr(info, z.read(info))
        w.writestr(CORE, b"<x/>")
    out = tmp_path / "o.pptx"
    with pytest.raises(fast.ParseError):
        fast.set_core_properties(clash, out, title="x")
    assert not out.exists()


@pytest.mark.parametrize("kind", ["external", "dangling", "duplicate"])
def test_a_core_relationship_that_is_not_one_part_is_refused(kind, deck, tmp_path):
    rel = (
        '<Relationship Id="rId99" Type="http://schemas.openxmlformats.org/package/2006/'
        'relationships/metadata/core-properties" Target="{}"{}/>'
    )
    extra = {
        "external": rel.format("http://example.com/core.xml", ' TargetMode="External"'),
        "dangling": rel.format("docProps/gone.xml", ""),
        "duplicate": rel.format("docProps/core.xml", ""),
    }[kind]
    bad = tmp_path / "bad.pptx"
    with zipfile.ZipFile(deck) as z, zipfile.ZipFile(bad, "w") as w:
        for info in z.infolist():
            body = z.read(info)
            if info.filename == "_rels/.rels":
                body = body.replace(
                    b"</Relationships>", extra.encode() + b"</Relationships>"
                )
            w.writestr(info, body)
    out = tmp_path / "o.pptx"
    with pytest.raises(fast.ParseError):
        fast.set_core_properties(bad, out, title="x")
    assert not out.exists()


def test_inputs_and_destinations_follow_replace_text(deck, tmp_path):
    data = deck.read_bytes()
    with open(deck, "rb") as handle:
        for n, src in enumerate(
            (str(deck), deck, data, bytearray(data), memoryview(data), handle)
        ):
            dst = tmp_path / f"o{n}.pptx"
            fast.set_core_properties(src, dst, title="Same")
            assert core_of(dst).title == "Same"
    with pytest.raises(FileExistsError):
        fast.set_core_properties(deck, deck, title="x")
    with pytest.raises(FileExistsError):
        fast.set_core_properties(deck, tmp_path / "o0.pptx", title="x")
    with pytest.raises(fast.ParseError):
        fast.set_core_properties(b"junk", tmp_path / "junk.pptx", title="x")
    assert not (tmp_path / "junk.pptx").exists()
    with pytest.raises(FileNotFoundError):
        fast.set_core_properties(tmp_path / "gone.pptx", tmp_path / "g.pptx", title="x")


def test_the_edit_is_repeatable_byte_for_byte(deck, tmp_path):
    first = edit(deck, tmp_path, title="Same", revision=3).read_bytes()
    (tmp_path / "out.pptx").unlink()
    assert edit(deck, tmp_path, title="Same", revision=3).read_bytes() == first


@pytest.mark.parametrize("value", ["a\x01b", "\x00", "a\ufffeb", "x" * 256 + "\x01"])
def test_invalid_text_raises_the_pinned_setters_value_error(value, deck, tmp_path):
    code = (
        "import json, sys\nfrom pptx import Presentation\n"
        "core = Presentation(sys.argv[1]).core_properties\n"
        "try:\n    core.title = json.loads(sys.stdin.read())\n"
        "except Exception as e:\n    print(type(e).__name__); print(e)\n"
    )
    done = subprocess.run(
        [support.oracle_python(), "-I", "-c", code, str(deck)],
        input=json.dumps(value),
        check=True,
        capture_output=True,
        text=True,
    )
    kind, _, message = done.stdout.partition("\n")
    assert kind == "ValueError"
    out = tmp_path / "o.pptx"
    with pytest.raises(ValueError) as info:
        fast.set_core_properties(tmp_path / "missing.pptx", out, title=value)
    assert str(info.value) == message.rstrip("\n")
    assert not out.exists()


def test_valid_text_with_a_tab_and_a_line_feed_is_stored(deck, tmp_path):
    dst = edit(deck, tmp_path, title="a\tb\nc")
    assert core_of(dst).title == "a\tb\nc"
