"""`inventory`, `metadata` and `thumbnail` against python-pptx 1.0.2 and `zipfile`."""

from __future__ import annotations

import base64
import io
import json
import pathlib
import subprocess
import zipfile
import zlib

import pytest
from rusty_pptx import fast

from tests import child_watch
from tests.fast import fp6_support, support

INPUTS = tuple(support.inputs())
IDS = [f"{p.parent.name}/{p.name}" for p in INPUTS]
EMPTY = {
    **dict.fromkeys(fp6_support.PROPERTY_FIELDS[:11], ""),
    "revision": 0,
    "created": None,
    "modified": None,
    "last_printed": None,
}


@pytest.fixture(scope="module")
def everything(fp6_deck):
    return INPUTS + (fp6_deck,)


@pytest.fixture(scope="module")
def oracle_results(everything):
    return fp6_support.oracle_all(tuple(everything))


@pytest.mark.parametrize("path", INPUTS, ids=IDS)
def test_every_input_matches_the_oracle(path, oracle_results):
    want = oracle_results[str(path)]
    assert "error" not in want, want
    result = fp6_support.compare(path, want)
    assert result.differences == [], path.name
    assert result.compared == len(fp6_support.COMPARED)


def test_the_generated_deck_matches_the_oracle(fp6_deck, oracle_results):
    want = oracle_results[str(fp6_deck)]
    assert "error" not in want, want
    result = fp6_support.compare(fp6_deck, want)
    assert result.differences == []
    assert result.compared == len(fp6_support.COMPARED)


def test_every_field_of_every_input_was_compared(everything, oracle_results):
    done = 0
    for path in everything:
        result = fp6_support.compare(path, oracle_results[str(path)])
        assert result.differences == [], path.name
        done += result.compared
    assert done == len(everything) * len(fp6_support.COMPARED)


def test_the_oracle_reads_change_nothing(oracle_results):
    for path, report in oracle_results.items():
        assert report["changed_parts"] == [], path
        assert report["renamed_parts"] == [], path


def test_the_generated_deck_covers_each_case_the_plan_names(fp6_deck):
    inv = fast.inventory(fp6_deck)
    with zipfile.ZipFile(fp6_deck) as z:
        names = z.namelist()
        infos = {i.filename: i for i in z.infolist()}
    media = {m.partname: m for m in inv.media}
    movie = [m for m in inv.media if m.content_type.startswith("video/")]
    assert len(movie) == 1, "one movie payload, related as video and as media"
    assert "/ppt/extra/clip.png" in media, "a media part outside ppt/media"
    assert "ppt/orphans/unused.png" in names
    assert "/ppt/orphans/unused.png" not in media, "an orphan is not media"
    assert not any("thumbnail" in p for p in media)
    for item in inv.media:
        info = infos[item.partname.lstrip("/")]
        assert (item.compressed_size, item.stored_size) == (
            info.compress_size,
            info.file_size,
        )
        assert item.output_name is None
    assert inv.fonts_used == ("Calibri", "Courier New", "Spanned Face", "Wingdings")
    assert inv.has_notes_count == 2, "notes with text and empty notes both count"
    assert inv.external_links == ("https://example.test/fp6",)
    props = fast.metadata(fp6_deck)
    assert (props.title, props.revision) == ("FP6", 7)
    assert "docProps/core.xml" not in names, "the properties part is relocated"
    assert fast.thumbnail(fp6_deck) == zipfile.ZipFile(fp6_deck).read(
        "docProps/thumbnail.jpeg"
    )


def test_the_comparison_is_not_vacuous(everything, oracle_results):
    reports = [oracle_results[str(p)] for p in everything]
    inv = [r["inventory"] for r in reports]
    counts = {
        "media": sum(len(i["media"]) for i in inv),
        "compressed differs": sum(
            m["compressed_size"] != m["stored_size"] for i in inv for m in i["media"]
        ),
        "outside ppt/media": sum(
            not m["partname"].startswith("/ppt/media/") for i in inv for m in i["media"]
        ),
        "fonts": sum(len(i["fonts_used"]) for i in inv),
        "layouts": sum(len(i["layouts_used"]) for i in inv),
        "kinds": len({k for i in inv for k, _ in i["shape_counts"]}),
        "notes": sum(i["has_notes_count"] for i in inv),
        "links": sum(len(i["external_links"]) for i in inv),
        "slide size": sum(i["slide_width"] is not None for i in inv),
        "slides": sum(i["slide_count"] for i in inv),
        "titles": sum(bool(r["metadata"]["title"]) for r in reports),
        "revisions": sum(r["metadata"]["revision"] != 0 for r in reports),
        "created": sum(r["metadata"]["created"] is not None for r in reports),
        "thumbnails": sum(r["thumbnail"] is not None for r in reports),
        "no thumbnail": sum(r["thumbnail"] is None for r in reports),
    }
    empty = [name for name, n in counts.items() if not n]
    assert not empty, counts
    assert counts["kinds"] >= 6, counts


def plant_inventory(key, item=None):
    def plant(report):
        inventory = report["inventory"]
        if item is None:
            value = inventory[key]
            inventory[key] = (
                [*value, "planted"]
                if isinstance(value, list)
                else (1 if value is None else value + 1)
            )
        else:
            media = inventory["media"][0]
            media[item] = "planted" if isinstance(media[item], str) else 1

    return plant


def plant_removed(key):
    return lambda report: report.pop(key)


def plant_metadata(field):
    def plant(report):
        value = report["metadata"][field]
        report["metadata"][field] = "planted" if value != "planted" else "other"

    return plant


def plant_thumbnail(report):
    report["thumbnail"] = None if report["thumbnail"] else "cGxhbnRlZA=="


def test_a_planted_mismatch_is_seen_in_every_field(fp6_deck, oracle_results):
    want = oracle_results[str(fp6_deck)]
    assert fp6_support.compare(fp6_deck, want).differences == []
    plants = {f"inventory.{key}": plant_inventory(key) for key in want["inventory"]}
    plants |= {
        f"inventory.media.{key}": plant_inventory("media", key)
        for key in want["inventory"]["media"][0]
    }
    plants |= {f"metadata.{field}": plant_metadata(field) for field in want["metadata"]}
    plants["thumbnail"] = plant_thumbnail
    plants |= {f"removed {key}": plant_removed(key) for key in fp6_support.COMPARED}
    for name, plant in plants.items():
        seen = fp6_support.compare(fp6_deck, want, plant)
        assert seen.differences, name
        assert seen.compared == len(fp6_support.COMPARED), name


class IsoStamp:
    """What `metadata()` would return if a timestamp came back as text."""

    def __init__(self, props):
        self._props = props

    def __getattr__(self, name):
        value = getattr(self._props, name)
        return value.isoformat() if name in fp6_support.TIMESTAMPS and value else value


def test_a_timestamp_returned_as_text_is_a_difference(
    fp6_deck, oracle_results, monkeypatch
):
    want = oracle_results[str(fp6_deck)]
    assert want["metadata"]["created"] is not None
    real = fast.metadata
    monkeypatch.setattr(fast, "metadata", lambda src: IsoStamp(real(src)))
    seen = fp6_support.compare(fp6_deck, want)
    assert any(d.startswith("metadata.created") for d in seen.differences), seen


NESTED = "docProps/thumbnail.assets/picture.png"


def test_a_picture_inside_a_directory_named_like_the_thumbnail_is_media(tmp_path):
    deck = tmp_path / "nested.pptx"
    deck.write_bytes(fp6_support.minimal_deck({NESTED: b"nested picture"}))
    probe = (
        "import json, sys\n"
        "from pptx.opc.package import OpcPackage\n"
        "pkg = OpcPackage.open(sys.argv[1])\n"
        "print(json.dumps([[str(p.partname), p.blob.decode()]"
        " for p in pkg.iter_parts() if 'thumbnail' in str(p.partname)]))\n"
    )
    done = subprocess.run(
        [support.oracle_python(), "-I", "-c", probe, str(deck)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(done.stdout) == [["/" + NESTED, "nested picture"]]
    names = [m.partname for m in fast.inventory(deck).media]
    assert names == ["/" + NESTED]
    want = fp6_support.oracle_all((deck,))[str(deck)]
    assert [m["partname"] for m in want["inventory"]["media"]] == names
    assert fast.thumbnail(deck) is None
    out = tmp_path / "out"
    out.mkdir()
    (written,) = fast.extract_media(deck, out)
    assert written.partname == "/" + NESTED
    assert (out / written.output_name).read_bytes() == b"nested picture"


def test_result_types_and_order(fp6_deck):
    inv = fast.inventory(fp6_deck)
    assert type(inv.slide_count) is int
    for name in (
        "layouts_used",
        "fonts_used",
        "shape_counts",
        "media",
        "external_links",
    ):
        assert type(getattr(inv, name)) is tuple, name
    assert all(type(pair) is tuple and len(pair) == 2 for pair in inv.layouts_used)
    assert all(type(pair) is tuple and len(pair) == 2 for pair in inv.shape_counts)
    assert all(type(kind) is str and type(n) is int for kind, n in inv.shape_counts)
    assert list(inv.layouts_used) == sorted(inv.layouts_used)
    assert list(inv.fonts_used) == sorted(inv.fonts_used)
    assert list(inv.shape_counts) == sorted(inv.shape_counts)
    assert [m.partname for m in inv.media] == sorted(m.partname for m in inv.media)
    assert list(inv.external_links) == sorted(inv.external_links)
    for item in inv.media:
        assert type(item) is fast.MediaItem
        assert type(item.compressed_size) is int and type(item.stored_size) is int
    assert "MediaItem" in repr(inv.media[0]) and "Inventory" in repr(inv)


def test_two_calls_give_equal_answers(fp6_deck):
    first = fp6_support.inventory_dict(fast.inventory(fp6_deck))
    assert first == fp6_support.inventory_dict(fast.inventory(fp6_deck))


def source_forms(path: pathlib.Path):
    data = path.read_bytes()
    return {
        "str": str(path),
        "path": path,
        "bytes": data,
        "bytearray": bytearray(data),
        "memoryview": memoryview(data),
        "BytesIO": io.BytesIO(data),
        "file": path.open("rb"),
    }


def test_every_source_form_gives_the_same_answers(fp6_deck):
    want = fp6_support.candidate_report(fp6_deck)
    for name, source in source_forms(fp6_deck).items():
        try:
            if hasattr(source, "read"):
                got = {
                    "inventory": fp6_support.inventory_dict(fast.inventory(source)),
                    "metadata": None,
                    "thumbnail": None,
                }
                for fn in ("metadata", "thumbnail"):
                    source.seek(0)
                    got[fn] = getattr(fast, fn)(source)
            else:
                got = {
                    "inventory": fp6_support.inventory_dict(fast.inventory(source)),
                    "metadata": fast.metadata(source),
                    "thumbnail": fast.thumbnail(source),
                }
        finally:
            if hasattr(source, "close"):
                source.close()
        assert got["inventory"] == want["inventory"], name
        assert fp6_support.metadata_dict(got["metadata"]) == want["metadata"], name
        assert base64.b64encode(got["thumbnail"]).decode() == want["thumbnail"], name


@pytest.mark.parametrize("name", ["inventory", "metadata", "thumbnail"])
def test_invalid_sources(name, tmp_path):
    call = getattr(fast, name)
    with pytest.raises(TypeError):
        call(12)
    with pytest.raises(TypeError):
        call(None)
    with pytest.raises(fast.ParseError):
        call(b"not a zip")
    with pytest.raises(fast.ParseError):
        call(b"")
    with pytest.raises(FileNotFoundError) as missing:
        call(tmp_path / "missing.pptx")
    assert missing.value.filename == str(tmp_path / "missing.pptx")
    with pytest.raises(IsADirectoryError):
        call(tmp_path)
    with pytest.raises(ValueError, match="null"):
        call("a\0b.pptx")
    with pytest.raises(TypeError):
        call(memoryview(bytearray(8))[::2])

    class Odd:
        def read(self, n):
            return "text"

    with pytest.raises(fast.ParseError):
        call(Odd())


def test_an_unreadable_file_raises_the_permission_error(tmp_path, fp6_deck):
    copy_of = tmp_path / "locked.pptx"
    copy_of.write_bytes(fp6_deck.read_bytes())
    copy_of.chmod(0)
    try:
        if copy_of.open("rb"):
            pytest.skip("this account reads files whatever their mode")
    except PermissionError:
        pass
    for name in ("inventory", "metadata", "thumbnail"):
        with pytest.raises(PermissionError) as error:
            getattr(fast, name)(copy_of)
        assert error.value.filename == str(copy_of)
    copy_of.chmod(0o600)


def word_package(source=support.CHARTS) -> bytes:
    return fp6_support.rewrite(
        source,
        lambda info, body: (
            (
                info,
                body.replace(
                    b"presentationml.presentation.main+xml",
                    b"wordprocessingml.document.main+xml",
                ),
            )
            if info.filename == "[Content_Types].xml"
            else (info, body)
        ),
    )


def test_a_non_presentation_package_is_refused_by_inventory():
    with pytest.raises(fast.ParseError, match="not a PowerPoint"):
        fast.inventory(word_package())


def test_a_non_presentation_package_is_refused_by_extract_media_before_it_writes(
    tmp_path, fp6_deck
):
    data = word_package(fp6_deck)
    assert fast.inventory(fp6_deck).media, "the deck has media to write"
    probe = (
        "import io, sys\n"
        "from pptx import Presentation\n"
        "try:\n"
        "    Presentation(io.BytesIO(sys.stdin.buffer.read()))\n"
        "except Exception as e:\n"
        "    print(type(e).__name__)\n"
    )
    done = subprocess.run(
        [support.oracle_python(), "-I", "-c", probe],
        input=data,
        capture_output=True,
        check=True,
    )
    assert done.stdout.strip() == b"ValueError", "python-pptx refuses the package"
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(fast.ParseError, match="not a PowerPoint"):
        fast.extract_media(data, out)
    assert list(out.iterdir()) == []


def test_a_missing_core_properties_part_reads_as_empty_and_python_pptx_creates_one(
    tmp_path, fp6_deck
):
    def drop_core(info, body):
        if info.filename == "docProps/core.xml" or "relocated-core" in info.filename:
            return None
        if info.filename == "_rels/.rels":
            body = b"".join(
                line
                for line in body.replace(b"><", b">\n<").split(b"\n")
                if b"core-properties" not in line
            )
        if info.filename == "[Content_Types].xml":
            body = b"".join(
                line
                for line in body.replace(b"><", b">\n<").split(b"\n")
                if b"core.xml" not in line and b"relocated-core" not in line
            )
        return info, body

    bare = tmp_path / "bare.pptx"
    bare.write_bytes(fp6_support.rewrite(fp6_deck, drop_core))
    got = fp6_support.metadata_dict(fast.metadata(bare))
    assert got == EMPTY
    assert fast.inventory(bare).slide_count == 3
    verdict = child_watch.run(
        [
            support.oracle_python(),
            "-I",
            str(fp6_support.ORACLE_SCRIPT),
            "--probe-missing-core",
            str(bare),
        ],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    probe = json.loads(verdict.stdout)
    assert probe["had_part"] is False
    assert probe["has_part_after_read"] is True, "python-pptx creates the part on read"
    assert probe["title"] == "PowerPoint Presentation"
    assert probe["last_modified_by"] == "python-pptx"
    assert probe["revision"] == 1 and probe["modified_is_set"] is True
    assert got["revision"] == 0 and got["title"] == "", "FAST never creates it"
    with zipfile.ZipFile(bare) as z:
        assert not any("core" in n for n in z.namelist())


def test_corrupt_media_payload_leaves_inventory_and_metadata_intact(fp6_deck, tmp_path):
    partname = fp6_support.media_name(fp6_deck)
    bad = fp6_support.corrupt_payload(fp6_deck, partname)
    clean = fp6_support.inventory_dict(fast.inventory(fp6_deck))
    assert fp6_support.inventory_dict(fast.inventory(bad)) == clean
    assert fast.metadata(bad).title == "FP6"
    assert fast.thumbnail(bad) == fast.thumbnail(fp6_deck)
    with (
        zipfile.ZipFile(io.BytesIO(bad)) as z,
        pytest.raises((zipfile.BadZipFile, zlib.error)),
    ):
        z.read(partname.lstrip("/"))
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(fast.ParseError):
        fast.extract_media(bad, out)
    assert list(out.iterdir()) == []


def test_unrelated_xml_corruption_does_not_stop_the_root_only_reads(fp6_deck):
    def wreck(info, body):
        if info.filename.startswith(("ppt/", "[Content_Types].xml")):
            return info, b"<broken"
        return info, body

    broken = fp6_support.rewrite(fp6_deck, wreck)
    assert fast.metadata(broken).title == "FP6"
    assert fast.thumbnail(broken) == fast.thumbnail(fp6_deck)
    with pytest.raises(fast.ParseError):
        fast.inventory(broken)


def test_the_root_the_reads_validate_is_the_package_root(fp6_deck):
    def no_content_types(info, body):
        return None if info.filename == "[Content_Types].xml" else (info, body)

    def no_main(info, body):
        if info.filename == "_rels/.rels":
            return info, body.replace(
                b"officeDocument/2006/relationships/officeDocument", b"x/y"
            )
        return info, body

    for edit in (no_content_types, no_main):
        broken = fp6_support.rewrite(fp6_deck, edit)
        for name in ("metadata", "thumbnail"):
            with pytest.raises(fast.ParseError):
                getattr(fast, name)(broken)


def core_rel(target: str, extra: str = "") -> bytes:
    return (
        '<Relationship Id="rIdCore2" Type="http://schemas.openxmlformats.org/package/2006/'
        f'relationships/metadata/core-properties" Target="{target}"{extra}/>'
    ).encode()


def with_root_rel(deck: pathlib.Path, rel: bytes, drop_members=()) -> bytes:
    def edit(info, body):
        if info.filename in drop_members:
            return None
        if info.filename == "_rels/.rels":
            body = body.replace(b"</Relationships>", rel + b"</Relationships>")
        return info, body

    return fp6_support.rewrite(deck, edit)


def test_a_core_relationship_that_cannot_be_followed_is_an_error(fp6_deck):
    cases = {
        "external": with_root_rel(
            fp6_deck,
            core_rel("https://example.test/core.xml", ' TargetMode="External"'),
        ),
        "second": with_root_rel(fp6_deck, core_rel("docProps/relocated-core.xml")),
        "dangling": with_root_rel(
            fp6_deck, core_rel("docProps/gone.xml"), ("docProps/relocated-core.xml",)
        ),
    }
    for name, data in cases.items():
        with pytest.raises(fast.ParseError):
            fast.metadata(data)
        assert fast.inventory(data).slide_count == 3, name


def test_thumbnail_is_absent_or_ambiguous(fp6_deck):
    removed = fp6_support.rewrite(
        fp6_deck,
        lambda i, b: None if i.filename == "docProps/thumbnail.jpeg" else (i, b),
    )
    assert fast.thumbnail(removed) is None
    for name in (
        "docProps/Thumbnail.jpeg",
        "docProps/thumbnail",
        "docProps/thumbnail.",
        "docProps/sub/thumbnail.jpeg",
    ):
        assert fast.thumbnail(fp6_support.with_extra(removed, {name: b"x"})) is None, (
            name
        )
    other = fp6_support.with_extra(fp6_deck, {"docProps/thumbnail.png": b"png"})
    with pytest.raises(fast.ParseError):
        fast.thumbnail(other)
    assert fast.metadata(other).title == "FP6"
    only = fp6_support.with_extra(removed, {"docProps/thumbnail.png": b"png"})
    assert fast.thumbnail(only) == b"png"
    assert [m.partname for m in fast.inventory(only).media] == [
        m.partname for m in fast.inventory(fp6_deck).media
    ]


def test_a_duplicated_thumbnail_member_is_ambiguous(fp6_deck):
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        doubled = fp6_support.with_extra(fp6_deck, {"docProps/thumbnail.jpeg": b"two"})
    with pytest.raises(fast.ParseError):
        fast.thumbnail(doubled)


def test_a_selected_member_named_twice_is_a_parse_error(fp6_deck):
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        doubled = fp6_support.with_extra(fp6_deck, {"ppt/extra/clip.png": b"again"})
    with pytest.raises(fast.ParseError):
        fast.inventory(doubled)


def test_inventory_works_in_a_fresh_interpreter(fp6_deck):
    code = (
        "import sys; from rusty_pptx import fast; "
        "print(fast.inventory(sys.argv[1]).slide_count)"
    )
    done = subprocess.run(
        [support.sys.executable, "-I", "-c", code, str(fp6_deck)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip() == "3"
