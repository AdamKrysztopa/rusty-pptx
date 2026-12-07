"""`extract_media`: the bytes written, the names chosen, and every way it refuses or fails."""

from __future__ import annotations

import hashlib
import io
import os
import pathlib
import struct
import subprocess
import sys
import zipfile

import pytest
from rusty_pptx import fast

from tests.fast import fp6_support, support

INPUTS = tuple(support.inputs())
IDS = [f"{p.parent.name}/{p.name}" for p in INPUTS]


def files(directory: pathlib.Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(directory.iterdir())}


def members(path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as z:
        return {name: z.read(name) for name in z.namelist()}


@pytest.fixture
def out(tmp_path):
    target = tmp_path / "out"
    target.mkdir()
    return target


@pytest.fixture(scope="module")
def oracle_results(fp6_deck):
    return fp6_support.oracle_all(INPUTS + (fp6_deck,))


def written_differently(path, out, want) -> list[str]:
    """How what `extract_media` wrote for `path` differs from what the oracle selected: the part
    list, and the digest of every file on disk against the digest of its member."""
    expected = [m["partname"] for m in want["inventory"]["media"]]
    items = fast.extract_media(path, out)
    problems = []
    if [i.partname for i in items] != expected:
        problems.append(f"parts {[i.partname for i in items]} != {expected}")
    for item, listed in zip(items, want["inventory"]["media"]):
        shown = {**fp6_support.media_dict(item), "output_name": None}
        if shown != listed:
            problems.append(f"{item.partname}: {shown} != {listed}")
    on_disk = files(out)
    if sorted(on_disk) != sorted(i.output_name for i in items):
        problems.append(f"files {sorted(on_disk)}")
    digests = {
        i.partname: hashlib.sha256(on_disk.get(i.output_name, b"")).hexdigest()
        for i in items
    }
    if digests != want["media_bytes"]:
        problems.append("digests differ")
    return problems


@pytest.mark.parametrize("path", INPUTS, ids=IDS)
def test_every_deck_writes_exactly_the_parts_the_oracle_selects(
    path, out, oracle_results
):
    want = oracle_results[str(path)]
    assert "error" not in want, want
    assert written_differently(path, out, want) == []


def test_the_corpus_has_decks_with_and_without_media_and_with_a_thumbnail(
    oracle_results,
):
    reports = [oracle_results[str(p)] for p in INPUTS]
    media = [bool(r["inventory"]["media"]) for r in reports]
    thumb = [r["thumbnail"] is not None for r in reports]
    counts = {
        "with media": sum(media),
        "empty selection": media.count(False),
        "thumbnail and no media": sum(t and not m for t, m in zip(thumb, media)),
        "thumbnail and media": sum(t and m for t, m in zip(thumb, media)),
    }
    assert all(counts.values()), counts


def test_a_thumbnail_written_for_an_empty_selection_is_seen(
    oracle_results, tmp_path, monkeypatch
):
    path = next(
        p
        for p in INPUTS
        if oracle_results[str(p)]["thumbnail"]
        and not oracle_results[str(p)]["inventory"]["media"]
    )
    want = oracle_results[str(path)]
    real = fast.extract_media

    def leaky(src, dest, **kwargs):
        items = real(src, dest, **kwargs)
        if not items:
            (pathlib.Path(dest) / "thumbnail.jpeg").write_bytes(fast.thumbnail(src))
        return items

    monkeypatch.setattr(fast, "extract_media", leaky)
    out = tmp_path / "planted"
    out.mkdir()
    assert written_differently(path, out, want) != []


def test_the_generated_deck_writes_a_movie_and_a_part_outside_ppt_media(fp6_deck, out):
    items = {i.partname: i for i in fast.extract_media(fp6_deck, out)}
    assert "/ppt/extra/clip.png" in items
    movie = next(i for i in items.values() if i.content_type.startswith("video/"))
    assert movie.compressed_size > movie.stored_size == 300_000
    assert (out / movie.output_name).stat().st_size == 300_000
    assert not any("thumbnail" in n for n in files(out))
    assert not any("unused" in n for n in files(out)), "an orphan is not media"


def test_every_source_form_writes_the_same_files(fp6_deck, tmp_path):
    reference = tmp_path / "ref"
    reference.mkdir()
    fast.extract_media(fp6_deck, reference)
    data = fp6_deck.read_bytes()
    forms = {
        "str": str(fp6_deck),
        "path": fp6_deck,
        "bytes": data,
        "bytearray": bytearray(data),
        "memoryview": memoryview(data),
        "BytesIO": io.BytesIO(data),
    }
    for name, source in forms.items():
        target = tmp_path / f"form-{name}"
        target.mkdir()
        fast.extract_media(source, target)
        assert files(target) == files(reference), name
    with fp6_deck.open("rb") as handle:
        target = tmp_path / "form-file"
        target.mkdir()
        fast.extract_media(handle, target)
        assert files(target) == files(reference)


def test_the_destination_can_be_text_or_a_path_and_the_result_is_a_tuple(
    fp6_deck, tmp_path
):
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()
    one = fast.extract_media(fp6_deck, str(first))
    two = fast.extract_media(fp6_deck, second)
    assert type(one) is tuple and type(two) is tuple
    assert [i.output_name for i in one] == [i.output_name for i in two]
    assert all(type(i) is fast.MediaItem for i in one)


def test_a_deck_without_media_writes_nothing(tmp_path, out):
    bare = fp6_support.minimal_deck({})
    assert fast.extract_media(bare, out) == ()
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("workers", [None, 1, 2, 4, 64])
def test_worker_counts_write_the_same_files(fp6_deck, tmp_path, workers):
    reference = tmp_path / "ref"
    reference.mkdir()
    base = fast.extract_media(fp6_deck, reference, workers=1)
    target = tmp_path / "w"
    target.mkdir()
    got = fast.extract_media(fp6_deck, target, workers=workers)
    assert files(target) == files(reference)
    assert [fp6_support.media_dict(i) for i in got] == [
        fp6_support.media_dict(i) for i in base
    ]


def test_workers_are_validated_before_anything_is_written(fp6_deck, out):
    for bad in (0, -1):
        with pytest.raises(ValueError):
            fast.extract_media(fp6_deck, out, workers=bad)
    for bad in (True, 1.5, "2", b"2"):
        with pytest.raises(TypeError):
            fast.extract_media(fp6_deck, out, workers=bad)
    assert list(out.iterdir()) == []
    with pytest.raises(TypeError):
        fast.extract_media(fp6_deck, out, 2)


def test_invalid_sources_and_destinations(fp6_deck, tmp_path, out):
    with pytest.raises(TypeError):
        fast.extract_media(12, out)
    with pytest.raises(TypeError):
        fast.extract_media(fp6_deck, 12)
    with pytest.raises(TypeError):
        fast.extract_media(fp6_deck, str(out).encode())
    with pytest.raises(TypeError):
        fast.extract_media(fp6_deck)
    with pytest.raises(fast.ParseError):
        fast.extract_media(b"not a zip", out)
    with pytest.raises(FileNotFoundError) as missing:
        fast.extract_media(tmp_path / "missing.pptx", out)
    assert missing.value.filename == str(tmp_path / "missing.pptx")
    with pytest.raises(ValueError, match="null"):
        fast.extract_media(fp6_deck, str(out) + "\0x")
    with pytest.raises(FileNotFoundError) as absent:
        fast.extract_media(fp6_deck, tmp_path / "absent")
    assert absent.value.filename == str(tmp_path / "absent")
    assert not (tmp_path / "absent").exists(), "the directory is not created"
    plain = tmp_path / "plain"
    plain.write_text("x")
    with pytest.raises(NotADirectoryError) as notdir:
        fast.extract_media(fp6_deck, plain)
    assert notdir.value.filename == str(plain)
    assert plain.read_text() == "x"
    assert list(out.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="Windows paths are text")
def test_a_missing_path_that_is_not_utf8_keeps_its_exact_name(fp6_deck, tmp_path):
    destination = tmp_path / os.fsdecode(b"absent\xff")
    with pytest.raises(FileNotFoundError) as absent:
        fast.extract_media(fp6_deck, destination)
    assert absent.value.filename == str(destination)
    assert "\ufffd" not in absent.value.filename
    source = tmp_path / os.fsdecode(b"missing\xff.pptx")
    with pytest.raises(FileNotFoundError) as missing:
        fast.extract_media(source, tmp_path)
    assert missing.value.filename == str(source)


UNSAFE = {
    "ppt/media/../../evil.png": "dot component",
    "../evil.png": "dot component",
    "ppt/media/../evil.png": "dot component",
    "/evil.png": "absolute",
    "//evil.png": "absolute",
    "C:/evil.png": "drive or colon",
    "c:evil.png": "drive or colon",
    "ppt/media/c:evil.png": "drive or colon",
    "ppt\\media\\evil.png": "backslash",
    "ppt/media/a\\b.png": "backslash",
    "ppt/media/%2e%2e/evil.png": "encoded dot component",
    "ppt/media/%2E%2E%2Fevil.png": "encoded separator",
    "ppt/./media/evil.png": "dot component",
    "ppt/media//evil.png": "empty component",
}


@pytest.mark.parametrize("name", UNSAFE)
def test_a_member_name_that_could_leave_the_directory_is_refused(
    name, fp6_deck, tmp_path
):
    hostile = fp6_support.with_extra(fp6_deck, {name: b"hostile"})
    target = tmp_path / "inner" / "out"
    target.mkdir(parents=True)
    (target / "sentinel.txt").write_text("keep")
    with pytest.raises(fast.ParseError, match=UNSAFE[name]):
        fast.extract_media(hostile, target)
    assert files(target) == {"sentinel.txt": b"keep"}
    assert sorted(p.name for p in target.parent.iterdir()) == ["out"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["inner"]


def test_selected_names_that_cannot_be_files_are_refused(out):
    for name in (
        "ppt/media/.",
        "ppt/media/trailing.",
        "ppt/media/CON.png",
        "ppt/media/nul",
    ):
        deck = fp6_support.minimal_deck({name: b"x"})
        with pytest.raises(fast.ParseError, match="unsafe member name"):
            fast.extract_media(deck, out)
        assert list(out.iterdir()) == [], name


def test_a_name_longer_than_a_file_name_can_be_is_refused(out):
    deck = fp6_support.minimal_deck({"ppt/media/" + "x" * 300 + ".png": b"x"})
    with pytest.raises(fast.ParseError):
        fast.extract_media(deck, out)
    assert list(out.iterdir()) == []


def test_names_are_escaped_not_dropped(out):
    deck = fp6_support.minimal_deck(
        {
            "ppt/media/my image.png": b"1",
            "ppt/media/é.png": b"2",
            "ppt/media/a~2.png": b"3",
            "ppt/media/ok-1_2.png": b"4",
        }
    )
    items = {i.partname: i.output_name for i in fast.extract_media(deck, out)}
    assert items == {
        "/ppt/media/a~2.png": "a%7E2.png",
        "/ppt/media/é.png": "%C3%A9.png",
        "/ppt/media/my image.png": "my%20image.png",
        "/ppt/media/ok-1_2.png": "ok-1_2.png",
    }
    assert (out / "a%7E2.png").read_bytes() == b"3"
    assert (out / "my%20image.png").read_bytes() == b"1"
    assert (out / "%C3%A9.png").read_bytes() == b"2"


def test_parts_that_share_a_file_name_are_numbered_in_partname_order(out):
    deck = fp6_support.minimal_deck(
        {
            "ppt/b/pic.png": b"b",
            "ppt/a/pic.png": b"a",
            "ppt/c/PIC.png": b"c",
            "ppt/d/pic~2.png": b"d",
            "ppt/e/noext": b"e",
            "ppt/f/noext": b"f",
        }
    )
    items = fast.extract_media(deck, out)
    names = {i.partname: i.output_name for i in items}
    assert names == {
        "/ppt/a/pic.png": "pic.png",
        "/ppt/b/pic.png": "pic~2.png",
        "/ppt/c/PIC.png": "PIC~3.png",
        "/ppt/d/pic~2.png": "pic%7E2.png",
        "/ppt/e/noext": "noext",
        "/ppt/f/noext": "noext~2",
    }
    assert len({n.lower() for n in names.values()}) == len(names)
    pkg = members(io.BytesIO(deck))
    assert files(out) == {name: pkg[part.lstrip("/")] for part, name in names.items()}


def test_an_existing_file_stops_the_extraction_before_anything_is_written(
    fp6_deck, out
):
    names = [i.output_name for i in fast.extract_media(fp6_deck, out)]
    for entry in out.iterdir():
        entry.unlink()
    for clash in (names[0], names[-1], names[0].swapcase()):
        (out / clash).write_bytes(b"mine")
        before = files(out)
        with pytest.raises(FileExistsError) as error:
            fast.extract_media(fp6_deck, out)
        assert error.value.filename is not None
        assert files(out) == before, clash
        (out / clash).unlink()


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlinks need privileges on Windows"
)
def test_a_symlink_is_never_followed(fp6_deck, out, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    first = fast.extract_media(fp6_deck, out)[0].output_name
    for entry in out.iterdir():
        entry.unlink()
    (out / first).symlink_to(victim)
    with pytest.raises(FileExistsError):
        fast.extract_media(fp6_deck, out)
    assert victim.read_text() == "keep"
    assert (out / first).is_symlink()
    assert len(list(out.iterdir())) == 1
    (out / first).unlink()
    (out / first).symlink_to(tmp_path / "dangling")
    with pytest.raises(FileExistsError):
        fast.extract_media(fp6_deck, out)
    assert not (tmp_path / "dangling").exists()


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlinks need privileges on Windows"
)
def test_a_destination_that_is_a_symlink_to_a_directory_is_used(
    fp6_deck, out, tmp_path
):
    link = tmp_path / "link"
    link.symlink_to(out, target_is_directory=True)
    items = fast.extract_media(fp6_deck, link)
    assert sorted(files(out)) == sorted(i.output_name for i in items)


def test_a_second_run_into_the_same_directory_is_refused_whole(fp6_deck, out):
    fast.extract_media(fp6_deck, out)
    before = files(out)
    with pytest.raises(FileExistsError):
        fast.extract_media(fp6_deck, out)
    assert files(out) == before


def test_unrelated_files_are_left_alone(fp6_deck, out):
    (out / "sentinel.txt").write_text("keep")
    (out / "sub").mkdir()
    items = fast.extract_media(fp6_deck, out)
    assert (out / "sentinel.txt").read_text() == "keep"
    assert (out / "sub").is_dir()
    assert len(list(out.iterdir())) == len(items) + 2


@pytest.mark.parametrize("method", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("force64", [False, True])
def test_stored_and_deflated_members_with_or_without_descriptors_and_zip64(
    method, stream, force64, out
):
    payload = bytes(range(256)) * 700
    sink = io.BytesIO()

    class Unseekable(io.RawIOBase):
        def writable(self):
            return True

        def write(self, b):
            return sink.write(b)

    base = fp6_support.minimal_deck({"ppt/media/m.png": b"x"})
    target = Unseekable() if stream else sink
    with zipfile.ZipFile(io.BytesIO(base)) as src, zipfile.ZipFile(target, "w") as z:
        for info in src.infolist():
            if info.filename == "ppt/media/m.png":
                zi = zipfile.ZipInfo(info.filename)
                zi.compress_type = method
                with z.open(zi, "w", force_zip64=force64) as handle:
                    for at in range(0, len(payload), 4096):
                        handle.write(payload[at : at + 4096])
            else:
                z.writestr(info.filename, src.read(info.filename))
    deck = sink.getvalue()
    with zipfile.ZipFile(io.BytesIO(deck)) as z:
        flags = z.getinfo("ppt/media/m.png").flag_bits
    assert bool(flags & 0x08) is stream
    (item,) = fast.extract_media(deck, out)
    assert (out / item.output_name).read_bytes() == payload
    assert item.stored_size == len(payload)
    assert (item.compressed_size < len(payload)) is (method == zipfile.ZIP_DEFLATED)


def one_member(payload: bytes, method) -> bytes:
    sink = io.BytesIO()
    base = fp6_support.minimal_deck({"ppt/media/m.png": b"x"})
    with zipfile.ZipFile(io.BytesIO(base)) as src, zipfile.ZipFile(sink, "w") as z:
        for info in src.infolist():
            if info.filename == "ppt/media/m.png":
                zi = zipfile.ZipInfo(info.filename)
                zi.compress_type = method
                z.writestr(zi, payload)
            else:
                z.writestr(info.filename, src.read(info.filename))
    return sink.getvalue()


def patch_directory(
    deck: bytes, name: bytes, offset: int, fmt: str, value: int
) -> bytes:
    """The central directory entry of `name` with the field at `offset` replaced."""
    data = bytearray(deck)
    at = data.find(b"PK\x01\x02")
    while at >= 0:
        length = struct.unpack_from("<H", data, at + 28)[0]
        if bytes(data[at + 46 : at + 46 + length]) == name:
            struct.pack_into(fmt, data, at + offset, value)
            return bytes(data)
        at = data.find(b"PK\x01\x02", at + 4)
    raise AssertionError(name)


@pytest.mark.parametrize("method", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
@pytest.mark.parametrize("delta", [-1, 1, 1 << 20])
def test_a_forged_size_in_the_directory_is_an_error_and_leaves_nothing(
    method, delta, out
):
    payload = bytes(range(251)) * 90
    deck = one_member(payload, method)
    (item,) = fast.extract_media(deck, out)
    (out / item.output_name).unlink()
    forged = patch_directory(deck, b"ppt/media/m.png", 24, "<I", len(payload) + delta)
    with pytest.raises(fast.ParseError):
        fast.extract_media(forged, out)
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("method", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_a_forged_compressed_size_is_an_error_and_leaves_nothing(method, out):
    payload = bytes(range(251)) * 90
    deck = one_member(payload, method)
    with zipfile.ZipFile(io.BytesIO(deck)) as z:
        real = z.getinfo("ppt/media/m.png").compress_size
    for wrong in (real - 1, real + 1, 0):
        forged = patch_directory(deck, b"ppt/media/m.png", 20, "<I", wrong)
        with pytest.raises(fast.ParseError):
            fast.extract_media(forged, out)
        assert list(out.iterdir()) == []


def test_a_wrong_checksum_is_an_error_and_leaves_nothing(out):
    deck = one_member(b"abc" * 1000, zipfile.ZIP_STORED)
    forged = patch_directory(deck, b"ppt/media/m.png", 16, "<I", 0x12345678)
    with pytest.raises(fast.ParseError):
        fast.extract_media(forged, out)
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_an_unsupported_method_is_an_error_but_inventory_still_lists_it(method, out):
    deck = one_member(b"abc" * 1000, method)
    listed = fast.inventory(deck).media
    assert [m.partname for m in listed] == ["/ppt/media/m.png"]
    assert listed[0].stored_size == 3000
    with pytest.raises(fast.ParseError):
        fast.extract_media(deck, out)
    assert list(out.iterdir()) == []


def test_an_encrypted_member_is_an_error(out):
    deck = one_member(b"abc" * 1000, zipfile.ZIP_STORED)
    data = bytearray(deck)
    at = data.find(b"PK\x01\x02")
    while bytes(data[at + 46 : at + 46 + 15]) != b"ppt/media/m.png":
        at = data.find(b"PK\x01\x02", at + 4)
    flags = struct.unpack_from("<H", data, at + 8)[0] | 1
    struct.pack_into("<H", data, at + 8, flags)
    with pytest.raises(fast.ParseError):
        fast.extract_media(bytes(data), out)
    assert list(out.iterdir()) == []


def test_a_corrupt_payload_is_an_error_and_removes_every_output(fp6_deck, out):
    bad = fp6_support.corrupt_payload(fp6_deck, fp6_support.media_name(fp6_deck))
    for workers in (1, 4):
        with pytest.raises(fast.ParseError):
            fast.extract_media(bad, out, workers=workers)
        assert list(out.iterdir()) == [], workers


def test_one_bad_member_removes_what_the_good_ones_wrote(out):
    media = {f"ppt/media/p{n}.png": bytes([n]) * 2000 for n in range(6)}
    deck = fp6_support.minimal_deck(media, method=zipfile.ZIP_STORED)
    data = bytearray(deck)
    at = data.find(b"ppt/media/p5.png")
    local = data.rfind(b"PK\x03\x04", 0, at)
    data[local + 30 + len(b"ppt/media/p5.png") + 5] ^= 0xFF
    for workers in (1, 3):
        with pytest.raises(fast.ParseError):
            fast.extract_media(bytes(data), out, workers=workers)
        assert list(out.iterdir()) == [], workers
    assert [m.partname for m in fast.inventory(bytes(data)).media][
        -1
    ] == "/ppt/media/p5.png"


@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(__import__("resource"), "RLIMIT_FSIZE"),
    reason="needs RLIMIT_FSIZE",
)
def test_a_write_that_fails_removes_the_files_already_written(fp6_deck, out):
    code = (
        "import resource, signal, sys\n"
        "from rusty_pptx import fast\n"
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (100_000, 100_000))\n"
        "try:\n"
        "    fast.extract_media(sys.argv[1], sys.argv[2], workers=2)\n"
        "except OSError as e:\n"
        "    print('OSError', e.errno, e.filename is not None)\n"
        "else:\n"
        "    print('no error')\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(fp6_deck), str(out)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.split()[0] == "OSError", done.stdout + done.stderr
    assert list(out.iterdir()) == []


def test_extract_media_does_not_modify_the_source(fp6_deck, out, tmp_path):
    copy = tmp_path / "copy.pptx"
    copy.write_bytes(fp6_deck.read_bytes())
    stamp = copy.stat().st_mtime_ns
    fast.extract_media(copy, out)
    assert copy.read_bytes() == fp6_deck.read_bytes()
    assert copy.stat().st_mtime_ns == stamp


def test_two_destinations_do_not_interfere(fp6_deck, tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    fast.extract_media(fp6_deck, first)
    fast.extract_media(fp6_deck, second)
    assert files(first) == files(second)


def test_a_declared_size_over_the_aggregate_cap_is_refused(out):
    deck = fp6_support.minimal_deck({"ppt/media/m.png": b"x" * 10})
    forged = patch_directory(deck, b"ppt/media/m.png", 24, "<I", 0x7FFFFFFF)
    with pytest.raises(fast.ParseError):
        fast.extract_media(forged, out)
    assert list(out.iterdir()) == []


def test_a_package_with_a_hostile_unselected_name_still_reads_for_inventory(fp6_deck):
    hostile = fp6_support.with_extra(fp6_deck, {"../evil.png": b"x"})
    assert fast.inventory(hostile).slide_count == 3
    assert os.path.basename(fast.inventory(hostile).media[0].partname)
