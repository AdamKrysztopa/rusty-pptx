"""Add and delete shapes and slides over and over, sampling this process's memory (run by
test_churn.py, once per library).

    python -I tests/churn_child.py LIBRARY CYCLES EVERY [KIND...] [PLANT...] [deck=PATH] [without-gc]
    python -I tests/churn_child.py LIBRARY SLIDES 0 build-deck deck=PATH

Each cycle of a KIND leaves the live package as it found it: `slides-bare` adds an empty slide and
deletes it, `slides-full` does the same with a textbox holding text, `shapes` adds and deletes a
textbox on the one slide that stays, `attributes` sets and deletes 32 attributes of that
slide's element. `notes`, `chart`, `picture`, `movie` and `subclass` add a slide with one, or one
made by a `SlidePart` subclass, and delete it; `picture-shape` and `chart-shape` add one to the
slide that stays, remove its shape and drop its relationship; `foreign` relates a slide of a
second presentation, drops that relationship and deletes the slide there; `unrelated` asks the
package for an image and a media part and relates neither; `detached` adds a picture and a chart
to a slide that is deleted already. `loaded` opens the deck
`deck=PATH` names, made by `build-deck`, and each cycle deletes the oldest slide read from it.
Nothing replaces it: python-pptx's own footprint saws up and down by tens of MB when slides as
heavy are added after loaded ones go, and neither footprint falls by what the deletions free, so
this kind is also judged on what malloc has out afterwards. Naming none runs `slides-full` and `shapes`. A PLANT is a
fault the judge has to see: `leak` keeps 4 KiB per cycle, `retain-part` keeps one deleted slide's
part, `bloat` holds 64 MiB from the start. Prints one JSON line.
"""

from __future__ import annotations

import collections
import ctypes
import gc
import importlib
import importlib.util
import io
import json
import os
import pathlib
import resource
import sys

MOST_CYCLES = 100_000
MOST_DECK_SLIDES = 10_000
LOADED_MAX_CYCLES = 1000
CENSUS = (
    "SlidePart",
    "Slide",
    "SlideShapes",
    "_Relationships",
    "NotesSlidePart",
    "ChartPart",
    "EmbeddedXlsxPart",
    "ImagePart",
    "MediaPart",
    "Part",
)
SLIDE_KINDS = ("notes", "chart", "picture", "movie", "subclass")
OTHER_KINDS = (
    "picture-shape",
    "chart-shape",
    "foreign",
    "unrelated",
    "detached",
    "loaded",
)
KINDS = (
    "slides-bare",
    "slides-full",
    "shapes",
    "attributes",
    *SLIDE_KINDS,
    *OTHER_KINDS,
)
HEAVY = "\n".join(f"line {i} of a slide read from the file" for i in range(150))
BLOAT = 64 * 2**20


def module_by_path(name: str):
    """A module under tests/ by its file: the oracle interpreter runs with `-I`."""
    path = pathlib.Path(__file__).resolve().parent / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def delete_slide(prs, index: int) -> None:
    entry = prs.element.xpath("p:sldIdLst/p:sldId")[index]
    rid = entry.rId
    entry.getparent().remove(entry)
    prs.part.drop_rel(rid)


def slide_cycle(prs, layout, number: int, full: bool, retained: list | None) -> None:
    slide = prs.slides.add_slide(layout)
    if full:
        box = slide.shapes.add_textbox(0, 0, 100, 100)
        box.text_frame.text = f"cycle {number}"
    if retained is not None and not retained:
        retained.append(slide.part)
    delete_slide(prs, -1)


class Content:
    """What the kinds that add a picture, a chart, a film or another deck's slide share."""

    def __init__(self, library: str):
        def module(name: str):
            return importlib.import_module(f"{library}.{name}")

        dropped = module_by_path("kit/dropped_media.py")
        self.image = dropped.png(7, 64)
        self.video = bytes(range(256)) * 64
        self.data = module("chart.data").CategoryChartData()
        self.data.categories = ["a", "b", "c"]
        self.data.add_series("series", (1, 2, 3))
        self.bar = module("enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
        self.relationship = module("opc.constants").RELATIONSHIP_TYPE
        self.partname = module("opc.packuri").PackURI

        class Mine(module("parts.slide").SlidePart):
            pass

        self.subclass = Mine
        self.film = module("media").Video.from_blob(self.video, "video/mp4")
        self.pptx = importlib.import_module(library)
        self.other = None

    def picture(self, slide):
        return slide.shapes.add_picture(io.BytesIO(self.image), 0, 0)

    def chart(self, slide):
        return slide.shapes.add_chart(self.bar, 0, 0, 100, 100, self.data)

    def slide(self, prs, layout, kind: str, number: int) -> None:
        if kind == "subclass":
            name = self.partname("/ppt/slides/mine.xml")
            part = self.subclass.new(name, prs.part.package, layout.part)
            rid = prs.part.relate_to(part, self.relationship.SLIDE)
            prs.slides._sldIdLst.add_sldId(rid)
            return delete_slide(prs, -1)
        slide = prs.slides.add_slide(layout)
        if kind == "notes":
            slide.notes_slide.notes_text_frame.text = f"cycle {number}"
        elif kind == "chart":
            self.chart(slide)
        elif kind == "picture":
            self.picture(slide)
        else:
            slide.shapes.add_movie(
                io.BytesIO(self.video), 0, 0, 100, 100, mime_type="video/mp4"
            )
        return delete_slide(prs, -1)

    def shape(self, keep, kind: str) -> None:
        if kind == "picture-shape":
            element = self.picture(keep).element
            rid = element.blip_rId
        else:
            element = self.chart(keep).element
            rid = element.chart_rId
        element.getparent().remove(element)
        keep.part.drop_rel(rid)

    def unrelated(self, prs) -> None:
        """Parts the package makes that nothing ever relates."""
        package = prs.part.package
        package.get_or_add_image_part(io.BytesIO(self.image))
        package.get_or_add_media_part(self.film)

    def detached(self, prs, layout) -> None:
        """A picture and a chart added to a slide that is deleted already."""
        slide = prs.slides.add_slide(layout)
        delete_slide(prs, -1)
        self.picture(slide)
        self.chart(slide)

    def foreign(self, keep, number: int) -> None:
        if self.other is None:
            self.other = self.pptx.Presentation()
        theirs = self.other.slides.add_slide(self.other.slide_layouts[6])
        box = theirs.shapes.add_textbox(0, 0, 100, 100)
        box.text_frame.text = f"cycle {number}"
        extra = "http://example.test/extra"
        keep.part.drop_rel(keep.part.relate_to(theirs.part, extra))
        delete_slide(self.other, -1)


def build_deck(library: str, slides: int, path: str) -> None:
    """A deck of one empty slide and `slides` heavy ones after it."""
    prs = importlib.import_module(library).Presentation()
    prs.slides.add_slide(prs.slide_layouts[6])
    for _ in range(slides):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, 100, 100).text_frame.text = HEAVY
    prs.save(path)


def shape_cycle(keep, number: int) -> None:
    box = keep.shapes.add_textbox(0, 0, 100, 100)
    box.text_frame.text = f"cycle {number}"
    box.element.getparent().remove(box.element)


def attribute_cycle(element, number: int) -> None:
    # Enough that one slot kept per attribute set rises past the judge's flat line.
    names = [f"churn{i}" for i in range(32)]
    for name in names:
        element.set(name, str(number))
    for name in names:
        del element.attrib[name]


class Zones(ctypes.Structure):
    """macOS `malloc_statistics_t`."""

    _fields_ = [
        ("blocks", ctypes.c_uint),
        ("in_use", ctypes.c_size_t),
        ("most", ctypes.c_size_t),
        ("allocated", ctypes.c_size_t),
    ]


class Mallinfo(ctypes.Structure):
    """glibc `struct mallinfo2`."""

    _fields_ = [
        (name, ctypes.c_size_t)
        for name in (
            "arena",
            "ordblks",
            "smblks",
            "hblks",
            "hblkhd",
            "usmblks",
            "fsmblks",
            "uordblks",
            "fordblks",
            "keepcost",
        )
    ]


def malloc_in_use() -> int | None:
    """Bytes malloc has handed out and not had back, which a footprint does not show: an
    allocator keeps freed pages. Python's small objects are not malloc's. `None` where this
    has no measure: neither macOS nor a glibc with `mallinfo2`."""
    libc = ctypes.CDLL(None)
    if sys.platform == "darwin":
        zones = Zones()
        libc.malloc_zone_statistics(None, ctypes.byref(zones))
        return zones.in_use
    if sys.platform == "linux" and hasattr(libc, "mallinfo2"):
        libc.mallinfo2.restype = Mallinfo
        info = libc.mallinfo2()
        return info.uordblks + info.hblkhd
    return None


def live_objects() -> dict:
    counts = collections.Counter(type(o).__name__ for o in gc.get_objects())
    return {name: counts[name] for name in CENSUS}


def peak_rss() -> int:
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) << 10
    unit = 1 if sys.platform == "darwin" else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit


def main(argv: list) -> int:
    library, cycles, every = argv[1], int(argv[2]), int(argv[3])
    if argv[4:5] == ["build-deck"]:
        if not 1 <= cycles <= MOST_DECK_SLIDES:
            return 2
        build_deck(library, cycles, argv[5].removeprefix("deck="))
        return 0
    if not 1 <= cycles <= MOST_CYCLES or every < 1:
        print(f"refusing {cycles} cycles: 1 to {MOST_CYCLES}", file=sys.stderr)
        return 2
    named = set(argv[4:])
    deck = next((a.removeprefix("deck=") for a in named if a.startswith("deck=")), None)
    named = {a for a in named if not a.startswith("deck=")}
    unknown = named - {*KINDS, "leak", "retain-part", "bloat", "without-gc"}
    if unknown:
        print(f"unknown arguments {sorted(unknown)}", file=sys.stderr)
        return 2
    kinds = named & set(KINDS) or {"slides-full", "shapes"}
    measure = module_by_path("oracle/memory_cap.py")
    held = measure.footprint
    pptx = importlib.import_module(library)
    expected_source = os.environ.get("RUSTY_PPTX_CHURN_SOURCE_HASH")
    if expected_source and pptx._native.__source_hash__ != expected_source:
        print("the candidate wheel does not match the checkout", file=sys.stderr)
        return 2
    content = Content(library)
    if "loaded" in kinds:
        prs = pptx.Presentation(deck)
        # Each cycle takes one of the slides read, after the one that stays.
        assert cycles < len(prs.slides), "more cycles than slides to delete"
        layout = prs.slide_layouts[6]
        keep = prs.slides[0]
    else:
        prs = pptx.Presentation()
        layout = prs.slide_layouts[6]
        keep = prs.slides.add_slide(layout)
    retained = [] if "retain-part" in named else None
    bloat = bytearray(b"x") * BLOAT if "bloat" in named else None
    kept, samples = [], []
    without_gc = "without-gc" in named
    if without_gc:
        gc.collect()
        gc.disable()
    warm_in_use = None
    for number in range(1, cycles + 1):
        for kind, full in (("slides-bare", False), ("slides-full", True)):
            if kind in kinds:
                slide_cycle(prs, layout, number, full, retained)
        if "shapes" in kinds:
            shape_cycle(keep, number)
        if "attributes" in kinds:
            attribute_cycle(keep.element, number)
        for kind in SLIDE_KINDS:
            if kind in kinds:
                content.slide(prs, layout, kind, number)
        for kind in ("picture-shape", "chart-shape"):
            if kind in kinds:
                content.shape(keep, kind)
        if "foreign" in kinds:
            content.foreign(keep, number)
        if "unrelated" in kinds:
            content.unrelated(prs)
        if "detached" in kinds:
            content.detached(prs, layout)
        if "loaded" in kinds:
            delete_slide(prs, 1)
        if "leak" in named:
            kept.append(bytearray(b"x") * 4096)
        if without_gc and number == 1:
            warm_in_use = malloc_in_use()
        if number % every == 0 or number == cycles:
            if not without_gc:
                gc.collect()
            samples.append([number, held(os.getpid())])
    before_collection = malloc_in_use() if without_gc else None
    if without_gc:
        gc.enable()
    gc.collect()
    live = live_objects()
    in_use = malloc_in_use()
    buffer = io.BytesIO()
    prs.save(buffer)
    after = [["saved", held(os.getpid())]]
    reopened = pptx.Presentation(io.BytesIO(buffer.getvalue()))
    report = {
        "library": library,
        "samples": samples,
        "live": live,
        "slides": len(reopened.slides),
        "shapes": len(reopened.slides[0].shapes),
        "parts": sum(1 for _ in prs.part.package.iter_parts()),
        "in_use": in_use,
        "warm_in_use": warm_in_use,
        "before_collection": before_collection,
        "saved": len(buffer.getvalue()),
    }
    after.append(["reopened", held(os.getpid())])
    report["after"] = after
    report["peak"] = measure.peak_footprint(os.getpid())
    report["peak_rss"] = peak_rss()
    assert bloat is None or len(bloat) == BLOAT
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
