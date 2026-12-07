"""Round-1 review findings of T16, each pinned by running the same calls on python-pptx 1.0.2
(installed beside rusty_pptx in the development environment) and on rusty_pptx."""

from __future__ import annotations

import gc
import hashlib
import importlib
import io
import re
import threading
import time
import warnings
import weakref
import zipfile

import pptx
import pytest
import rusty_pptx

DECK = "tests/corpus/upstream/sld-slides.pptx"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
BOTH = pytest.mark.parametrize("pkg", [pptx, rusty_pptx], ids=["upstream", "ours"])


def strip(text):
    return re.sub(r"0x[0-9a-f]+", "0x?", str(text))


def result(call):
    try:
        return ("ok", call())
    except Exception as exc:  # noqa: BLE001
        return ("raised", type(exc).__name__, strip(exc))


def same(call):
    expected, actual = result(lambda: call(pptx)), result(lambda: call(rusty_pptx))
    assert actual == expected
    return expected


def sp_count(prs):
    return [
        len(part._element.xpath("//p:sp"))
        for part in (rel.target_part for rel in prs.part.rels.values())
        if str(part.partname).startswith("/ppt/slides/")
    ]


def test_placeholder_failure_timing_and_partial_edits():
    def lazy_filter(M):
        p = M.Presentation()
        layout = p.slide_layouts[0]
        layout._element.xpath(".//p:ph")[0].set("idx", "bad")
        return len(list(layout.iter_cloneable_placeholders()))

    def partial_edit(M):
        p = M.Presentation()
        layout = p.slide_layouts[0]
        layout._element.xpath(".//p:ph")[1].set("type", "bad")
        try:
            p.slides.add_slide(layout)
        except ValueError as exc:
            return [type(exc).__name__, strip(exc), sp_count(p)]
        return ["no error", sp_count(p)]

    assert same(lazy_filter) == ("ok", 2)
    assert same(partial_edit)[1][2] == [1]


def test_add_slide_with_foreign_layout():
    def run(M):
        a, b = M.Presentation(), M.Presentation()
        layout = b.slide_layouts[0]
        s = a.slides.add_slide(layout)
        return [len(a.slides), s.slide_layout is layout, str(s.part.partname)]

    assert same(run) == ("ok", [1, True, "/ppt/slides/slide1.xml"])


def test_slide_part_new_none_layout():
    def run(M):
        parts = __import__(M.__name__ + ".parts.slide", fromlist=["SlidePart"])
        uri = __import__(M.__name__ + ".opc.packuri", fromlist=["PackURI"])
        part = parts.SlidePart.new(
            uri.PackURI("/ppt/slides/slide1.xml"), M.Presentation().part.package, None
        )
        return len(part.rels)

    assert same(run) == ("ok", 1)


def test_collection_iterator_closes_after_error():
    def run(M):
        p = M.Presentation()
        for _ in range(2):
            p.slides.add_slide(p.slide_layouts[6])
        p.slides._sldIdLst[0].set(R + "id", "rId999")
        iterator = iter(p.slides)
        steps = [result(lambda: next(iterator)) for _ in range(3)]
        again = iter(p.slides)
        return [steps, result(lambda: next(again))]

    expected = same(run)
    steps = expected[1][0]
    assert steps[0][:2] == ("raised", "KeyError")
    assert steps[1][:2] == ("raised", "StopIteration")


def test_placeholder_shape_id_preserves_large_integer():
    def run(M):
        p = M.Presentation()
        slide = p.slides.add_slide(p.slide_layouts[6])
        slide._element.xpath(".//p:cNvPr")[0].set("id", str(2**127 - 1))
        slide.shapes.clone_placeholder(
            next(p.slide_layouts[0].iter_cloneable_placeholders())
        )
        return slide._element.xpath(".//p:cNvPr/@id")

    ids = same(run)[1]
    assert str(2**127) in ids


def test_member_parity_of_the_slide_xml_classes():
    def run(M):
        p = M.Presentation(DECK)
        lst = p.slides._sldIdLst
        out = [lst._next_id]
        out.append(lst.add_sldId("rId77").get(R + "id"))
        out.append(lst._next_id)
        slide = p.slides[0]
        el = slide._element
        out.append(el.bg)
        out.append(el.spTree.tag)
        out.append(el._childTnLst)
        out.append(el.get_or_add_childTnLst().tag)
        out.append(el._childTnLst.tag)
        tn = el.get_or_add_childTnLst()
        out.append(tn._next_cTn_id)
        tn.add_video(5)
        tn.add_video(6)
        out.append(tn._next_cTn_id)
        out.append(strip(el.xml))
        out.append(el._add_childTnLst().tag)
        c_sld = el.xpath("./p:cSld")[0]
        out.append(c_sld.get_or_add_bgPr().tag)
        out.append(el.bg.tag)
        out.append(c_sld._change_to_noFill_bg().tag)
        out.append(strip(el.xml))
        layout = p.slide_layouts[0]._element
        out.append(layout.spTree.tag)
        out.append(p.slide_master._element.spTree.tag)
        return [str(x) for x in out]

    same(run)


@pytest.mark.parametrize(
    "case",
    [
        lambda M: M.Presentation(DECK).slides._sldIdLst.add_sldId(),
        lambda M: M.Presentation(DECK).slides._sldIdLst.add_sldId("a", "b"),
        lambda M: (
            M.Presentation(DECK)
            .slides[0]
            ._element.get_or_add_childTnLst()
            .add_video("x")
        ),
        lambda M: (
            M.Presentation(DECK).slides[0]._element.get_or_add_childTnLst().add_video()
        ),
    ],
    ids=["no-arg", "two-args", "video-str-id", "video-no-id"],
)
def test_member_errors_match(case):
    same(lambda M: case(M))


def test_foreign_slide_message_matches_upstream():
    def run(M):
        a, b = M.Presentation(DECK), M.Presentation(DECK)
        return a.slides.index(b.slides[0])

    outcome = same(run)
    assert outcome[0] == "raised"
    assert "<pptx.slide.Slide object at 0x?>" in outcome[2]


def imp(M, path, name):
    return getattr(importlib.import_module(M.__name__ + "." + path), name)


def saved(p):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        stream = io.BytesIO()
        p.save(stream)
    with zipfile.ZipFile(io.BytesIO(stream.getvalue())) as z:
        members = [
            (i.filename, hashlib.sha256(z.read(i)).hexdigest()) for i in z.infolist()
        ]
    return [members, sorted({str(w.message) for w in caught})]


def named(call):
    return result(call)


@pytest.mark.parametrize("distinct", [False, True], ids=["colliding", "distinct"])
@pytest.mark.parametrize("layout", [0, 6])
def test_foreign_layout_save_and_graph(layout, distinct):
    def run(M):
        a, b = M.Presentation(), M.Presentation()
        if distinct:
            uri = imp(M, "opc.packuri", "PackURI")
            for part in b.part.package.iter_parts():
                part.partname = uri("/foreign" + str(part.partname))
        foreign = b.slide_layouts[layout]
        s = a.slides.add_slide(foreign)
        return [
            s.slide_layout is foreign,
            any(part is foreign.part for part in a.part.package.iter_parts()),
            len(list(a.part.package.iter_parts())),
            named(lambda: s.part.rels.xml.decode()),
            named(lambda: saved(a)),
            named(lambda: [str(p.partname) for p in a.part.package.iter_parts()]),
        ]

    outcome = same(run)
    assert outcome[0] == "ok" and outcome[1][1] is True


def test_foreign_part_follows_later_changes_in_its_own_package():
    def run(M):
        a, b = M.Presentation(), M.Presentation()
        uri = imp(M, "opc.packuri", "PackURI")
        for part in b.part.package.iter_parts():
            part.partname = uri("/foreign" + str(part.partname))
        foreign = b.slide_layouts[0]
        a.slides.add_slide(foreign)
        first = saved(a)
        foreign.name = "renamed after relating"
        foreign.part.partname = uri("/foreign/ppt/slideLayouts/renamed.xml")
        return [first, named(lambda: saved(a))]

    same(run)


@pytest.mark.parametrize("foreign", [False, True], ids=["own", "foreign"])
def test_generic_part_target(foreign):
    def run(M):
        p = M.Presentation()
        part_cls, uri = imp(M, "opc.package", "Part"), imp(M, "opc.packuri", "PackURI")
        rt = imp(M, "opc.constants", "RELATIONSHIP_TYPE")
        other = M.Presentation() if foreign else p
        target = part_cls(
            uri("/extra/foo.bin"),
            "application/octet-stream",
            other.part.package,
            b"abc",
        )
        rid = p.part.relate_to(target, rt.SLIDE_LAYOUT)
        again = p.part.relate_to(target, rt.SLIDE_LAYOUT)
        return [
            rid == again,
            p.part.related_part(rid) is target,
            p.part.part_related_by(rt.SLIDE_LAYOUT) is target,
            named(lambda: any(part is target for part in p.part.package.iter_parts())),
            named(lambda: p.part.rels.xml.decode()),
            named(lambda: saved(p)),
        ]

    same(run)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.test/a",
        "rusty-pptx:ordinary/docs",
        "rusty-pptx:foreign-part/docs",
        "rusty-pptx:foreign-part/",
        "rusty-pptx:foreign-part/object/1",
    ],
)
def test_external_target_with_foreign_marker_prefix(url):
    def run(M):
        p = M.Presentation()
        rt = imp(M, "opc.constants", "RELATIONSHIP_TYPE")
        rid = p.part.relate_to(url, rt.HYPERLINK, is_external=True)
        again = p.part.relate_to(url, rt.HYPERLINK, is_external=True)
        rel = p.part.rels[rid]
        return [
            rid == again,
            rel.is_external,
            rel.target_ref,
            named(lambda: p.part.rels.xml.decode()),
            named(lambda: saved(p)),
        ]

    assert same(run)[0] == "ok"


@pytest.mark.parametrize("target", [None, 7, object])
def test_non_part_targets_fail_where_upstream_fails(target):
    def run(M):
        p = M.Presentation()
        rt = imp(M, "opc.constants", "RELATIONSHIP_TYPE")
        t = object() if target is object else target
        rid = p.part.relate_to(t, rt.SLIDE_LAYOUT)
        rel = p.part.rels[rid]
        return [
            len(p.part.rels),
            rel.is_external,
            named(lambda: rel.target_part),
            named(lambda: rel.target_ref),
            named(lambda: p.part.related_part(rid)),
            named(lambda: list(p.part.package.iter_parts())),
            named(lambda: p.part.rels.xml),
            named(lambda: saved(p)),
        ]

    same(run)


@pytest.mark.parametrize("mode", ["cloneable", "placeholders"])
@pytest.mark.parametrize("change", ["remove-ph", "append", "remove-shape", "none"])
def test_cloneable_iterator_rechecks_placeholder_membership(mode, change):
    def run(M):
        p = M.Presentation()
        layout = p.slide_layouts[0]
        it = (
            iter(layout.placeholders)
            if mode == "placeholders"
            else layout.iter_cloneable_placeholders()
        )
        next(it)
        sp = layout._element.xpath("./p:cSld/p:spTree/p:sp")[1]
        if change == "remove-ph":
            ph = sp.xpath(".//p:ph")[0]
            ph.getparent().remove(ph)
        elif change == "append":
            tree = layout._element.xpath("./p:cSld/p:spTree")[0]
            tree.append(imp(M, "oxml", "parse_xml")(str(sp.xml)))
        elif change == "remove-shape":
            sp.getparent().remove(sp)
        return result(lambda: [shape.element.tag for shape in it])

    same(run)


def test_collection_iterator_reentry_raises_like_a_running_generator():
    def run(M):
        p = M.Presentation()
        for _ in range(2):
            p.slides.add_slide(p.slide_layouts[6])
        it = iter(p.slides)
        real = p.part.related_slide
        seen = []

        def relate(rid):
            if not seen:
                seen.append("entered")
                seen.append(result(lambda: next(it).slide_id))
            return real(rid)

        p.part.related_slide = relate
        first = next(it).slide_id
        return [first, seen[1], [s.slide_id for s in it]]

    outcome = same(run)
    assert outcome[1][1][:2] == ("raised", "ValueError")


def test_second_relationship_of_a_type_after_a_non_part_target_asserts():
    class Equal:
        def __eq__(self, other):
            return True

        __hash__ = None

    def run(M):
        rt = imp(M, "opc.constants", "RELATIONSHIP_TYPE")
        p = M.Presentation()
        a, b = Equal(), Equal()
        return [
            named(lambda: p.part.relate_to(a, rt.SLIDE_LAYOUT)),
            named(lambda: p.part.relate_to(b, rt.SLIDE_LAYOUT)),
            named(lambda: p.part.relate_to(a, rt.SLIDE_LAYOUT)),
            named(lambda: p.part.relate_to(p.part, rt.SLIDE_LAYOUT)),
            named(
                lambda: p.part.relate_to(
                    "https://x.test", rt.HYPERLINK, is_external=True
                )
            ),
            len(p.part.rels),
        ]

    same(run)


def test_foreign_graph_shares_mutations_and_saves_both_packages():
    def run(M):
        a, b = M.Presentation(), M.Presentation()
        uri = imp(M, "opc.packuri", "PackURI")
        part_cls = imp(M, "opc.package", "Part")
        rt = imp(M, "opc.constants", "RELATIONSHIP_TYPE")
        for part in b.part.package.iter_parts():
            part.partname = uri("/foreign" + str(part.partname))
        layout = b.slide_layouts[6]
        opaque = part_cls(
            uri("/foreign/extra/data.bin"),
            "application/octet-stream",
            b.part.package,
            b"one",
        )
        b.part.relate_to(opaque, rt.CUSTOM_XML)
        layout.part.relate_to(opaque, rt.CUSTOM_XML)
        slide = a.slides.add_slide(layout)
        before = [saved(a), saved(b)]
        layout.name = "changed before a.save"
        opaque.blob = b"two"
        before_save = [saved(a), saved(b)]
        graph = list(a.part.package.iter_parts())
        by_a = next(part for part in graph if part is layout.part)
        opaque_by_a = next(part for part in graph if part is opaque)
        by_a._element.set("review-name", "edited through a")
        opaque_by_a.blob = b"three"
        opaque_by_a.partname = uri("/foreign/extra/renamed.bin")
        layout.part.relate_to(
            "https://example.test/review", rt.HYPERLINK, is_external=True
        )
        after_save = [saved(a), saved(b)]
        return [
            slide.slide_layout is layout,
            by_a is layout.part,
            opaque_by_a is opaque,
            b.slide_layouts[6]._element.get("review-name"),
            opaque.blob,
            before,
            before_save,
            after_save,
        ]

    assert same(run)[0] == "ok"


def test_object_target_cycle_is_garbage_collected():
    class Target:
        pass

    def run(M):
        def setup():
            p = M.Presentation()
            target = Target()
            target.part = p.part
            ref = weakref.ref(target)
            rt = imp(M, "opc.constants", "RELATIONSHIP_TYPE")
            p.part.relate_to(target, rt.CUSTOM_XML)
            return ref

        ref = setup()
        gc.collect()
        return ref() is None

    assert same(run) == ("ok", True)


def test_foreign_target_ref_tracks_rename_before_first_read():
    def run(M):
        a, b = M.Presentation(), M.Presentation()
        uri = imp(M, "opc.packuri", "PackURI")
        layout = b.slide_layouts[6]
        slide = a.slides.add_slide(layout)
        rel = next(iter(slide.part.rels.values()))
        layout.part.partname = uri("/elsewhere/layout.xml")
        first = [str(rel.target_partname), rel.target_ref]
        layout.part.partname = uri("/elsewhere/later.xml")
        return [first, str(rel.target_partname), rel.target_ref, saved(a), saved(b)]

    assert same(run)[0] == "ok"


def detached(M, kind, access):
    a, b = M.Presentation(), M.Presentation()
    layout = b.slide_layouts[6]
    slide = a.slides.add_slide(layout)
    foreign_ref = weakref.ref(layout.part)
    layout_rid = next(iter(slide.part.rels))
    if access:
        assert slide.part.rels[layout_rid].target_part is layout.part
    own_rid = next(
        rid for rid, rel in a.part.rels.items() if rel.target_part is slide.part
    )
    a.slides._sldIdLst.remove(a.slides._sldIdLst[0])
    if kind == "part-drop":
        a.part.drop_rel(own_rid)
    else:
        a.part.rels.pop(own_rid)
    target = slide.part.related_part(layout_rid)
    return [
        target is layout.part,
        type(target).__name__,
        target.package is b.part.package,
        foreign_ref() is not None,
    ]


@pytest.mark.parametrize("access", [False, True])
@pytest.mark.parametrize("kind", ["part-drop", "pop"])
def test_detached_slide_preserves_uncached_foreign_layout(kind, access):
    ours, theirs = detached(rusty_pptx, kind, access), detached(pptx, kind, access)
    assert ours[:3] == theirs[:3] == [True, "SlideLayoutPart", True]


def concurrent(M, read_first=False):
    a, b = M.Presentation(), M.Presentation()
    uri = imp(M, "opc.packuri", "PackURI")
    part_cls = imp(M, "opc.package", "Part")
    sentinel = part_cls(
        uri("/extra/sentinel.bin"),
        "application/octet-stream",
        b.part.package,
        bytes(range(256)) * 4096,
    )
    target = part_cls(
        uri("/extra/target.bin"), "application/octet-stream", b.part.package, b"target"
    )
    b.part.relate_to(sentinel, "urn:sentinel")
    b.part.relate_to(target, "urn:target")
    a.part.relate_to(sentinel, "urn:sentinel")
    stop = threading.Event()
    errors, failures = [], []
    ready = [threading.Event(), threading.Event()]
    counts = {"save": 0, "pop": 0, "link": 0}

    def saver():
        try:
            while not stop.is_set():
                a.save(io.BytesIO())
                counts["save"] += 1
                ready[0].set()
        except BaseException as e:  # noqa: BLE001
            errors.append(["save", type(e).__name__, str(e)])
            ready[0].set()

    def popper():
        try:
            while not stop.is_set():
                rid = a.part.relate_to(
                    "https://example.test/", "urn:external", is_external=True
                )
                if read_first:
                    a.part.rels[rid]
                a.part.rels.pop(rid)
                counts["pop"] += 1
                ready[1].set()
                time.sleep(0.0001)
        except BaseException as e:  # noqa: BLE001
            errors.append(["pop", type(e).__name__, str(e)])
            ready[1].set()

    threads = [
        threading.Thread(target=saver, daemon=True),
        threading.Thread(target=popper, daemon=True),
    ]
    for t in threads:
        t.start()
    assert all(e.wait(2) for e in ready)
    try:
        for i in range(150):
            rid = a.part.relate_to(target, "urn:target")
            got = a.part.related_part(rid)
            if got is not target:
                failures.append([i, type(got).__name__, got.package is b.part.package])
                break
            counts["link"] += 1
            a.part.rels.pop(rid)
            time.sleep(0.0001)
    except BaseException as e:  # noqa: BLE001
        errors.append(["link", type(e).__name__, str(e)])
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=2)
    assert all(not t.is_alive() for t in threads), "worker did not stop"
    assert counts["save"] > 0 and counts["pop"] > 0
    return errors, failures


def reused_rid(M):
    a, b = M.Presentation(), M.Presentation()
    uri = imp(M, "opc.packuri", "PackURI")
    part_cls = imp(M, "opc.package", "Part")
    target = part_cls(
        uri("/extra/target.bin"), "application/octet-stream", b.part.package, b"t"
    )
    rels = a.part.rels
    rid = a.part.relate_to("https://example.test/", "urn:external", is_external=True)
    old = rels[rid]
    popped = rels.pop(rid)
    again = a.part.relate_to(target, "urn:target")
    new = rels[again]
    return [
        popped is old,
        again == rid,
        new is not old,
        new.is_external,
        new.target_part is target,
        rels.pop(again) is new,
    ]


def test_a_popped_rid_handed_out_again_reaches_the_new_relationship():
    # python-pptx 1.0.2 probe (this input): [True, True, True, False, True, True]
    expected = [True, True, True, False, True, True]
    assert reused_rid(rusty_pptx) == reused_rid(pptx) == expected


def test_concurrent_pop_does_not_lose_a_live_foreign_target():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert concurrent(rusty_pptx) == concurrent(pptx) == ([], [])


def test_concurrent_pop_of_a_read_relationship_does_not_lose_a_live_foreign_target():
    # the cached object of a relationship that was read before the pop is what the removed
    # flag guards; python-pptx 1.0.2 gives ([], []) here too
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ours = concurrent(rusty_pptx, read_first=True)
        assert ours == concurrent(pptx, read_first=True) == ([], [])
