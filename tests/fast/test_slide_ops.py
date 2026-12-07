"""`fast.select_slides`, `fast.split` and `fast.merge`: the slides, links and parts each output
holds, against what the sources hold, read by `fast.parse`, by ZIP and XML readers that share no
code with the writer, and by both compatible readers."""

from __future__ import annotations

import hashlib
import os
import pathlib
import random
import re
import subprocess
import sys

import pytest
import rusty_pptx
from rusty_pptx import fast

from tests import fp8_support
from tests.fast import slide_support as ss
from tests.fast import support

SEED = 20261207


@pytest.fixture(scope="session")
def decks(tmp_path_factory):
    return ss.build_decks(tmp_path_factory.mktemp("slide-decks"))


@pytest.fixture(scope="session")
def src_trees(decks):
    return {name: ss.oracle_source(path) for name, path in decks.items()}


def digest(path) -> str:
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def slide_part(tree, i):
    return tree["slides"][i]["partname"]


def planned(tree, picks):
    return ss.planned_tree([tree], [picks])


def reopens(path, count):
    assert len(rusty_pptx.Presentation(str(path)).slides) == count
    verdict = subprocess.run(
        [
            support.oracle_python(),
            "-I",
            "-c",
            f"from pptx import Presentation; print(len(Presentation({str(path)!r}).slides))",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert int(verdict.stdout) == count


def select(decks, tmp_path, name, picks, label="out"):
    dst = tmp_path / f"{label}.pptx"
    report = fast.select_slides(decks[name], dst, picks)
    return dst, report


def check_raw_payloads(src, dst, *, removed: set, rewritten: set) -> int:
    """`dst` holds the members of `src` less `removed`, and every one not in `rewritten` as the
    source stored it: method, CRC, sizes and compressed bytes."""
    before = fp8_support.raw_members(src)
    after = fp8_support.raw_members(dst)
    assert removed | rewritten <= set(before)
    untouched = set(before) - removed - rewritten
    assert set(after) == untouched | rewritten
    assert sorted(n for n in untouched if after[n] != before[n]) == []
    return len(untouched)


NOT_CARRIED = {"ppt/viewProps.xml", "docProps/thumbnail.jpeg"}
ALWAYS_REWRITTEN = {
    "[Content_Types].xml",
    "_rels/.rels",
    "ppt/presentation.xml",
    "ppt/_rels/presentation.xml.rels",
    "docProps/app.xml",
}


# -- select ----------------------------------------------------------------------------------


def test_select_everything_keeps_every_slide_and_part(decks, src_trees, tmp_path):
    src = decks["base"]
    before = digest(src)
    dst, report = select(decks, tmp_path, "base", range(7))
    assert digest(src) == before
    tree = src_trees["base"]
    expected = planned(tree, range(7))
    ss.assert_output(dst, expected)
    assert report.indices == tuple(range(7))
    assert report.slide_ids == tuple(s["slide_id"] for s in tree["slides"])
    assert report.dropped_links == ()
    assert report.omitted_metadata == ("view-state", "thumbnail", "app-slide-inventory")
    assert report.dst == str(dst)
    package = ss.Pkg(dst)
    counts = ss.check_package(package)
    assert counts["rels"] > 40 and counts["references"] > 10
    old = ss.Pkg(src)
    assert set(package.parts()) == set(old.parts()) - {
        "/ppt/viewProps.xml",
        "/docProps/thumbnail.jpeg",
    }
    members = len(ss.read_members(src))
    kept = check_raw_payloads(src, dst, removed=NOT_CARRIED, rewritten=ALWAYS_REWRITTEN)
    assert kept == members - len(NOT_CARRIED | ALWAYS_REWRITTEN) > 40
    ss.assert_oracle_reads(dst, expected)


def test_select_reorders_and_keeps_ids_and_stored_names(decks, src_trees, tmp_path):
    tree = src_trees["base"]
    picks = [6, 3, 0]
    dst, report = select(decks, tmp_path, "base", picks)
    ss.assert_output(dst, planned(tree, picks))
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert package.slides() == [slide_part(tree, i) for i in picks]
    assert package.slide_ids() == [tree["slides"][i]["slide_id"] for i in picks]
    assert report.slide_ids == tuple(package.slide_ids())
    ss.assert_oracle_reads(dst, planned(tree, picks))


def test_select_drops_links_to_missing_slides_and_reports_each_once(
    decks, src_trees, tmp_path
):
    tree = src_trees["base"]
    picks = [1]
    dst, report = select(decks, tmp_path, "base", picks)
    src = ss.Pkg(decks["base"])
    gone = tree["slides"][0]["partname"]
    rid = [r for r, _, t, _ in src.rels(slide_part(tree, 1)) if t == gone]
    assert len(rid) == 1
    assert report.dropped_links == ((0, slide_part(tree, 1), rid[0], gone),)
    ss.assert_output(dst, planned(tree, picks))
    package = ss.Pkg(dst)
    ss.check_package(package)
    xml = package.xml(slide_part(tree, 1))
    links = [e for e in xml.iter(ss.A + "hlinkClick")]
    assert len(links) == 1 and links[0].get("action") == "ppaction://hlinksldjump"
    assert package.related(slide_part(tree, 1), ss.RT_SLIDE) == [slide_part(tree, 1)]


def test_select_drops_a_link_held_by_the_notes_slide(decks, src_trees, tmp_path):
    tree = src_trees["base"]
    picks = [2, 0]
    dst, report = select(decks, tmp_path, "base", picks)
    notes = "/ppt/notesSlides/notesSlide1.xml"
    target = slide_part(tree, 4)
    assert [d[1:] for d in report.dropped_links] == [
        (notes, report.dropped_links[0][2], target)
    ]
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert list(package.xml(notes).iter(ss.A + "hlinkClick")) == []
    assert package.related(notes, ss.RT_SLIDE) == [slide_part(tree, 2)]
    ss.assert_output(dst, planned(tree, picks))


def test_only_the_parts_that_lost_a_link_are_rewritten(decks, tmp_path):
    dst, report = select(decks, tmp_path, "base", [0, 1, 2, 3, 5, 6])
    assert [d[1] for d in report.dropped_links] == ["/ppt/notesSlides/notesSlide1.xml"]
    gone = {"ppt/slides/slide5.xml", "ppt/slides/_rels/slide5.xml.rels"}
    edited = {
        "ppt/notesSlides/notesSlide1.xml",
        "ppt/notesSlides/_rels/notesSlide1.xml.rels",
    }
    sets = {"removed": NOT_CARRIED | gone, "rewritten": ALWAYS_REWRITTEN | edited}
    assert check_raw_payloads(decks["base"], dst, **sets) > 40
    sets["rewritten"] = ALWAYS_REWRITTEN
    with pytest.raises(AssertionError):
        check_raw_payloads(decks["base"], dst, **sets)


def test_select_keeps_links_among_retained_slides(decks, src_trees, tmp_path):
    tree = src_trees["base"]
    picks = [2, 0, 4]
    dst, report = select(decks, tmp_path, "base", picks)
    assert report.dropped_links == ()
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert package.related(slide_part(tree, 0), ss.RT_SLIDE) == [slide_part(tree, 2)]
    notes = "/ppt/notesSlides/notesSlide1.xml"
    assert package.related(notes, ss.RT_SLIDE).count(slide_part(tree, 4)) == 1
    ss.assert_output(dst, planned(tree, picks))


def test_select_keeps_shared_media_once_and_the_chart_workbook(
    decks, src_trees, tmp_path
):
    tree = src_trees["base"]
    dst, _ = select(decks, tmp_path, "base", [1, 2, 3])
    package = ss.Pkg(dst)
    ss.check_package(package)
    images = [p for p in package.parts() if p.startswith("/ppt/media/")]
    assert images == ["/ppt/media/image1.png"]
    holders = [
        s
        for s in package.slides()
        if "/ppt/media/image1.png" in package.related(s, ss.RT_IMAGE)
    ]
    assert len(holders) == 2
    (chart,) = [p for p in package.parts() if p.startswith("/ppt/charts/chart")]
    (workbook,) = package.related(chart, ss.RT_PACKAGE)
    old = ss.Pkg(decks["base"])
    assert package.members[workbook[1:]] == old.members[workbook[1:]]
    ss.assert_output(dst, planned(tree, [1, 2, 3]))


def test_select_of_a_deck_without_notes_leaves_the_notes_master_out(decks, tmp_path):
    dst, _ = select(decks, tmp_path, "base", [3, 4])
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert not [p for p in package.parts() if "notes" in p.lower()]
    assert package.xml(package.presentation()).find(ss.P + "notesMasterIdLst") is None


def test_select_keeps_the_notes_master_for_retained_notes(decks, tmp_path):
    dst, _ = select(decks, tmp_path, "base", [6])
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert "/ppt/notesMasters/notesMaster1.xml" in package.parts()
    assert "/ppt/notesSlides/notesSlide2.xml" in package.parts()
    assert "/ppt/notesSlides/notesSlide1.xml" not in package.parts()


def test_select_of_nothing_writes_a_deck_without_slides(decks, tmp_path):
    dst, report = select(decks, tmp_path, "base", [])
    assert report.indices == report.slide_ids == report.dropped_links == ()
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert package.slides() == []
    assert not [p for p in package.parts() if "/slides/" in p]
    assert fast.parse(dst).slides == ()
    assert len(rusty_pptx.Presentation(str(dst)).slides) == 0


def test_select_output_is_deterministic(decks, tmp_path):
    a, _ = select(decks, tmp_path, "base", [5, 1, 3], "a")
    b, _ = select(decks, tmp_path, "base", [5, 1, 3], "b")
    assert a.read_bytes() == b.read_bytes()


def test_selection_properties_over_seeded_subsets(decks, src_trees, tmp_path):
    rng = random.Random(SEED)
    tree = src_trees["base"]
    subsets = [[], list(range(7)), list(reversed(range(7))), [0], [6], [3]]
    while len(subsets) < 20:
        size = rng.randint(1, 7)
        subsets.append(rng.sample(range(7), size))
    for at, picks in enumerate(subsets):
        label = f"seed {SEED} subset {picks}"
        dst, report = select(decks, tmp_path, "base", picks, f"p{at}")
        ss.assert_output(dst, planned(tree, picks))
        package = ss.Pkg(dst)
        ss.check_package(package)
        assert len(set(package.slide_ids())) == len(picks), label
        assert report.slide_ids == tuple(
            tree["slides"][i]["slide_id"] for i in picks
        ), label
        if len(picks) > 1:
            inner = rng.sample(range(len(picks)), rng.randint(1, len(picks)))
            again = tmp_path / f"p{at}-again.pptx"
            fast.select_slides(dst, again, inner)
            composed = tmp_path / f"p{at}-composed.pptx"
            fast.select_slides(decks["base"], composed, [picks[i] for i in inner])
            expected = planned(tree, [picks[i] for i in inner])
            ss.assert_output(again, expected)
            ss.assert_output(composed, expected)


@pytest.mark.parametrize("bad", [[1, 1], [0, 2, 0]])
def test_select_rejects_a_repeated_index(decks, tmp_path, bad):
    with pytest.raises(ValueError):
        fast.select_slides(decks["base"], tmp_path / "x.pptx", bad)
    assert not (tmp_path / "x.pptx").exists()


@pytest.mark.parametrize("bad", [[-1], [7], [0, 99], [2**70]])
def test_select_rejects_an_index_out_of_range(decks, tmp_path, bad):
    with pytest.raises(IndexError):
        fast.select_slides(decks["base"], tmp_path / "x.pptx", bad)
    assert not (tmp_path / "x.pptx").exists()


@pytest.mark.parametrize("bad", [[True], [1.0], ["1"], [None], 5, [[1]]])
def test_select_rejects_indices_that_are_not_ints(decks, tmp_path, bad):
    with pytest.raises(TypeError):
        fast.select_slides(decks["base"], tmp_path / "x.pptx", bad)


def test_select_reads_a_generator_once_and_calls_each_index_once(decks, tmp_path):
    calls = []

    class Index:
        def __init__(self, n):
            self.n = n

        def __index__(self):
            calls.append(self.n)
            return self.n

    seen = []

    def gen():
        for n in (2, Index(0), Index(5)):
            seen.append(n)
            yield n

    report = fast.select_slides(decks["base"], tmp_path / "x.pptx", gen())
    assert report.indices == (2, 0, 5)
    assert len(seen) == 3
    assert calls == [0, 5]


@pytest.mark.parametrize("kind", [RuntimeError, TypeError, OverflowError, KeyError])
def test_an_error_raised_by_index_is_the_callers_own(decks, tmp_path, kind):
    error = kind("from __index__")

    class Broken:
        def __index__(self):
            raise error

    with pytest.raises(kind) as caught:
        fast.select_slides(decks["base"], tmp_path / "x.pptx", [Broken()])
    assert caught.value is error
    assert not (tmp_path / "x.pptx").exists()


def test_an_index_that_answers_beyond_64_bits_is_out_of_range(decks, tmp_path):
    class Huge:
        def __index__(self):
            return 2**70

    with pytest.raises(IndexError):
        fast.select_slides(decks["base"], tmp_path / "x.pptx", [Huge()])


def test_select_names_follow_os_errors(decks, tmp_path):
    with pytest.raises(FileNotFoundError):
        fast.select_slides(tmp_path / "missing.pptx", tmp_path / "x.pptx", [0])
    with pytest.raises(IsADirectoryError):
        fast.select_slides(tmp_path, tmp_path / "x.pptx", [0])
    existing = tmp_path / "there.pptx"
    existing.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        fast.select_slides(decks["base"], existing, [0])
    assert existing.read_bytes() == b"keep"
    with pytest.raises(FileNotFoundError):
        fast.select_slides(decks["base"], tmp_path / "no" / "x.pptx", [0])
    copy_of = tmp_path / "copy.pptx"
    copy_of.write_bytes(decks["base"].read_bytes())
    with pytest.raises(FileExistsError):
        fast.select_slides(copy_of, copy_of, [0])
    assert copy_of.read_bytes() == decks["base"].read_bytes()


def test_select_accepts_pathlike_and_str(decks, tmp_path):
    report = fast.select_slides(
        str(decks["base"]), os.fspath(tmp_path / "s.pptx"), (0,)
    )
    assert report.dst == str(tmp_path / "s.pptx")
    with pytest.raises(TypeError):
        fast.select_slides(os.fsencode(decks["base"]), tmp_path / "t.pptx", [0])
    with pytest.raises(TypeError):
        fast.select_slides(decks["base"], 5, [0])


def python_creates(path, make) -> int | None:
    """The errno CPython gets creating `path`, or None when the filesystem allows the name."""
    try:
        make(path)
    except OSError as error:
        return error.errno
    return None


def test_a_missing_path_with_surrogate_escapes_is_reported_as_given(decks, tmp_path):
    gone = os.path.join(tmp_path, os.fsdecode(b"missing_\xff.pptx"))
    deep = os.path.join(gone, "out.pptx")
    out = tmp_path / "x.pptx"
    for call, named in (
        (lambda: fast.select_slides(gone, out, [0]), gone),
        (lambda: fast.split(gone, tmp_path / "d"), gone),
        (lambda: fast.merge([gone], out), gone),
        (lambda: fast.select_slides(decks["base"], deep, [0]), deep),
        (lambda: fast.merge([decks["base"]], deep), deep),
        (lambda: fast.split(decks["base"], deep), deep),
    ):
        with pytest.raises(FileNotFoundError) as caught:
            call()
        assert caught.value.filename == named
    assert not out.exists()


def test_a_name_with_surrogate_escapes_behaves_as_it_does_for_python(decks, tmp_path):
    """APFS refuses a name that is not UTF-8; ext4 stores it. Either way FAST agrees with
    CPython about the same str."""
    name = os.path.join(tmp_path, os.fsdecode(b"deck_\xff.pptx"))
    refused = python_creates(name, lambda p: open(p, "xb").close())
    if refused is None:
        os.unlink(name)
        report = fast.select_slides(decks["base"], name, [0])
        assert report.dst == name and os.path.exists(name)
        again = fast.merge([name], tmp_path / "from-it.pptx")
        assert again.slide_count == 1
        parts = os.path.join(tmp_path, os.fsdecode(b"parts_\xff"))
        split = fast.split(name, parts)
        assert [one.dst for one in split.outputs] == [
            os.path.join(parts, "slide-0001.pptx")
        ]
        return
    for call in (
        lambda: fast.select_slides(decks["base"], name, [0]),
        lambda: fast.merge([decks["base"]], name),
        lambda: fast.split(decks["base"], name),
    ):
        with pytest.raises(OSError) as caught:
            call()
        assert (caught.value.errno, caught.value.filename) == (refused, name)


def test_a_signed_or_macro_enabled_deck_is_refused_before_output(tmp_path):
    macro = support.REPO / "tests" / "corpus" / "upstream" / "act-props.pptm"
    dst = tmp_path / "x.pptx"
    with pytest.raises(fast.ParseError):
        fast.select_slides(macro, dst, [0])
    assert not dst.exists()
    signed = tmp_path / "signed.pptx"
    members = ss.read_members(
        support.REPO / "tests" / "corpus" / "upstream" / "minimal.pptx"
    )
    root = (
        members["_rels/.rels"]
        .decode()
        .replace(
            "</Relationships>",
            '<Relationship Id="rId99" Type="http://schemas.openxmlformats.org/package/2006/relationships/digital-signature/origin" Target="_xmlsignatures/origin.sigs"/></Relationships>',
        )
    )
    members["_rels/.rels"] = root.encode()
    ss.rewrite_members(
        support.REPO / "tests" / "corpus" / "upstream" / "minimal.pptx", signed, members
    )
    with pytest.raises(fast.ParseError):
        fast.select_slides(signed, dst, [])
    assert not dst.exists()


def test_not_a_package_and_a_torn_package_raise_parse_error(decks, tmp_path):
    junk = tmp_path / "junk.pptx"
    junk.write_bytes(b"not a zip")
    with pytest.raises(fast.ParseError):
        fast.select_slides(junk, tmp_path / "x.pptx", [])
    members = ss.read_members(decks["base"])
    rels = "ppt/slides/_rels/slide2.xml.rels"
    members[rels] = members[rels].replace(b"../media/image1.png", b"../media/gone.png")
    torn = tmp_path / "torn.pptx"
    ss.rewrite_members(decks["base"], torn, members)
    with pytest.raises(fast.ParseError, match="gone.png"):
        fast.select_slides(torn, tmp_path / "x.pptx", [1])
    assert not (tmp_path / "x.pptx").exists()
    fast.select_slides(torn, tmp_path / "ok.pptx", [3])


def test_a_relationship_listed_twice_is_refused(decks, tmp_path):
    members = ss.read_members(decks["base"])
    rels = "ppt/slides/_rels/slide2.xml.rels"
    members[rels] = members[rels].replace(b'Id="rId2"', b'Id="rId1"', 1)
    twice = tmp_path / "twice.pptx"
    ss.rewrite_members(decks["base"], twice, members)
    with pytest.raises(fast.ParseError, match="twice"):
        fast.select_slides(twice, tmp_path / "x.pptx", [1])


def test_comments_and_their_authors_survive_a_selection(decks, src_trees, tmp_path):
    commented = ss.with_comments(decks["base"], tmp_path / "commented.pptx", slide=2)
    dst = tmp_path / "out.pptx"
    fast.select_slides(commented, dst, [1, 3])
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert "/ppt/comments/comment1.xml" in package.parts()
    assert package.related(package.presentation(), ss.RT_AUTHORS) == [
        "/ppt/commentAuthors.xml"
    ]
    assert package.members["ppt/comments/comment1.xml"] == ss.COMMENTS
    left = tmp_path / "left.pptx"
    fast.select_slides(commented, left, [3])
    assert "/ppt/comments/comment1.xml" not in ss.Pkg(left).parts()
    assert "/ppt/commentAuthors.xml" in ss.Pkg(left).parts()


def test_custom_xml_and_item_props_are_copied_unchanged(decks, tmp_path):
    custom = ss.with_custom_xml(decks["base"], tmp_path / "custom.pptx")
    dst = tmp_path / "out.pptx"
    fast.select_slides(custom, dst, [1])
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert package.members["customXml/item1.xml"] == ss.CUSTOM_ITEM
    assert package.members["customXml/itemProps1.xml"] == ss.item_props(
        "{11111111-1111-1111-1111-111111111111}"
    )


def test_a_stale_slide_inventory_view_state_and_extensions_are_cleared(decks, tmp_path):
    members = ss.read_members(decks["base"])
    pres = members["ppt/presentation.xml"].decode()
    pres = pres.replace(
        "</p:presentation>",
        '<p:extLst><p:ext uri="{521415D9-36F7-43E2-AB2F-B90AF26B5E84}"><p:sectionLst xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main"/></p:ext></p:extLst></p:presentation>',
    ).replace(
        "<p:sldSz",
        '<p:custShowLst><p:custShow name="a" id="0"><p:sldLst/></p:custShow></p:custShowLst><p:sldSz',
        1,
    )
    members["ppt/presentation.xml"] = pres.encode()
    members["ppt/presProps.xml"] = members["ppt/presProps.xml"].replace(
        b"</p:presentationPr>",
        b'<p:showPr><p:present/><p:sldRg st="2" end="3"/></p:showPr></p:presentationPr>',
    )
    shown = tmp_path / "shows.pptx"
    ss.rewrite_members(decks["base"], shown, members)
    dst = tmp_path / "out.pptx"
    report = fast.select_slides(shown, dst, [0, 1])
    assert report.omitted_metadata == (
        "custom-shows",
        "presentation-extensions",
        "view-state",
        "thumbnail",
        "app-slide-inventory",
    )
    package = ss.Pkg(dst)
    ss.check_package(package)
    xml = package.xml(package.presentation())
    assert xml.find(ss.P + "custShowLst") is None and xml.find(ss.P + "extLst") is None
    assert b"sldRg" not in package.members["ppt/presProps.xml"]
    assert b"<Slides>" not in package.members["docProps/app.xml"]
    assert b"TitlesOfParts" not in package.members["docProps/app.xml"]
    assert (
        package.members["docProps/core.xml"]
        == ss.Pkg(decks["base"]).members["docProps/core.xml"]
    )


@pytest.mark.parametrize(
    "scheme",
    ["ppaction://", "ppaction&#x3A;//", "&#112;paction://"],
    ids=["plain", "escaped-colon", "escaped-first-letter"],
)
def test_custom_show_actions_are_removed(decks, tmp_path, scheme):
    members = ss.read_members(decks["base"])
    pres = (
        members["ppt/presentation.xml"]
        .decode()
        .replace(
            "<p:sldSz",
            '<p:custShowLst><p:custShow name="a" id="0"><p:sldLst/></p:custShow></p:custShowLst><p:sldSz',
            1,
        )
    )
    members["ppt/presentation.xml"] = pres.encode()
    slide = members["ppt/slides/slide5.xml"].decode()
    slide = slide.replace(
        'action="ppaction://hlinkshowjump?jump=nextslide"',
        f'action="{scheme}customshow?id=0&amp;return=true"',
    )
    assert "customshow" in slide
    members["ppt/slides/slide5.xml"] = slide.encode()
    custom = tmp_path / "custom-show.pptx"
    ss.rewrite_members(decks["base"], custom, members)
    dst = tmp_path / "out.pptx"
    report = fast.select_slides(custom, dst, [4])
    assert "custom-shows" in report.omitted_metadata
    actions = [
        link.get("action")
        for link in ss.Pkg(dst).xml("/ppt/slides/slide5.xml").iter(ss.A + "hlinkClick")
    ]
    assert [a for a in actions if a and "customshow" in a] == []


def test_a_removed_link_used_by_another_construct_is_refused(decks, tmp_path):
    members = ss.read_members(decks["base"])
    slide = members["ppt/slides/slide2.xml"].decode()
    rid = next(
        r
        for r, _, t, _ in ss.Pkg(decks["base"]).rels("/ppt/slides/slide2.xml")
        if t == "/ppt/slides/slide1.xml"
    )
    slide = slide.replace(
        "</p:spTree>",
        f'<p:extLst xmlns:r="{ss.R[1:-1]}"><p:ext uri="x" r:id="{rid}"/></p:extLst></p:spTree>',
        1,
    )
    members["ppt/slides/slide2.xml"] = slide.encode()
    held = tmp_path / "held.pptx"
    ss.rewrite_members(decks["base"], held, members)
    with pytest.raises(ValueError, match="still used"):
        fast.select_slides(held, tmp_path / "x.pptx", [1])
    assert not (tmp_path / "x.pptx").exists()


# -- split -----------------------------------------------------------------------------------


def test_split_writes_one_deck_per_slide_in_source_order(decks, src_trees, tmp_path):
    dest = tmp_path / "parts"
    report = fast.split(decks["base"], dest)
    tree = src_trees["base"]
    assert len(report.outputs) == 7
    assert sorted(p.name for p in dest.iterdir()) == [
        f"slide-{n:04d}.pptx" for n in range(1, 8)
    ]
    for at, one in enumerate(report.outputs):
        assert one.dst == str(dest / f"slide-{at + 1:04d}.pptx")
        assert one.indices == (at,)
        ss.assert_output(one.dst, planned(tree, [at]))
        ss.check_package(ss.Pkg(one.dst))
    total = sum(len(one.dropped_links) for one in report.outputs)
    assert total == 3
    ss.assert_oracle_reads(report.outputs[3].dst, planned(tree, [3]))


def test_split_of_a_deck_without_slides_makes_an_empty_directory(decks, tmp_path):
    empty, _ = select(decks, tmp_path, "base", [], "empty")
    dest = tmp_path / "none"
    report = fast.split(empty, dest)
    assert report.outputs == ()
    assert dest.is_dir() and list(dest.iterdir()) == []


def test_split_refuses_an_existing_destination_and_a_missing_parent(decks, tmp_path):
    with pytest.raises(FileExistsError):
        fast.split(decks["base"], tmp_path)
    with pytest.raises(FileNotFoundError):
        fast.split(decks["base"], tmp_path / "a" / "b")
    with pytest.raises(FileNotFoundError):
        fast.split(tmp_path / "missing.pptx", tmp_path / "d")
    assert not (tmp_path / "d").exists()


def test_split_names_use_at_least_four_digits_and_widen(tmp_path):
    from rusty_pptx import _native  # noqa: F401  # the module is imported to prove the wheel

    src = support.DECK300
    dest = tmp_path / "wide"
    report = fast.split(src, dest)
    names = sorted(p.name for p in dest.iterdir())
    assert len(report.outputs) == len(names) == 300
    assert names[0] == "slide-0001.pptx" and names[-1] == "slide-0300.pptx"


RESOURCE_PROBE = """
import resource, signal, sys
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
limit = int(sys.argv[1])
resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
from rusty_pptx import fast
try:
    fast.split(sys.argv[2], sys.argv[3])
except OSError as error:
    print("OSError", error.errno)
    sys.exit(0)
print("no error")
"""


def test_a_failing_sink_removes_what_split_created(decks, tmp_path):
    report = fast.split(decks["base"], tmp_path / "ok")
    sizes = [pathlib.Path(one.dst).stat().st_size for one in report.outputs]
    limit = (sorted(sizes)[-2] + max(sizes)) // 2
    assert min(sizes) < limit < max(sizes)
    dest = tmp_path / "failing"
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            RESOURCE_PROBE,
            str(limit),
            str(decks["base"]),
            str(dest),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("OSError"), done.stdout
    assert not dest.exists()


# -- merge -----------------------------------------------------------------------------------

BASE_PARTS = {i: f"/ppt/slides/slide{i + 1}.xml" for i in range(7)}


WORKBOOK = "/ppt/embeddings/Microsoft_Excel_Sheet{}.xlsx"


def other_rename(offset):
    """Where the slides, notes, picture, chart and workbook of `other` land after `base`."""
    return {
        "/ppt/slides/slide1.xml": f"/ppt/slides/slide{offset + 1}.xml",
        "/ppt/slides/slide2.xml": f"/ppt/slides/slide{offset + 2}.xml",
        "/ppt/slides/slide3.xml": f"/ppt/slides/slide{offset + 3}.xml",
        "/ppt/slides/slide4.xml": f"/ppt/slides/slide{offset + 4}.xml",
        "/ppt/notesSlides/notesSlide1.xml": "/ppt/notesSlides/notesSlide3.xml",
        "/ppt/media/image1.png": "/ppt/media/image2.png",
        "/ppt/charts/chart1.xml": "/ppt/charts/chart2.xml",
        WORKBOOK.format(1): WORKBOOK.format(2),
    }


def test_merge_concatenates_decks_and_reuses_an_identical_family(
    decks, src_trees, tmp_path
):
    base, other = src_trees["base"], src_trees["other"]
    dst = tmp_path / "m.pptx"
    report = fast.merge([decks["base"], decks["other"]], dst)
    ids = list(range(256, 256 + 11))
    expected = ss.planned_tree(
        [base, other], [range(7), range(4)], renames=[{}, other_rename(7)], merge=True
    )
    ss.assert_output(dst, expected)
    assert (report.source_slide_counts, report.slide_count) == ((7, 4), 11)
    assert (report.masters_reused, report.layouts_reused) == (1, 11)
    assert report.dropped_links == ()
    assert report.omitted_metadata == (
        "view-state",
        "thumbnail",
        "app-slide-inventory",
        "later-deck-metadata",
    )
    package = ss.Pkg(dst)
    counts = ss.check_package(package)
    assert counts["backlinks"] == 11 + 3
    assert package.slide_ids() == ids
    assert len(package.masters()) == 1
    assert [p for p in package.parts() if p.startswith("/ppt/media/")] == [
        "/ppt/media/image1.png",
        "/ppt/media/image2.png",
    ]
    workbooks = sorted(p for p in package.parts() if p.endswith(".xlsx"))
    assert workbooks == [
        "/ppt/embeddings/Microsoft_Excel_Sheet1.xlsx",
        "/ppt/embeddings/Microsoft_Excel_Sheet2.xlsx",
    ]
    for name, source in (("Sheet1", "base"), ("Sheet2", "other")):
        old = ss.Pkg(decks[source])
        assert (
            package.members[f"ppt/embeddings/Microsoft_Excel_{name}.xlsx"]
            == old.members["ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"]
        )
    ss.assert_oracle_reads(dst, expected)


def layout_ids_blanked(xml: bytes) -> bytes:
    """A master as written, without the layout ids a merge renumbers."""
    return re.sub(rb'(<p:sldLayoutId\b[^>]*?) id="\d+"', rb"\1", xml)


def test_merge_keeps_distinct_families_apart_and_counts_none_reused(
    decks, src_trees, tmp_path
):
    for name in ("theme", "geometry"):
        dst = tmp_path / f"{name}.pptx"
        report = fast.merge([decks["base"], decks[name]], dst)
        assert (report.masters_reused, report.layouts_reused) == (0, 0), name
        package = ss.Pkg(dst)
        ss.check_package(package)
        first, second = package.masters()
        assert package.related(first, ss.RT_THEME) != package.related(
            second, ss.RT_THEME
        )
        themes = [package.members[t[1:]] for t in package.related(second, ss.RT_THEME)]
        assert len(themes) == 1
        source = ss.Pkg(decks[name])
        assert layout_ids_blanked(package.members[second[1:]]) == layout_ids_blanked(
            source.members[source.masters()[0][1:]]
        )
        slides = support.candidate_tree(fast.parse(dst))["slides"]
        later = slides[-1]
        assert later["layout_partname"] in package.layouts(second)
        assert len(slides) == 7 + len(src_trees[name]["slides"])


def test_merge_gives_a_later_slide_the_geometry_of_its_own_layout(
    decks, src_trees, tmp_path
):
    dst = tmp_path / "m.pptx"
    fast.merge([decks["base"], decks["geometry"]], dst)
    slides = support.candidate_tree(fast.parse(dst))["slides"]
    moved = slides[7]["shapes"][0]
    assert (moved["left"], moved["top"]) == (914400 * 2, 914400 * 2)
    plain = slides[0]["shapes"][0]
    assert (plain["left"], plain["top"]) != (moved["left"], moved["top"])
    assert slides[0]["layout_name"] == slides[7]["layout_name"]
    assert slides[0]["layout_partname"] != slides[7]["layout_partname"]


def test_merge_matches_a_family_stored_under_other_member_paths(
    decks, src_trees, tmp_path
):
    dst = tmp_path / "m.pptx"
    report = fast.merge([decks["base"], decks["moved"]], dst)
    assert (report.masters_reused, report.layouts_reused) == (1, 11)
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert package.masters() == ["/ppt/slideMasters/slideMaster1.xml"]
    assert not [
        p for p in package.parts() if "slideLayout2" in p and p.endswith("0.xml")
    ]
    slides = support.candidate_tree(fast.parse(dst))["slides"]
    assert slides[7]["layout_partname"] == "/ppt/slideLayouts/slideLayout2.xml"
    assert slides[8]["layout_partname"] == "/ppt/slideLayouts/slideLayout7.xml"


def test_merge_of_a_deck_with_itself_renames_every_collision(
    decks, src_trees, tmp_path
):
    dst = tmp_path / "twice.pptx"
    report = fast.merge([decks["base"], decks["base"]], dst)
    assert report.slide_count == 14 and (
        report.masters_reused,
        report.layouts_reused,
    ) == (1, 11)
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert package.slides() == [f"/ppt/slides/slide{n}.xml" for n in range(1, 15)]
    lower = [n.lower() for n in package.names]
    assert len(lower) == len(set(lower))
    base = src_trees["base"]
    rename = {
        f"/ppt/slides/slide{n}.xml": f"/ppt/slides/slide{n + 7}.xml"
        for n in range(1, 8)
    }
    rename.update(
        {
            "/ppt/notesSlides/notesSlide1.xml": "/ppt/notesSlides/notesSlide3.xml",
            "/ppt/notesSlides/notesSlide2.xml": "/ppt/notesSlides/notesSlide4.xml",
            "/ppt/media/image1.png": "/ppt/media/image2.png",
            "/ppt/charts/chart1.xml": "/ppt/charts/chart2.xml",
            WORKBOOK.format(1): WORKBOOK.format(2),
        }
    )
    expected = ss.planned_tree(
        [base, base], [range(7)] * 2, renames=[{}, rename], merge=True
    )
    ss.assert_output(dst, expected)
    ss.assert_oracle_reads(dst, expected)
    assert len(package.related(package.presentation(), ss.RT_NOTES_MASTER)) == 1
    again = tmp_path / "again.pptx"
    fast.merge([decks["base"], decks["base"]], again)
    assert again.read_bytes() == dst.read_bytes()


def test_merge_of_one_deck_matches_selecting_everything(decks, src_trees, tmp_path):
    dst = tmp_path / "one.pptx"
    report = fast.merge([decks["other"]], dst)
    assert report.source_slide_counts == (4,) and report.omitted_metadata[-1:] != (
        "later-deck-metadata",
    )
    ss.check_package(ss.Pkg(dst))
    expected = ss.planned_tree([src_trees["other"]], [range(4)], merge=True)
    ss.assert_output(dst, expected)
    ss.assert_oracle_reads(dst, expected)


def test_merge_keeps_a_jump_inside_the_deck_it_came_from(decks, src_trees, tmp_path):
    dst = tmp_path / "m.pptx"
    fast.merge([decks["base"], decks["other"]], dst)
    package = ss.Pkg(dst)
    last = "/ppt/slides/slide11.xml"
    assert package.related(last, ss.RT_SLIDE) == ["/ppt/slides/slide8.xml"]
    assert (
        package.related("/ppt/slides/slide2.xml", ss.RT_SLIDE).count(
            "/ppt/slides/slide1.xml"
        )
        == 1
    )


def test_merge_rejects_what_it_cannot_carry(decks, tmp_path):
    with pytest.raises(ValueError):
        fast.merge([], tmp_path / "x.pptx")
    assert not (tmp_path / "x.pptx").exists()
    with pytest.raises(ValueError, match="source 2"):
        fast.merge([decks["base"], decks["wide"]], tmp_path / "x.pptx")
    assert not (tmp_path / "x.pptx").exists()
    with pytest.raises(TypeError):
        fast.merge(decks["base"], tmp_path / "x.pptx")
    with pytest.raises(TypeError):
        fast.merge([1], tmp_path / "x.pptx")
    with pytest.raises(FileNotFoundError):
        fast.merge([decks["base"], tmp_path / "gone.pptx"], tmp_path / "x.pptx")
    existing = tmp_path / "e.pptx"
    existing.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        fast.merge([decks["base"]], existing)
    assert existing.read_bytes() == b"keep"


def test_merge_refuses_a_second_deck_with_a_different_notes_master(decks, tmp_path):
    members = ss.read_members(decks["other"])
    members["ppt/notesMasters/notesMaster1.xml"] += b"<!--a different notes master-->"
    changed = tmp_path / "notes.pptx"
    ss.rewrite_members(decks["other"], changed, members)
    with pytest.raises(ValueError, match="notes master"):
        fast.merge([decks["base"], changed], tmp_path / "x.pptx")
    assert not (tmp_path / "x.pptx").exists()
    dst = tmp_path / "notes-first.pptx"
    with pytest.raises(ValueError, match="notes master"):
        fast.merge([changed, decks["base"]], dst)
    kept = tmp_path / "no-notes.pptx"
    fast.merge([decks["base"], decks["theme"]], kept)
    ss.check_package(ss.Pkg(kept))


def test_merge_notes_master_comes_from_the_first_deck_that_needs_one(decks, tmp_path):
    members = ss.read_members(decks["base"])
    dst = tmp_path / "late.pptx"
    plain, _ = select(decks, tmp_path, "base", [3, 4], "plain")
    fast.merge([plain, decks["other"]], dst)
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert package.related(package.presentation(), ss.RT_NOTES_MASTER) == [
        "/ppt/notesMasters/notesMaster1.xml"
    ]
    assert len(package.related(package.presentation(), ss.RT_NOTES_MASTER)) == 1
    assert members


def test_merge_comments_stay_with_the_first_deck_only(decks, tmp_path):
    commented = ss.with_comments(decks["base"], tmp_path / "c.pptx", slide=2)
    dst = tmp_path / "ok.pptx"
    fast.merge([commented, decks["other"]], dst)
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert package.members["ppt/comments/comment1.xml"] == ss.COMMENTS
    assert package.related(package.presentation(), ss.RT_AUTHORS) == [
        "/ppt/commentAuthors.xml"
    ]
    with pytest.raises(ValueError, match="source 2"):
        fast.merge([decks["other"], commented], tmp_path / "bad.pptx")
    assert not (tmp_path / "bad.pptx").exists()
    members = ss.read_members(commented)
    members["ppt/slides/_rels/slide2.xml.rels"] = members[
        "ppt/slides/_rels/slide2.xml.rels"
    ].replace(
        ss.RT_COMMENTS.encode(),
        b"http://schemas.microsoft.com/office/2018/10/relationships/comments",
    )
    members["[Content_Types].xml"] = members["[Content_Types].xml"].replace(
        ss.CT_COMMENTS.encode(), b"application/vnd.ms-powerpoint.comments+xml"
    )
    modern = tmp_path / "modern.pptx"
    ss.rewrite_members(commented, modern, members)
    with pytest.raises(ValueError, match="modern comments"):
        fast.merge([modern, decks["other"]], tmp_path / "bad2.pptx")


def test_merge_custom_xml_follows_the_first_deck_and_the_slides(decks, tmp_path):
    first = ss.with_custom_xml(decks["base"], tmp_path / "first.pptx")
    dst = tmp_path / "ok.pptx"
    fast.merge([first, decks["other"]], dst)
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert package.members["customXml/item1.xml"] == ss.CUSTOM_ITEM
    with pytest.raises(ValueError, match="custom XML"):
        fast.merge([decks["other"], first], tmp_path / "bad.pptx")
    on_slide = ss.with_custom_xml(
        decks["other"],
        tmp_path / "slide.pptx",
        owner="slide",
        slide=2,
        item_id="{22222222-2222-2222-2222-222222222222}",
    )
    both = tmp_path / "both.pptx"
    fast.merge([first, on_slide], both)
    package = ss.Pkg(both)
    ss.check_package(package)
    stores = sorted(
        p for p in package.parts() if re.fullmatch(r"/customXml/item\d+\.xml", p)
    )
    assert stores == ["/customXml/item1.xml", "/customXml/item2.xml"]
    clash = ss.with_custom_xml(
        decks["other"], tmp_path / "clash.pptx", owner="slide", slide=2
    )
    with pytest.raises(ValueError, match="conflicts"):
        fast.merge([first, clash], tmp_path / "bad2.pptx")


def test_merge_allocates_unique_master_and_layout_ids(decks, tmp_path):
    dst = tmp_path / "three.pptx"
    fast.merge([decks["base"], decks["theme"], decks["geometry"]], dst)
    package = ss.Pkg(dst)
    ss.check_package(package, expect_min_master_id=2**31)
    ids = [
        int(m.get("id"))
        for m in package.xml(package.presentation()).find(ss.P + "sldMasterIdLst")
    ]
    assert ids == sorted(ids) and len(ids) == 3


def test_merge_order_is_the_input_order(decks, tmp_path):
    dst = tmp_path / "rev.pptx"
    fast.merge([decks["other"], decks["base"]], dst)
    slides = support.candidate_tree(fast.parse(dst))["slides"]
    assert slides[0]["shapes"][0]["text_frame"]["paragraphs"][0]["text"] == "Other one"
    assert [s["slide_id"] for s in slides] == list(range(256, 256 + 11))


def test_merge_allocates_around_a_relationship_id_at_the_top_of_the_range(
    decks, tmp_path
):
    members = ss.read_members(decks["base"])
    last = ss.Pkg(decks["base"]).slides()[-1]
    (rid,) = [
        r
        for r, _, t, _ in ss.Pkg(decks["base"]).rels("/ppt/presentation.xml")
        if t == last
    ]
    top = f"rId{2**64 - 1}"
    for name, old, new in (
        ("ppt/presentation.xml", f'r:id="{rid}"', f'r:id="{top}"'),
        ("ppt/_rels/presentation.xml.rels", f'Id="{rid}"', f'Id="{top}"'),
    ):
        assert members[name].count(old.encode()) == 1
        members[name] = members[name].replace(old.encode(), new.encode())
    high = tmp_path / "high.pptx"
    ss.rewrite_members(decks["base"], high, members)
    dst = tmp_path / "m.pptx"
    fast.merge([high, decks["theme"]], dst)
    package = ss.Pkg(dst)
    ss.check_package(package)
    assert len(package.slides()) == 9 and len(package.masters()) == 2
    assert package.slides()[6] == last
    reopens(dst, 9)


def resized(src, dst, attributes: dict[str, str]):
    """`src` with `p:sldSz` and `p:notesSz` attributes written as given."""
    members = ss.read_members(src)
    xml = members["ppt/presentation.xml"].decode()
    for tag, written in attributes.items():
        xml, count = re.subn(rf"<p:{tag}\b[^>]*/>", f"<p:{tag} {written}/>", xml)
        assert count == 1, tag
    members["ppt/presentation.xml"] = xml.encode()
    ss.rewrite_members(src, dst, members)
    return dst


def test_merge_compares_page_sizes_as_numbers(decks, tmp_path):
    padded = resized(
        decks["other"],
        tmp_path / "padded.pptx",
        {
            "sldSz": 'cx="+009144000" cy=" 006858000 " type="screen4x3"',
            "notesSz": 'cx="+006858000" cy="09144000"',
        },
    )
    for at, order in enumerate(([decks["base"], padded], [padded, decks["base"]])):
        report = fast.merge(order, tmp_path / f"m{at}.pptx")
        assert report.slide_count == 11
        deck = fast.parse(tmp_path / f"m{at}.pptx")
        assert (deck.slide_width, deck.slide_height) == (9144000, 6858000)


def test_merge_still_refuses_notes_pages_of_another_size(decks, tmp_path):
    taller = resized(
        decks["other"],
        tmp_path / "taller.pptx",
        {"notesSz": 'cx="6858000" cy="9144001"'},
    )
    with pytest.raises(ValueError, match="notes pages"):
        fast.merge([decks["base"], taller], tmp_path / "x.pptx")
    assert not (tmp_path / "x.pptx").exists()


LOGO = b"\x89PNG\r\n\x1a\n-the-same-logo-bytes"


def with_logos(src, dst, logos: dict[str, str]):
    """`src` with the image `ppt/media/<name>` related from each master partname."""
    members = ss.read_members(src)
    for master, name in logos.items():
        rels = ss.Pkg(src).rels_name(master)
        members[rels] = ss.add_relationship(
            members, rels, "rId99", ss.RT_IMAGE, f"../media/{name}"
        )
        members[f"ppt/media/{name}"] = LOGO
    ss.rewrite_members(src, dst, members)
    return dst


def test_a_shared_dependency_is_never_matched_to_two_retained_parts(decks, tmp_path):
    two = tmp_path / "two.pptx"
    fast.merge([decks["base"], decks["theme"]], two)
    first, second = ss.Pkg(two).masters()
    apart = with_logos(
        two, tmp_path / "apart.pptx", {first: "logoA.png", second: "logoB.png"}
    )
    shared = with_logos(
        two, tmp_path / "shared.pptx", {first: "logo.png", second: "logo.png"}
    )
    dst = tmp_path / "m.pptx"
    report = fast.merge([apart, shared], dst)
    assert report.masters_reused == 1
    package = ss.Pkg(dst)
    ss.check_package(package)
    masters = package.masters()
    assert len(masters) == 3
    assert [package.related(m, ss.RT_IMAGE) for m in masters] == [
        ["/ppt/media/logoA.png"],
        ["/ppt/media/logoB.png"],
        ["/ppt/media/logoA.png"],
    ]
    slides = package.slides()
    (layout,) = package.related(slides[-1], ss.RT_LAYOUT)
    assert package.related(layout, ss.RT_MASTER) == [masters[2]]
    same = fast.merge([shared, shared], tmp_path / "same.pptx")
    assert same.masters_reused == 2
    reopens(dst, 18)


def test_a_notes_master_sharing_a_part_matched_elsewhere_is_refused(decks, tmp_path):
    master = "/ppt/slideMasters/slideMaster1.xml"
    notes = "/ppt/notesMasters/notesMaster1.xml"
    apart = with_logos(
        decks["base"], tmp_path / "apart.pptx", {master: "a.png", notes: "b.png"}
    )
    shared = with_logos(
        decks["other"], tmp_path / "shared.pptx", {master: "c.png", notes: "c.png"}
    )
    with pytest.raises(ValueError, match="notes master"):
        fast.merge([apart, shared], tmp_path / "x.pptx")
    assert not (tmp_path / "x.pptx").exists()
    alike = with_logos(
        decks["other"], tmp_path / "alike.pptx", {master: "d.png", notes: "e.png"}
    )
    report = fast.merge([apart, alike], tmp_path / "ok.pptx")
    assert report.masters_reused == 1
    ss.check_package(ss.Pkg(tmp_path / "ok.pptx"))


def test_merge_rejects_an_unsupported_input_before_it_creates_the_output(
    decks, tmp_path
):
    macro = support.REPO / "tests" / "corpus" / "upstream" / "act-props.pptm"
    taken = tmp_path / "taken.pptx"
    taken.write_bytes(b"keep")
    with pytest.raises(fast.ParseError, match="macro-enabled"):
        fast.merge([decks["base"], macro], taken)
    assert taken.read_bytes() == b"keep"


# -- the checks fail when the output is torn ---------------------------------------------------


def torn_copy(path, tmp_path, name, edit):
    members = ss.read_members(path)
    edit(members)
    out = tmp_path / name
    ss.rewrite_members(path, out, members)
    return out


def test_the_package_check_catches_a_wrong_layout_backlink(decks, tmp_path):
    dst = tmp_path / "m.pptx"
    fast.merge([decks["base"], decks["theme"]], dst)
    package = ss.Pkg(dst)
    second = package.masters()[1]
    layout = package.layouts(package.masters()[0])[0]
    rels = package.rels_name(layout)

    def edit(members):
        members[rels] = members[rels].replace(
            b"../slideMasters/slideMaster1.xml", b"../slideMasters/slideMaster2.xml"
        )

    torn = torn_copy(dst, tmp_path, "torn.pptx", edit)
    assert second in str(ss.Pkg(torn).rels(layout))
    ss.check_package(package)
    with pytest.raises(AssertionError):
        ss.check_package(ss.Pkg(torn))
    left = support.candidate_tree(fast.parse(dst))["slides"]
    right = support.candidate_tree(fast.parse(torn))["slides"]
    assert len(left) == len(right)


@pytest.mark.parametrize(
    "plant",
    [
        lambda xml: re.sub(rb"<p:notesMasterIdLst>.*?</p:notesMasterIdLst>", b"", xml),
        lambda xml: re.sub(rb'(<p:notesMasterId r:id=")[^"]+', rb"\1rId1", xml),
    ],
    ids=["unregistered", "registered-to-another-part"],
)
def test_the_package_check_catches_a_wrong_notes_master_registration(
    decks, tmp_path, plant
):
    dst = tmp_path / "notes.pptx"
    fast.select_slides(decks["base"], dst, [6])
    ss.check_package(ss.Pkg(dst))

    def edit(members):
        before = members["ppt/presentation.xml"]
        members["ppt/presentation.xml"] = plant(before)
        assert members["ppt/presentation.xml"] != before

    torn = torn_copy(dst, tmp_path, "torn.pptx", edit)
    with pytest.raises(AssertionError):
        ss.check_package(ss.Pkg(torn))


def test_the_package_check_catches_a_lost_workbook(decks, tmp_path):
    dst = tmp_path / "chart.pptx"
    fast.select_slides(decks["base"], dst, [3])
    package = ss.Pkg(dst)
    (chart,) = [p for p in package.parts() if p.startswith("/ppt/charts/chart")]
    (workbook,) = package.related(chart, ss.RT_PACKAGE)
    assert workbook in package.parts()

    def edit(members):
        members.pop(workbook[1:])

    torn = torn_copy(dst, tmp_path, "lost.pptx", edit)
    with pytest.raises(AssertionError):
        ss.check_package(ss.Pkg(torn))
    left = support.candidate_tree(fast.parse(dst))["slides"]
    right = support.candidate_tree(fast.parse(torn))["slides"]
    assert support.first_difference(left, right) is None


def test_the_tree_comparison_sees_a_misplaced_link(decks, src_trees, tmp_path):
    dst, _ = select(decks, tmp_path, "base", [1])
    wrong = ss.planned_tree([src_trees["base"]], [[1]])
    wrong["slides"] = planned(src_trees["base"], [1, 0])["slides"][:1]
    with pytest.raises(AssertionError):
        ss.assert_output(dst, wrong)


def test_the_tree_comparison_sees_a_defect_every_fast_reading_shares(
    decks, src_trees, tmp_path, monkeypatch
):
    dst, _ = select(decks, tmp_path, "base", range(7))
    read = support.candidate_tree

    def misread(deck):
        tree = read(deck)
        for node in support.walk(tree):
            if node.get("_") == "Run":
                node["text"] = node["text"].lower()
        return tree

    monkeypatch.setattr(support, "candidate_tree", misread)
    with pytest.raises(AssertionError, match="text"):
        ss.assert_output(dst, planned(src_trees["base"], range(7)))


# -- every corpus deck --------------------------------------------------------------------------

CORPUS = [p for p in support.inputs() if p.suffix == ".pptx" and p != support.DECK300]
REFUSED: set[str] = set()


def corpus_gate(tmp_path, select_slides):
    """Select every slide, and the last alone, of each corpus deck, and compare both outputs
    with what python-pptx reads in the source."""
    checked, refused, held = 0, {}, {}
    for at, path in enumerate(CORPUS):
        source = ss.oracle_source(path)
        count = len(source["slides"])
        dst = tmp_path / f"{at}.pptx"
        try:
            select_slides(path, dst, range(count))
        except fast.ParseError as error:
            refused[path.name] = str(error)
            continue
        diagnostics = support.candidate_tree(fast.parse(path))["diagnostics"]
        actual = ss.assert_output(dst, planned(source, range(count)), diagnostics)
        ss.check_package(ss.Pkg(dst))
        if count:
            one = tmp_path / f"{at}-one.pptx"
            select_slides(path, one, [count - 1])
            support.assert_same(
                support.candidate_tree(fast.parse(one)), planned(source, [count - 1])
            )
            ss.check_package(ss.Pkg(one))
        support.merge(held, support.counts(actual))
        checked += 1
    assert set(refused) == REFUSED, refused
    return checked, held


def test_selecting_from_every_corpus_deck_reads_as_python_pptx_reads_the_source(
    tmp_path,
):
    checked, held = corpus_gate(tmp_path, fast.select_slides)
    assert checked == len(CORPUS) - len(REFUSED) >= 81
    floors = {
        "slides": 200,
        "shapes": 370,
        "paragraphs": 340,
        "runs": 270,
        "notes present": 17,
        "pictures": 35,
        "tables": 15,
        "charts": 108,
        "non-None values": 800,
        "placeholder with geometry": 45,
        "hyperlinks": 2,
        "external relationships": 12,
    }
    assert {
        k: held.get(k, 0) for k, floor in floors.items() if held.get(k, 0) < floor
    } == {}


def test_the_corpus_gate_fails_when_the_decks_are_refused(tmp_path):
    def refuse(src, dst, indices):
        raise fast.ParseError("planted refusal")

    with pytest.raises(AssertionError, match="planted refusal"):
        corpus_gate(tmp_path, refuse)


def past_the_cap(item, cap):
    """Yields one item more than the cap, then fails: a reader that does not stop at the cap
    ends the test instead of growing without bound."""
    for n in range(cap + 1):
        yield item(n)
    raise AssertionError(f"read past the cap of {cap}")


def test_an_endless_iterable_is_refused_at_its_cap(decks, tmp_path):
    with pytest.raises(ValueError, match="slide indices"):
        fast.select_slides(
            decks["base"], tmp_path / "a.pptx", past_the_cap(lambda n: n, 1 << 22)
        )
    with pytest.raises(ValueError, match="source decks"):
        fast.merge(past_the_cap(lambda n: decks["base"], 4096), tmp_path / "b.pptx")
    assert not (tmp_path / "a.pptx").exists()
    assert not (tmp_path / "b.pptx").exists()
