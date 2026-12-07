"""PackURI, partname allocation, drop_rel and blob semantics against python-pptx 1.0.2."""

from __future__ import annotations

import io
import random

import pytest

from tests.oracle.canon import compare

from .opcsupport import REPO, native, outcome, upstream_open

UP = REPO / "tests" / "corpus" / "upstream"
ALPHABET = [
    "/",
    "/",
    "a",
    "b",
    "slide",
    "1",
    "12",
    "0",
    ".",
    "..",
    ".",
    "_rels",
    "x.y",
    "",
    "é",
]


def random_uris(n: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    out = [
        "/",
        "/a",
        "//a",
        "///a",
        "/a/",
        "/.rels",
        "/a/..",
        "/a/./b",
        "/ppt/media/image007.png",
    ]
    for _ in range(n):
        out.append(
            "/" + "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 7)))
        )
    return out


def upstream_packuri(op, uri, arg=None):
    from pptx.opc.packuri import PackURI

    if op == "from_rel_ref":
        return str(PackURI.from_rel_ref(uri, arg))
    p = PackURI(uri)
    if op == "relative_ref":
        return p.relative_ref(arg)
    value = getattr(p, op)
    return str(value) if op == "rels_uri" else value


@pytest.mark.parametrize("seed", range(4))
def test_packuri_members_match(seed):
    uris = random_uris(300, seed)
    rng = random.Random(seed)
    for uri in uris:
        for op in ("baseURI", "ext", "filename", "idx", "membername", "rels_uri"):
            assert outcome(native()._packuri, op, uri) == outcome(
                upstream_packuri, op, uri
            ), (
                op,
                uri,
            )
        base = rng.choice(uris)
        ref = rng.choice(uris)[1:] if rng.random() < 0.7 else rng.choice(uris)
        assert outcome(native()._packuri, "from_rel_ref", base, ref) == outcome(
            upstream_packuri, "from_rel_ref", base, ref
        ), (base, ref)
        if uri != "/" and base != "":
            assert outcome(native()._packuri, "relative_ref", uri, base) == outcome(
                upstream_packuri, "relative_ref", uri, base
            ), (uri, base)


def test_packuri_constructor_errors():
    for bad in ["", "ppt/x", "x/"]:
        assert outcome(native()._packuri, "ext", bad) == outcome(
            upstream_packuri, "ext", bad
        )


DECKS = ["minimal.pptx", "sld-slides.pptx", "shp-picture.pptx", "shp-movie-props.pptx"]
TEMPLATES = [
    "/ppt/slides/slide%d.xml",
    "/ppt/slideLayouts/slideLayout%d.xml",
    "/ppt/media/image%d.png",
    "/ppt/charts/chart%d.xml",
    "/ppt/embeddings/Microsoft_Excel_Sheet%d.xlsx",
    "/ppt/x42/slide%d.xml",
    "/ppt/100%%/a%d.xml",
]


@pytest.mark.parametrize("deck", DECKS)
def test_partname_allocation(deck):
    data = (UP / deck).read_bytes()
    pkg = upstream_open(data)
    for tmpl in TEMPLATES:
        want = outcome(pkg.next_partname, tmpl)
        want = (want[0], str(want[1])) if want[0] == "ok" else want
        assert outcome(native()._pkg_op, data, "next_partname", tmpl, None) == want, (
            tmpl
        )
    for ext in ("png", "jpeg"):
        want = outcome(pkg.next_image_partname, ext)
        want = (want[0], str(want[1])) if want[0] == "ok" else want
        assert outcome(native()._pkg_op, data, "next_image_partname", ext, None) == want
    for ext in ("mp4", "mov"):
        want = outcome(pkg.next_media_partname, ext)
        want = (want[0], str(want[1])) if want[0] == "ok" else want
        assert outcome(native()._pkg_op, data, "next_media_partname", ext, None) == want


def rels_of(pkg, partname):
    if partname == "/":
        return pkg._rels
    return next(p for p in pkg.iter_parts() if p.partname == partname)._rels


@pytest.mark.parametrize("deck", ["minimal.pptx", "shp-picture.pptx", "ext-rels.pptx"])
def test_drop_rel(deck):
    data = (UP / deck).read_bytes()
    owners = ["/"] + [str(p.partname) for p in upstream_open(data).iter_parts()]
    checked = 0
    for owner in owners:
        for rid in list(rels_of(upstream_open(data), owner).keys()) + ["rId99"]:
            pkg = upstream_open(data)
            target = (
                pkg
                if owner == "/"
                else next(p for p in pkg.iter_parts() if p.partname == owner)
            )

            def drop(pkg=pkg, target=target, rid=rid):
                target.drop_rel(rid)
                out = io.BytesIO()
                pkg.save(out)
                return out.getvalue()

            want = outcome(drop)
            got = outcome(native()._pkg_op, data, "drop_rel", owner, rid.encode())
            if want[0] == "ok":
                assert got[0] == "ok", (owner, rid, got)
                assert compare(want[1], got[1]) == [], (owner, rid)
            else:
                assert got == want, (owner, rid)
            checked += 1
    assert checked > 10


def test_blob_read_and_write():
    data = (UP / "minimal.pptx").read_bytes()
    pkg = upstream_open(data)
    for part in pkg.iter_parts():
        name = str(part.partname)
        assert native()._pkg_blob(data, name) == part.blob, name
        fresh = upstream_open(data)
        target = next(p for p in fresh.iter_parts() if p.partname == name)

        def set_blob(fresh=fresh, target=target):
            target.blob = b"replaced"
            out = io.BytesIO()
            fresh.save(out)
            return out.getvalue()

        want = outcome(set_blob)
        got = outcome(native()._pkg_op, data, "set_blob", name, b"replaced")
        if want[0] == "ok":
            assert got[0] == "ok" and compare(want[1], got[1]) == [], name
        else:
            assert got == want, name
