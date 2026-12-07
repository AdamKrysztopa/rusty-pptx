"""Open + save against python-pptx 1.0.2 under the strict package comparator."""

from __future__ import annotations

import pathlib
import zipfile

import pytest

from tests.oracle.canon import compare

from .opcsupport import (
    CORPUS,
    PRIVATE_ENV,
    REPO,
    native,
    private_corpus,
    upstream_open,
    upstream_roundtrip,
    zip_members,
)

PRIVATE = private_corpus()
TYPED = {
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
    "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow.main+xml",
    "application/vnd.openxmlformats-package.core-properties+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slide+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml",
    "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
}


def assert_same_save(data: bytes):
    want = upstream_roundtrip(data)
    got = native()._pkg_roundtrip(data)
    diffs = compare(want, got)
    assert diffs == [], "\n".join(map(str, diffs[:20]))
    assert zip_members(got) == zip_members(want), "member names, order and bytes"
    return want, got


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: p.name)
def test_corpus_round_trip(path):
    assert_same_save(path.read_bytes())


def test_corpus_size():
    assert len(CORPUS) == 61


@pytest.mark.parametrize("path", PRIVATE, ids=lambda p: p.name)
def test_private_corpus_round_trip(path):
    assert_same_save(path.read_bytes())


def test_private_corpus_present_or_skipped_with_count():
    if not PRIVATE:
        pytest.skip(f"{PRIVATE_ENV} unset: 7 private decks skipped")
    assert len(PRIVATE) == 7


def typed_members(data: bytes) -> list[str]:
    pkg = upstream_open(data)
    return [str(p.partname)[1:] for p in pkg.iter_parts() if p.content_type in TYPED]


@pytest.mark.parametrize("path", CORPUS + PRIVATE, ids=lambda p: p.name)
def test_typed_parts_are_saved_as_blob_and_as_upstream(path):
    """Saved bytes of every typed XML part equal its `.blob` and python-pptx's saved bytes
    (python-pptx's `etree.tostring` output is deterministic), clean and after an edit."""
    data = path.read_bytes()
    want = dict(zip_members(upstream_roundtrip(data)))
    got = dict(zip_members(native()._pkg_roundtrip(data)))
    names = typed_members(data)
    assert names
    for name in names:
        assert got[name] == want[name], name
        assert native()._pkg_blob(data, "/" + name) == got[name], name
    for name in names[:3] + names[-3:]:
        blob, saved = native()._pkg_op(data, "touch", "/" + name, None)
        member = dict(zip_members(saved))[name]
        assert member == blob == want[name], name


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: p.name)
def test_parts_and_rels_walk_as_upstream(path):
    data = path.read_bytes()
    pkg = upstream_open(data)
    want = [
        (str(p.partname), p.content_type, type(p).__name__) for p in pkg.iter_parts()
    ]
    assert native()._pkg_parts(data) == want
    rels = []
    sources = {id(pkg._rels): "/"}
    sources.update({id(p._rels): str(p.partname) for p in pkg.iter_parts()})
    walk = []

    def walk_rels(owner, rels_obj, seen):
        for rel in rels_obj.values():
            walk.append((owner, rel))
            if rel.is_external or rel.target_part in seen:
                continue
            seen.add(rel.target_part)
            walk_rels(str(rel.target_part.partname), rel.target_part.rels, seen)

    walk_rels("/", pkg._rels, set())
    for owner, rel in walk:
        rels.append((owner, rel.rId, rel.reltype, rel.target_ref, rel.is_external))
    assert native()._pkg_rels(data) == rels


def test_repeated_saves_are_equal_and_stable():
    data = (REPO / "tests" / "corpus" / "upstream" / "ext-rels.pptx").read_bytes()
    once = native()._pkg_roundtrip(data)
    assert native()._pkg_roundtrip(data) == once
    twice = native()._pkg_roundtrip(once)
    assert compare(upstream_roundtrip(once), twice) == []


def test_saved_members_use_upstream_zip_layout():
    data = (REPO / "tests" / "corpus" / "upstream" / "minimal.pptx").read_bytes()
    import io

    with zipfile.ZipFile(io.BytesIO(native()._pkg_roundtrip(data))) as z:
        for info in z.infolist():
            assert info.compress_type == zipfile.ZIP_DEFLATED
            assert info.external_attr == 0o600 << 16
            assert info.date_time == (1980, 1, 1, 0, 0, 0)
            assert info.flag_bits == 0


def test_extracted_directory_round_trips(tmp_path: pathlib.Path):
    data = (REPO / "tests" / "corpus" / "upstream" / "ext-rels.pptx").read_bytes()
    for name, blob in zip_members(data):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
    import io

    from pptx.package import Package

    want = io.BytesIO()
    Package.open(str(tmp_path)).save(want)
    got = native()._pkg_roundtrip_path(str(tmp_path))
    assert compare(want.getvalue(), got) == []
