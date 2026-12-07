"""`_native._fast_zip_rewrite`: the ZIP passthrough writer through its private entry point."""

from __future__ import annotations

import errno
import io
import os
import sys
import warnings
import zipfile
import zlib

import pytest

from tests import fp8_support as s

MINIMAL = s.UPSTREAM / "minimal.pptx"


def repack(src, dst, *, compression, **options):
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", compression) as zout:
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info), **options)
    return dst


class Unseekable(io.RawIOBase):
    """A sink with only `write`: `zipfile` then puts a data descriptor after each member."""

    def __init__(self, out):
        self.out = out

    def writable(self):
        return True

    def write(self, data):
        return self.out.write(data)


def descriptor_copy(src, dst):
    with (
        open(dst, "wb") as out,
        zipfile.ZipFile(src) as zin,
        zipfile.ZipFile(Unseekable(out), "w", zipfile.ZIP_DEFLATED) as zout,
    ):
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info))
    with zipfile.ZipFile(dst) as z:
        assert all(i.flag_bits & 8 for i in z.infolist()), "the fixture has descriptors"
    return dst


def forced_zip64_copy(src, dst):
    with (
        zipfile.ZipFile(src) as zin,
        zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout,
    ):
        for info in zin.infolist():
            with zout.open(info.filename, "w", force_zip64=True) as member:
                member.write(zin.read(info))
    return dst


def assert_valid_output(path):
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        for info in z.infolist():
            assert info.date_time == s.FIXED_DATE, info.filename
            assert not info.flag_bits & 8, info.filename
            assert info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)


def test_a_noop_rewrite_copies_every_member_payload_as_it_is(tmp_path):
    dst = tmp_path / "out.pptx"
    timings = s.rewrite(s.DECK300, dst)
    assert len(timings) == 3 and all(isinstance(t, int) and t > 0 for t in timings)
    assert s.names(dst) == s.names(s.DECK300)
    assert s.raw_members(dst) == s.raw_members(s.DECK300)
    assert_valid_output(dst)


def test_the_output_is_repeatable(tmp_path):
    for title in (None, s.TITLE):
        a, b = (
            tmp_path / f"a-{title is None}.pptx",
            tmp_path / f"b-{title is None}.pptx",
        )
        s.rewrite(s.DECK300, a, core_title=title)
        s.rewrite(s.DECK300, b, core_title=title)
        assert a.read_bytes() == b.read_bytes()


def test_a_title_edit_replaces_only_core_xml_in_its_slot(tmp_path):
    dst = tmp_path / "out.pptx"
    s.rewrite(s.DECK300, dst, core_title=s.TITLE)
    assert s.names(dst) == s.names(s.DECK300)
    before, after = s.raw_members(s.DECK300), s.raw_members(dst)
    assert [k for k in before if before[k] != after[k]] == [s.CORE]
    method, crc, size, csize, _ = after[s.CORE]
    assert method == zipfile.ZIP_DEFLATED
    assert csize < size
    changed = s.member_bytes(dst)[s.CORE]
    assert crc == zlib.crc32(changed)
    assert size == len(changed)
    assert_valid_output(dst)


def source_deck(source, request):
    if source == "deck300":
        return s.DECK300
    if source == "dml-fill":
        return s.UPSTREAM / "dml-fill.pptx"
    return request.getfixturevalue("picture_deck")


@pytest.mark.parametrize("source", ["deck300", "picture", "dml-fill"])
def test_a_title_edit_equals_a_compatible_save_member_for_member(
    tmp_path, source, request
):
    original = source_deck(source, request)
    src = s.normalised(original, tmp_path)
    fast, compat, oracle = (
        tmp_path / f"{n}.pptx" for n in ("fast", "compat", "oracle")
    )
    s.rewrite(src, fast, core_title=s.TITLE)
    s.compatible_save(src, compat, s.TITLE)
    s.run_oracle_save(src, oracle, s.TITLE)
    assert s.member_bytes(fast) == s.member_bytes(compat) == s.member_bytes(oracle)
    assert s.names(fast) == s.names(src)


@pytest.mark.parametrize("source", ["deck300", "picture", "dml-fill"])
def test_a_noop_rewrite_equals_independent_noop_saves_of_both_libraries(
    tmp_path, source, request
):
    original = source_deck(source, request)
    src = s.normalised(original, tmp_path)
    fast, compat, oracle, oracle_original = (
        tmp_path / f"{n}.pptx" for n in ("fast", "compat", "oracle", "original")
    )
    s.rewrite(src, fast)
    s.compatible_save(src, compat, None)
    s.run_oracle_save(src, oracle, None)
    s.run_oracle_save(original, oracle_original, None)
    members = s.member_bytes(src)
    assert s.member_bytes(fast) == members
    assert s.member_bytes(compat) == members
    assert s.member_bytes(oracle) == members
    assert s.member_bytes(oracle_original) == members, "normalising changed the deck"


@pytest.fixture(scope="module")
def picture_deck(tmp_path_factory):
    """A deck python-pptx itself writes, with a picture, so that its members are not all XML."""
    import subprocess

    path = tmp_path_factory.mktemp("fp8") / "deck.pptx"
    code = (
        "import sys; from pptx import Presentation; from pptx.util import Inches; "
        "p = Presentation(); s = p.slides.add_slide(p.slide_layouts[5]); "
        "s.shapes.title.text = 'T'; "
        "s.shapes.add_picture(sys.argv[2], Inches(1), Inches(1)); p.save(sys.argv[1])"
    )
    image = s.REPO / "bench" / "fixtures" / "img1.png"
    subprocess.run(
        [str(s.oracle_envs.venv_python(s.oracle_envs.ORACLE_VENV)), "-I", "-c", code]
        + [str(path), str(image)],
        check=True,
    )
    return path


def test_the_title_survives_a_reopen_in_both_libraries(tmp_path):
    import rusty_pptx

    dst = tmp_path / "out.pptx"
    s.rewrite(s.DECK300, dst, core_title=s.TITLE)
    assert rusty_pptx.Presentation(str(dst)).core_properties.title == s.TITLE
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import sys; from pptx import Presentation; "
        "print(Presentation(sys.argv[1]).core_properties.title)",
        encoding="utf-8",
    )
    import subprocess

    done = subprocess.run(
        [
            str(s.oracle_envs.venv_python(s.oracle_envs.ORACLE_VENV)),
            "-I",
            str(probe),
            str(dst),
        ],
        capture_output=True,
        check=True,
    )
    assert done.stdout.decode("utf-8").rstrip("\n") == s.TITLE


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(
            lambda src, dst: repack(src, dst, compression=zipfile.ZIP_STORED),
            id="stored",
        ),
        pytest.param(
            lambda src, dst: repack(
                src, dst, compression=zipfile.ZIP_DEFLATED, compresslevel=1
            ),
            id="level1",
        ),
        pytest.param(descriptor_copy, id="descriptor"),
        pytest.param(forced_zip64_copy, id="forced-zip64"),
    ],
)
def test_repacked_inputs_keep_every_member_and_open_in_both_libraries(
    tmp_path, make, request
):
    make_id = request.node.callspec.id
    import rusty_pptx

    src = make(MINIMAL, tmp_path / "src.pptx")
    dst = tmp_path / "out.pptx"
    s.rewrite(src, dst, core_title="Edited")
    assert s.names(dst) == s.names(src)
    before, after = s.member_bytes(src), s.member_bytes(dst)
    assert [k for k in before if before[k] != after[k]] == [s.CORE]
    assert_valid_output(dst)
    assert rusty_pptx.Presentation(str(dst)).core_properties.title == "Edited"

    noop = tmp_path / "noop.pptx"
    s.rewrite(src, noop)
    assert s.member_bytes(noop) == before
    methods = {n: m[0] for n, m in s.raw_members(src).items()}
    assert {n: m[0] for n, m in s.raw_members(noop).items()} == methods
    if make_id in ("stored", "level1"):
        assert s.raw_members(noop) == s.raw_members(src), "a raw copy"


def test_raw_copy_keeps_the_method_of_stored_members(tmp_path):
    src = repack(MINIMAL, tmp_path / "src.pptx", compression=zipfile.ZIP_STORED)
    dst = tmp_path / "out.pptx"
    s.rewrite(src, dst)
    assert s.raw_members(dst) == s.raw_members(src)
    assert {m[0] for m in s.raw_members(dst).values()} == {zipfile.ZIP_STORED}


def test_the_entry_point_refuses_an_existing_destination(tmp_path):
    existing = tmp_path / "existing.pptx"
    existing.write_bytes(b"keep me")
    with pytest.raises(FileExistsError) as info:
        s.rewrite(s.DECK300, existing)
    assert info.value.filename == str(existing)
    assert existing.read_bytes() == b"keep me"

    src = tmp_path / "src.pptx"
    src.write_bytes(MINIMAL.read_bytes())
    with pytest.raises(FileExistsError):
        s.rewrite(src, src)
    assert src.read_bytes() == MINIMAL.read_bytes()

    link = tmp_path / "link.pptx"
    os.symlink(src, link)
    with pytest.raises(FileExistsError):
        s.rewrite(src, link)
    hard = tmp_path / "hard.pptx"
    os.link(src, hard)
    with pytest.raises(FileExistsError):
        s.rewrite(src, hard)
    assert src.read_bytes() == MINIMAL.read_bytes()


def test_source_errors_keep_their_python_types(tmp_path):
    dst = tmp_path / "out.pptx"
    missing = tmp_path / "missing.pptx"
    with pytest.raises(FileNotFoundError) as info:
        s.rewrite(missing, dst)
    assert info.value.filename == str(missing)
    with pytest.raises(IsADirectoryError) as info:
        s.rewrite(tmp_path, dst)
    assert info.value.filename == str(tmp_path)
    assert not dst.exists()
    junk = tmp_path / "junk.pptx"
    junk.write_bytes(b"not a zip at all" * 10)
    with pytest.raises(zipfile.BadZipFile):
        s.rewrite(junk, dst)
    assert not dst.exists()


def test_a_deck_without_core_properties_is_an_error_for_an_edit_only(tmp_path):
    src = tmp_path / "src.pptx"
    with zipfile.ZipFile(MINIMAL) as zin, zipfile.ZipFile(src, "w") as zout:
        for info in zin.infolist():
            if info.filename != s.CORE:
                zout.writestr(info, zin.read(info))
    with pytest.raises(Exception, match="docProps/core.xml"):
        s.rewrite(src, tmp_path / "edit.pptx", core_title="x")
    assert not (tmp_path / "edit.pptx").exists()
    s.rewrite(src, tmp_path / "noop.pptx")
    assert s.names(tmp_path / "noop.pptx") == s.names(src)


def test_a_failed_rewrite_leaves_no_destination(tmp_path):
    src = tmp_path / "dup.pptx"
    with zipfile.ZipFile(src, "w") as z, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        z.writestr("a.txt", b"1")
        z.writestr("a.txt", b"2")
    dst = tmp_path / "out.pptx"
    with pytest.raises(ValueError, match="duplicate"):
        s.rewrite(src, dst)
    assert not dst.exists()


def test_the_title_is_keyword_only(tmp_path):
    with pytest.raises(TypeError):
        s.native()._fast_zip_rewrite(
            str(MINIMAL), str(tmp_path / "x.pptx"), "positional"
        )
    assert not (tmp_path / "x.pptx").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 error codes")
def test_windows_errors_carry_winerror_the_python_type_and_the_filename(tmp_path):
    existing = tmp_path / "existing.pptx"
    existing.write_bytes(b"keep me")
    with pytest.raises(FileExistsError) as info:
        s.rewrite(MINIMAL, existing)
    assert info.value.winerror in (80, 183)
    assert info.value.errno == errno.EEXIST
    assert info.value.filename == str(existing)

    missing = tmp_path / "no" / "such" / "deck.pptx"
    with pytest.raises(FileNotFoundError) as info:
        s.rewrite(missing, tmp_path / "out.pptx")
    assert info.value.winerror == 3
    assert info.value.errno == errno.ENOENT
    assert info.value.filename == str(missing)

    with pytest.raises(IsADirectoryError) as info:
        s.rewrite(tmp_path, tmp_path / "out.pptx")
    assert info.value.filename == str(tmp_path)
