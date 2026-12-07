"""Crash-matrix targets: native walks that user code can re-enter or nest without end.

A target builds one structure with the library under test (`pptx` or `rusty_pptx`) and drives it.
The battery crosses its shapes, the ways the iterator targets are wrapped and the recursion limit; a
cell a target leaves out needs a reason. Standard library only at import: `child.py` loads it in
every cell's interpreter.
"""

from __future__ import annotations

import importlib
import pathlib
import re
import sys
from dataclasses import dataclass, field
from types import SimpleNamespace

DEFAULT_LIMIT = "default"
LIMITS = (DEFAULT_LIMIT, 10000, 100000)
VIAS = ("direct", "generator", "class", "islice", "map")
SHAPES = ("deep3000", "deep10000", "deep50000", "wide", "cyclic", "reentrant")

_GUARDED = re.compile(r"(?m)^\s*#\[guard_macros::guarded(_methods)?\]")


def has_guarded_entries(path: pathlib.Path) -> bool:
    return (
        path.suffix == ".rs"
        and path.is_file()
        and bool(_GUARDED.search(path.read_text("utf-8")))
    )


def depth_of(shape: str) -> int:
    """`deep3000` is a structure 3000 levels deep; `deepN` for any N is what the depth probe builds."""
    return int(shape[len("deep") :])


def is_deep(shape: str) -> bool:
    return shape.startswith("deep")


@dataclass(frozen=True)
class Target:
    """`waivers` maps a cell key (`cell` glob, or `<python>|cell` for one interpreter; `depth` for the
    depth verdict) to (divergence id, python-pptx outcome, rusty_pptx outcome): a cell is waived only
    when both observed outcomes, as the runner shows them, are exactly that pair. `build_only` lists
    the cells python-pptx cannot even build, each with the reason; any other such cell is red."""

    id: str
    rows: tuple
    sites: tuple
    build: object
    drive: object
    shapes: tuple = SHAPES
    vias: tuple = ("direct",)
    limits: tuple = LIMITS
    omit: dict = field(default_factory=dict)
    waivers: dict = field(default_factory=dict)
    build_only: dict = field(default_factory=dict)

    def cells(self) -> list:
        """The cells this target runs; every battery member it leaves out has a reason."""
        for kind, battery, kept in (
            ("shape", SHAPES, self.shapes),
            ("via", VIAS, self.vias),
            ("limit", LIMITS, self.limits),
        ):
            for name in battery:
                if name not in kept and not self.omit.get(f"{kind}:{name}"):
                    raise ValueError(
                        f"{self.id}: {kind} {name!r} is neither run nor omitted with a reason"
                    )
        cells = [
            {"shape": shape, "via": via, "limit": limit}
            for shape in self.shapes
            for via in self.vias
            for limit in self.limits
        ]
        names = {cell_id(c) for c in cells}
        bad = sorted(k for k in self.build_only if k not in names)
        bad += sorted(k for k, v in self.build_only.items() if not v.strip())
        if bad:
            raise ValueError(
                f"{self.id}: build_only names no cell or gives no reason: {bad}"
            )
        return cells


def cell_id(cell: dict) -> str:
    return f"{cell['shape']}/{cell['via']}/{cell['limit']}"


def _mod(lib: str, suffix: str):
    return importlib.import_module(f"{lib}{suffix}")


NO_ITERATOR = "a property read: there is no iterator to wrap"


def wrap_via(it, via: str):
    if via == "generator":

        def gen(source):
            yield from source

        return gen(it)
    if via == "class":

        class Wrapper:
            def __init__(self, source):
                self.source = source

            def __iter__(self):
                return self

            def __next__(self):
                return next(self.source)

        return Wrapper(it)
    if via == "islice":
        import itertools

        return itertools.islice(it, None)
    if via == "map":
        return map(lambda item: item, it)  # noqa: C417
    return it


RETURNED = "drive:returned"
RECURSION = "drive:RecursionError"


def depth_at(n: int) -> str:
    """How the runner shows a depth verdict's side: the first failing depth the probe found."""
    return f"first failing depth {n}"


def outcomes(*calls) -> str:
    out = []
    for call in calls:
        try:
            call()
        except RecursionError:
            out.append("RecursionError")
        except Exception as exc:  # noqa: BLE001
            out.append(type(exc).__name__)
        else:
            out.append("returned")
    return ",".join(out)


# ---- T29: action parents -------------------------------------------------------------------


def _build_action(lib, cell):
    cls = _mod(lib, ".action").ActionSetting
    shape = cell["shape"]
    if is_deep(shape):
        node = cls(None, SimpleNamespace(part="the part"))
        for _ in range(depth_of(shape)):
            node = cls(None, node)
        return node
    if shape == "wide":
        root = cls(None, SimpleNamespace(part="the part"))
        for _ in range(101):
            root = cls(None, root)
        return root
    if shape == "cyclic":
        obj = cls(None, None)
        obj._parent = obj
        return obj

    class Reentrant(cls):
        _parent = property(lambda self: self.part, lambda self, value: None)

    return Reentrant(None, None)


def _drive_action(obj, cell):
    return outcomes(lambda: obj.part)


# ---- T20c: placeholder inheritance ----------------------------------------------------------


def _build_inherits(lib, cell):
    ph = _mod(lib, ".shapes.placeholder")
    autoshape = _mod(lib, ".shapes.autoshape")
    oxml = _mod(lib, ".oxml")
    element = oxml.parse_xml(
        '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        "<p:nvSpPr/><p:spPr/></p:sp>"
    )
    shape = cell["shape"]

    class Link(ph._InheritsDimensions, autoshape.Shape):
        _base_placeholder = None

    if is_deep(shape) or shape == "wide":
        chain = [
            Link(element, None)
            for _ in range(depth_of(shape) if is_deep(shape) else 101)
        ]
        for first, second in zip(chain, chain[1:]):
            first._base_placeholder = second
        return chain[0]
    if shape == "cyclic":
        node = Link(element, None)
        node._base_placeholder = node
        return node

    class Fresh(Link):
        _base_placeholder = property(lambda self: Fresh(element, None))

    return Fresh(element, None)


def _drive_inherits(obj, cell):
    return outcomes(lambda: obj.height)


# ---- T19: freeform builder and connector -----------------------------------------------------


def _build_freeform(lib, cell):
    FreeformBuilder = _mod(lib, ".shapes.freeform").FreeformBuilder
    Connector = _mod(lib, ".shapes.connector").Connector
    shape = cell["shape"]
    if shape == "cyclic":

        class Looping(FreeformBuilder):
            x = FreeformBuilder.shape_offset_x

        builder = Looping(None, 0, 0, 1, 1)
        builder._drawing_operations.append(builder)
        return builder, None

    class Reenter(Connector):
        x = Connector.begin_x
        _element = property(lambda self: self, lambda self, value: None)

    return None, Reenter("e", "p")


def _drive_freeform(obj, cell):
    builder, connector = obj
    if builder is not None:
        return outcomes(lambda: builder.shape_offset_x, lambda: builder._dx)
    return outcomes(lambda: connector.begin_x, lambda: setattr(connector, "begin_x", 5))


# ---- T23: table iterators --------------------------------------------------------------------


def _build_table_iterators(lib, cell):
    Table = _mod(lib, ".table").Table
    new_tbl = _mod(lib, ".oxml.table").CT_Table.new_tbl
    real = Table(new_tbl(1, 1, 100, 100), None)
    shape, via = cell["shape"], cell["via"]
    if shape == "cyclic":
        holder = []
        table = Table(SimpleNamespace(iter_tcs=lambda: holder[0]), None)
        holder.append(table.iter_cells())
        return holder[0]
    if shape == "reentrant":
        outer = []

        class Again:
            def __iter__(self):
                return self

            def __next__(self):
                return next(outer[0])

        table = Table(SimpleNamespace(iter_tcs=Again), None)
        outer.append(table.iter_cells())
        return outer[0]
    depth = depth_of(shape) if is_deep(shape) else 101
    it = real.iter_cells()
    for _ in range(depth):
        table = Table(SimpleNamespace(iter_tcs=lambda it=it: it), None)
        it = table.iter_cells()
        if via != "direct":
            it = wrap_via(it, via)
    return it


def _drive_table_iterators(it, cell):
    return outcomes(lambda: next(it))


# ---- T25b: chart categories ------------------------------------------------------------------


def _build_categories(lib, cell):
    data = _mod(lib, ".chart.data")
    cats = data.Categories()
    shape = cell["shape"]
    if is_deep(shape):
        leaf = cats.add_category("x")
        for _ in range(depth_of(shape)):
            leaf = leaf.add_sub_category("x")
        return cats, leaf
    if shape == "wide":
        for _ in range(101):
            top = cats.add_category("x")
            top.add_sub_category("y")
            top.add_sub_category("y")
        return cats, top
    leaf = cats.add_category("x")
    leaf._sub_categories.append(leaf)
    return cats, leaf


def _drive_categories(obj, cell):
    cats, leaf = obj
    return outcomes(
        lambda: cats.depth,
        lambda: cats.leaf_count,
        lambda: leaf.idx,
        lambda: len(list(cats.levels)),
    )


# ---- T17: shape tree -------------------------------------------------------------------------


def _build_shape_tree(lib, cell):
    parse_xml = _mod(lib, ".oxml").parse_xml
    OxmlElement = _mod(lib, ".oxml.xmlchemy").OxmlElement
    root = parse_xml(
        '<p:spTree xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"/>'
    )
    shape = cell["shape"]
    if shape == "wide":
        for _ in range(101):
            holder = OxmlElement("p:extLst")
            holder.append(OxmlElement("p:extLst"))
            holder.append(OxmlElement("p:extLst"))
            root.append(holder)
        return root
    current = root
    for _ in range(depth_of(shape)):
        child = OxmlElement("p:extLst")
        current.append(child)
        current = child
    current.set("id", "7")
    return root


def _drive_shape_tree(root, cell):
    import threading

    box = []
    threading.stack_size(65536)
    thread = threading.Thread(
        target=lambda: box.append(outcomes(lambda: root.max_shape_id))
    )
    thread.start()
    thread.join()
    return box[0] if box else "thread died"


def _build_timing_tree(lib, cell):
    Presentation = importlib.import_module(lib).Presentation
    make_element = _mod(lib, ".oxml.xmlchemy").OxmlElement
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    root = slide._element.get_or_add_childTnLst()
    current = root
    for index in range(depth_of(cell["shape"])):
        child = make_element("p:cTn")
        child.set("id", str(index + 2))
        current.append(child)
        current = child
    return presentation, root


def _drive_timing_tree(value, cell):
    import threading

    presentation, root = value
    box = []
    threading.stack_size(1 << 20)
    thread = threading.Thread(
        target=lambda: box.append(outcomes(lambda: root._next_cTn_id))
    )
    thread.start()
    thread.join()
    assert presentation is not None
    return box[0] if box else "thread died"


# ---- T22g: fit_text line wrapping -----------------------------------------------------------

FIT_FONT = pathlib.Path(__file__).resolve().parents[1] / "corpus/fonts/DejaVuSans.ttf"
# python-pptx copies every candidate line at every level, so memory and time grow with the
# square of the words; past the recursion limit more words change nothing.
FIT_WORDS = 1500  # python-pptx takes over 60 s for 3000 lines


def _build_fit_text(lib, cell):
    low = sys.getrecursionlimit()
    sys.setrecursionlimit(max(low, 1000))  # python-pptx cannot be imported under 120
    try:
        fit = _mod(lib, ".text.layout").TextFitter.best_fit_font_size
    finally:
        sys.setrecursionlimit(low)
    shape = cell["shape"]
    font = str(FIT_FONT)
    one_per_line = (200000, 10**12)  # "a" fits at size 18, "a a" does not
    if shape == "wide":
        return lambda: fit(" ".join(["a"] * FIT_WORDS), (10**12, 10**12), 18, font)
    if shape == "reentrant":

        class Again:
            def read(self):
                return fit("a", one_per_line, 18, self)

        return lambda: fit("a", one_per_line, 18, Again())
    words = min(depth_of(shape), FIT_WORDS)
    return lambda: fit(" ".join(["a"] * words), one_per_line, 18, font)


def _drive_fit_text(call, cell):
    if cell["via"] == "generator":

        def through():
            yield call()

        return outcomes(lambda: next(through()))
    return outcomes(call)


_NO_STRUCTURE = "an element tree cannot cycle or call back into the library"
CYCLIC_TABLE = (
    "python-pptx's iter_cells is a generator expression that calls iter_tcs() when it is made, so "
    "a table whose cells are its own iterator cannot be built (IndexError on both sides); a cycle "
    "through a lazily resolved iterator is the reentrant shape"
)

# ---- T27b: the chart read model's categories -----------------------------------------------


def _build_read_categories(lib, cell):
    Categories = _mod(lib, ".chart.category").Categories
    parse = _mod(lib, ".oxml").parse_xml
    nsdecls = _mod(lib, ".oxml.ns").nsdecls
    shape = cell["shape"]
    levels, leaves = (depth_of(shape), 1) if is_deep(shape) else (3, 101)
    first = "".join(f'<c:pt idx="{i}"><c:v>x</c:v></c:pt>' for i in range(leaves))
    above = '<c:lvl><c:pt idx="0"><c:v>y</c:v></c:pt></c:lvl>' * (levels - 1)
    element = parse(
        f"<c:barChart {nsdecls('c')}><c:ser><c:cat><c:multiLvlStrRef><c:multiLvlStrCache>"
        f'<c:ptCount val="{leaves}"/><c:lvl>{first}</c:lvl>{above}'
        "</c:multiLvlStrCache></c:multiLvlStrRef></c:cat></c:ser></c:barChart>"
    )

    class Statements(Categories):
        pass

    statements = Statements(element)
    rows = wrap_via(statements._iter_flattened_categories(), cell["via"])
    return Categories(element), statements, rows


def _drive_read_categories(built, cell):
    walk, statements, rows = built
    return outcomes(
        lambda: walk.flattened_labels,
        lambda: statements.flattened_labels,
        lambda: next(rows),
    )


# ---- F5: freeing removed elements under walks that are still running --------------------------

REMOVED = 9000
"""Elements removed under a held walk: rusty_pptx sweeps at 1,024 records or 8,192 live nodes."""
CHAIN = 3000


def _build_reclamation(lib, cell):
    parse = _mod(lib, ".oxml").parse_xml
    if is_deep(cell["shape"]):
        root = parse("<r/>")
        bottom = root
        for _ in range(depth_of(cell["shape"])):
            child = parse("<d/>")
            bottom.append(child)
            bottom = child
        return parse, root, bottom
    body = "".join(f'<x n="{i}"/>' for i in range(REMOVED))
    return parse, parse(f"<r>{body}</r>"), None


def _churn(parse, root) -> None:
    for _ in range(1500):
        passing = parse("<t/>")
        root.append(passing)
        root.remove(passing)


def _drive_reclamation(built, cell):
    """What held proxies and a running walk answer after the removals around them."""
    parse, root, bottom = built
    shape = cell["shape"]
    if is_deep(shape):
        walk = root.iter()
        first = next(walk).tag
        next(walk)
        root.remove(root[0])
        _churn(parse, root)
        node, up = bottom, 0
        while node.getparent() is not None:
            node, up = node.getparent(), up + 1
        # The removed chain's head has no parent, so one level less; the same at every depth.
        short = depth_of(shape) - up
        return f"returned:{first}:{short}:{bottom.tag}:{node.tag}:{len(root)}"
    held = [root[0], root[REMOVED // 2], root[REMOVED - 1]]
    walk = root.iter()
    next(walk)
    next(walk)
    if shape == "wide":
        del root[:]
        _churn(parse, root)
        after = [next(walk, None) is not None for _ in range(3)]
    else:
        seen = []

        def feed():
            yield parse("<q/>")
            del root[:]
            _churn(parse, root)
            other = parse("<o/>")
            _churn(parse, other)
            seen.extend(e.get("n") for e in held)
            yield parse("<s/>")

        def tags():
            del root[:]
            _churn(parse, root)
            yield "{*}s"

        root.extend(feed())
        found = [e.tag for e in root.iter(tags())]
        after = [seen, found, [e.tag for e in root]]
    kept = [(e.get("n"), e.getparent() is None, e.getnext() is None) for e in held]
    return f"returned:{after}:{kept}:{len(root)}"


TARGETS = {
    t.id: t
    for t in (
        Target(
            id="action-parents",
            rows=("pptx.action.ActionSetting",),
            sites=("shapes.rs", "action.rs"),
            build=_build_action,
            drive=_drive_action,
            waivers={
                "3.14|deep10000/direct/10000": ("DIV-102", RETURNED, RECURSION),
                "3.14|depth": ("DIV-102", depth_at(1012), depth_at(995)),
            },
            omit={f"via:{v}": NO_ITERATOR for v in VIAS[1:]},
        ),
        Target(
            id="placeholder-inheritance",
            rows=("pptx.shapes.placeholder._InheritsDimensions.height",),
            sites=("placeholder.rs",),
            build=_build_inherits,
            drive=_drive_inherits,
            waivers={
                "depth": ("DIV-096", depth_at(330), depth_at(333)),
                "3.14|deep10000/direct/100000": ("DIV-102", RECURSION, RETURNED),
            },
            omit={f"via:{v}": NO_ITERATOR for v in VIAS[1:]},
        ),
        Target(
            id="freeform-connector",
            rows=(
                "pptx.shapes.freeform.FreeformBuilder.shape_offset_x",
                "pptx.shapes.connector.Connector.begin_x",
            ),
            sites=("freeform.rs", "connector.rs"),
            build=_build_freeform,
            drive=_drive_freeform,
            shapes=("cyclic", "reentrant"),
            omit={
                **{
                    f"shape:{s}": "the builder walk is not a tree: it loops or re-enters"
                    for s in ("deep3000", "deep10000", "deep50000", "wide")
                },
                **{f"via:{v}": NO_ITERATOR for v in VIAS[1:]},
            },
        ),
        Target(
            id="table-iterators",
            rows=("pptx.table.Table.iter_cells",),
            sites=("table.rs",),
            build=_build_table_iterators,
            drive=_drive_table_iterators,
            vias=VIAS,
            build_only={
                f"cyclic/{via}/{limit}": CYCLIC_TABLE
                for via in VIAS
                for limit in LIMITS
            },
            waivers={
                "3.9|deep10000/direct/100000": ("DIV-282", RETURNED, RECURSION),
                "3.9|deep3000/class/10000": ("DIV-100", RETURNED, RECURSION),
                "3.9|deep3000/class/100000": ("DIV-100", RETURNED, RECURSION),
                "3.9|deep10000/islice/100000": ("DIV-100", RETURNED, RECURSION),
            },
        ),
        Target(
            id="chart-categories",
            rows=("pptx.chart.data.Categories.depth", "pptx.chart.data.Category.idx"),
            sites=("chart_walk.rs", "chart_data.rs"),
            build=_build_categories,
            drive=_drive_categories,
            waivers={
                "3.14|deep10000/direct/10000": (
                    "DIV-102",
                    "drive:returned,RecursionError,RecursionError,RecursionError",
                    "drive:RecursionError,RecursionError,RecursionError,RecursionError",
                ),
            },
            shapes=("deep3000", "deep10000", "deep50000", "wide", "cyclic"),
            omit={
                "shape:reentrant": "no category property reads back into the library",
                **{f"via:{v}": NO_ITERATOR for v in VIAS[1:]},
            },
        ),
        Target(
            id="fit-text",
            rows=("pptx.text.layout.TextFitter.best_fit_font_size",),
            sites=("text_layout.rs", "text_fonts.rs"),
            build=_build_fit_text,
            drive=_drive_fit_text,
            shapes=("deep150", "deep1500", "wide", "reentrant"),
            vias=("direct", "generator"),
            limits=(120, DEFAULT_LIMIT, 100000),
            omit={
                **{
                    f"shape:{s}": "python-pptx cannot finish it; see FIT_WORDS"
                    for s in ("deep3000", "deep10000", "deep50000")
                },
                "shape:cyclic": "a text is a flat string; re-entry is the reentrant shape",
                "limit:10000": "the limits are 120, the default and 100000",
                **{f"via:{v}": NO_ITERATOR for v in VIAS[2:]},
            },
        ),
        Target(
            id="chart-read-categories",
            rows=("pptx.chart.category.Categories.flattened_labels",),
            sites=("chart_category.rs",),
            build=_build_read_categories,
            drive=_drive_read_categories,
            shapes=("deep3000", "deep10000", "wide"),
            vias=VIAS,
            omit={
                "shape:deep50000": "python-pptx keeps a slice of the remaining levels in every "
                "frame: at recursion limit 10000 that is about 4 GB, over the memory ceiling",
                "shape:cyclic": "a parsed element tree has no cycle",
                "shape:reentrant": "objects that re-enter the members are driven by "
                "tests/test_t27b_recursion.py",
            },
        ),
        Target(
            id="reclamation",
            rows=("pptx.shared.ElementProxy.element",),
            sites=("reclaim.rs", "handle.rs", "kit/recursion.rs", "kit/pins.rs"),
            build=_build_reclamation,
            drive=_drive_reclamation,
            shapes=("deep3000", "wide", "reentrant"),
            limits=(DEFAULT_LIMIT,),
            omit={
                "shape:deep10000": "the walk up a removed chain is a loop: one depth shows it",
                "shape:deep50000": "building a chain this deep one element at a time takes "
                "quadratic time in lxml",
                "shape:cyclic": _NO_STRUCTURE,
                "limit:10000": "nothing here recurses",
                "limit:100000": "nothing here recurses",
                **{f"via:{v}": NO_ITERATOR for v in VIAS[1:]},
            },
        ),
        Target(
            id="timing-tree",
            rows=("pptx.oxml.slide.CT_TimeNodeList._next_cTn_id",),
            sites=("oxml_hand.rs",),
            build=_build_timing_tree,
            drive=_drive_timing_tree,
            shapes=("deep3000", "deep10000", "deep50000"),
            limits=(DEFAULT_LIMIT,),
            omit={
                "shape:wide": "the native stack risk is proportional to depth",
                "shape:cyclic": _NO_STRUCTURE,
                "shape:reentrant": _NO_STRUCTURE,
                "limit:10000": "the iterative XML walk does not use Python recursion",
                "limit:100000": "the iterative XML walk does not use Python recursion",
                **{f"via:{v}": NO_ITERATOR for v in VIAS[1:]},
            },
        ),
        Target(
            id="shape-tree",
            rows=("pptx.oxml.shapes.groupshape.CT_GroupShape.max_shape_id",),
            sites=("oxml_shapes.rs", "shapetree.rs"),
            build=_build_shape_tree,
            drive=_drive_shape_tree,
            shapes=("deep3000", "deep10000", "deep50000", "wide"),
            omit={
                "shape:cyclic": _NO_STRUCTURE,
                "shape:reentrant": _NO_STRUCTURE,
                **{f"via:{v}": NO_ITERATOR for v in VIAS[1:]},
            },
        ),
    )
}


# Native files with guarded Python entries that no target names as a site. A change to one of them
# still needs a crash target or an n/a (crash_matrix.resolve); this list only says that none of them
# derives a target on its own. tests/crash/test_wiring.py fails on a guarded file in neither place.
_NO_TARGET = "no crash target yet (T07d F32): "
_NO_WALK_T26A = (
    "the chart shell and routing files (T26a): each entry stores arguments or answers from core "
    "in one step; the generators are three levels deep whatever the data and re-enter user code "
    "only through iterchildren, iter_xCharts and iter_sers, "
    "pinned by tests/test_t26a_recursion.py"
)
_NO_WALK_T27A = (
    "the series and point members (T27a): each stores, reads or answers in one step over the cache "
    "(a single pass, a loop, no recursion); the iter_values generator and the foreign arms re-enter "
    "user code only through attributes of the element and the point sequence's __len__, pinned by "
    "tests/test_t27a_recursion.py at four recursion limits and four intermediaries"
)

_NO_WALK_T27C = (
    "Marker and ChartFormat (T27c): each member answers from core in one step and holds no walk; "
    "the foreign arm re-enters user code once per call through the element attribute reads, "
    "pinned at limits 200 to 100000 with generator, map and islice between the levels by "
    "tests/test_t27c_recursion.py"
)


UNTARGETED = {
    "kit/docs.rs": "applies docstrings from a fixed ledger at import; descriptor and "
    "docstring coverage is in tests/test_surface_parity.py",
    "kit/mixin.rs": "the guarded diagnostic returns a copy of the registered sources; "
    "the methods it reports are tested at their own entry points",
    "kit/surface.rs": "descriptor lookup and binding use a single dispatch to the "
    "underlying member, whose own file owns its walk coverage",
    "fast.rs": "parse reads one package with the GIL released and walks no Python object; the only "
    "Python callback is a file-like's read, in 64 KiB steps under the size cap, and a read that "
    "parses again ends in RecursionError (tests/fast/test_inputs.py); budgets are in "
    "tests/fast/test_budgets.py and the fast_parse fuzz target (FP1). The value protocols and "
    "`_fast_restore` read frozen native objects and exact builtins only and recurse through "
    "`Reentry` (tests/fast/test_value_protocols.py: deep groups under every recursion limit, "
    "malformed state); `from_native` walks an explicit heap stack, so a 100000-deep chain "
    "takes no native stack (tests/fast/test_mirror_models.py)",
    "fast_write.rs": "the private ZIP rewrite takes two str paths and an optional str title, runs "
    "with the GIL released and calls no Python object; member reads are budgeted as in parse "
    "(tests/test_fp8_passthrough.py, the package_open fuzz target) (FP8)",
    "fast/chart_data.rs": "chart_data parses like fast.rs and builds frozen objects after the "
    "detach; to_csv calls only io.StringIO and csv.writer on values it built itself, one row per "
    "cached point (tests/fast/test_fast_chart_data.py) (FP7)",
    "fast/diff.rs": "diff opens both inputs like fast.rs, compares the two models with the GIL "
    "released and builds frozen result objects afterwards; the text-span table is capped per "
    "frame (tests/fast/test_diff.py, diff_tests.rs) (FP10)",
    "fast/edit.rs": "replace_text and set_core_properties take their input like fast.rs and walk no "
    "Python object graph: user code is the mapping's items, a path's __fspath__, a source's read and "
    "a property value's str or strftime, each run from the guarded entry; the one callback made "
    "while the edit runs is search on a pattern re.compile built, over a str of the deck's text "
    "(tests/fast/test_replace_text.py, test_replace_edges.py, test_set_core_properties.py, "
    "edit_tests.rs) (FP9)",
    "fast/batch.rs": "search and the three batch calls read each stream source once, in 64 KiB steps "
    "under the size cap, before the GIL is released; a read that calls the batch again ends in "
    "RecursionError (tests/fast/test_batch.py), and the detached phase touches no Python object "
    "(per-source errors are values until it ends); the rest of the file is the Hit value class",
    "fast/template.rs": "fill_template copies its data argument into owned Rust values under the "
    "GIL and detaches before it walks a package: the copy reads three fixed levels (the mapping, a "
    "list of records, a chart's series) with one items() call each and no recursion, so a user "
    "mapping cannot deepen it; wrong kinds and bad chart data end in TypeError or ValueError "
    "(tests/fast/test_fill_template.py)",
    "fast/slides.rs": "select, split and merge read two str paths per call (os.fspath, once) and "
    "snapshot one iterable of indices or paths, once, into a list capped at 4 Mi indices or 4096 "
    "sources; the walk is native over bytes under the FP8 budgets and calls no Python object "
    "(tests/fast/test_slide_ops.py: test_select_reads_a_generator_once_and_calls_each_index_once, "
    "test_an_endless_iterable_is_refused_at_its_cap, "
    "test_select_accepts_pathlike_and_str, test_a_failing_sink_removes_what_split_created) (FP12)",
    "chart_xmlwriter.rs": "chart data, replacement series constructors and their fragment "
    "properties can call back into chart rendering. The chart and series frames share "
    "the normal recursion guard. tests/test_t26b_recursion.py covers data and formatting "
    "callbacks; tests/oracle/scenarios/test_chart_xmlwriter.py compares the custom writer "
    "callback at normal recursion limits against python-pptx (DIV-146)",
    "embedded_part.rs": "an embedded package part is built by one call of the class, a few attribute reads on "
    "the package, no walk (T26b)",
    "chart_axis.rs": _NO_WALK_T26A,
    "chart_axis_ops.rs": "the axis element statements: the one guarded entry stores the classes the "
    "module hands over at import; the rest is reached through chart_axis.rs, reads one element and "
    "its direct children, and holds upstream's frames (tests/chart/test_axis_binding.py) (T28a)",
    "chart_chart.rs": _NO_WALK_T26A,
    "chart_rewriter.rs": "the series rewriters of replace_data: each member is upstream's statements through "
    "Python over one plot area, its loops Python iterators with a signal check per step; re-entry is "
    "compared with python-pptx at four limits (tests/chart/test_replace_data_binding.py) (T28c)",
    "chart_series_writers.rs": "guarded series properties call overridden helpers as well "
    "as reading data. The category helper callback is checked at normal recursion limits "
    "against python-pptx in tests/oracle/scenarios/test_chart_xmlwriter.py; replacement data "
    "has separate coverage in tests/chart/test_replace_data_binding.py (DIV-146)",
    "tc_range.rs": "TcRange's five iterators are generator bodies over two list slices of a table: there is no "
    "chain to nest, and stepping one from inside its own source is the kit generator's guard "
    "(kit/iter.rs); values, laziness and errors are compared with python-pptx "
    "(tests/test_t30fc_tc_range.py) (T30f)",
    "chart_datalabel.rs": _NO_WALK_T26A,
    "chart_legend.rs": _NO_WALK_T26A,
    "chart_marker.rs": _NO_WALK_T27C,
    "chart_part.rs": _NO_WALK_T26A,
    "chart_plot.rs": _NO_WALK_T26A,
    "chart_point.rs": _NO_WALK_T27A,
    "chart_series.rs": _NO_WALK_T27A,
    "chart_title.rs": _NO_WALK_T26A,
    "chtfmt.rs": _NO_WALK_T27C,
    "oxml_chart_chart.rs": _NO_WALK_T26A,
    "oxml_chart_datalabel.rs": _NO_WALK_T26A,
    "oxml_chart_series.rs": _NO_WALK_T26A,
    "oxml_chart_title.rs": _NO_WALK_T26A,
    "test_hooks.rs": "a test-hooks entry point, built only with the test-hooks feature",
    "opc_hooks.rs": "a test-hooks entry point, built only with the test-hooks feature",
    "pkg_hooks.rs": "a test-hooks entry point, built only with the test-hooks feature",
    "kit_hooks.rs": "a test-hooks entry point, built only with the test-hooks feature",
    "errlog.rs": _NO_TARGET
    + "the log of a rejected parse: plain data copied out, no walk through user code",
    "errors.rs": _NO_TARGET
    + "value, error and conversion helpers; add one when a walk through user code is found here",
    "values.rs": _NO_TARGET
    + "value, error and conversion helpers; add one when a walk through user code is found here",
    "shared.rs": _NO_TARGET
    + "value, error and conversion helpers; add one when a walk through user code is found here",
    "rel_gap.rs": _NO_TARGET
    + "value, error and conversion helpers; add one when a walk through user code is found here",
    "convert.rs": _NO_TARGET
    + "value, error and conversion helpers; add one when a walk through user code is found here",
    "ifd_rational.rs": _NO_TARGET
    + "value, error and conversion helpers; add one when a walk through user code is found here",
    "serialized.rs": _NO_TARGET
    + "value, error and conversion helpers; add one when a walk through user code is found here",
    "edit_script.rs": _NO_TARGET
    + "value, error and conversion helpers; add one when a walk through user code is found here",
    "element_tree.rs": "the tree of getroottree: getpath is a loop in the core over parents and siblings, "
    "and each search calls one method of the root element under a re-entry guard, with no walk (T30b)",
    "element_iter.rs": _NO_TARGET
    + "the live iterators of the oxml element layer (DIV-072); add one when a walk through user code is found here",
    "element.rs": _NO_TARGET
    + "the oxml element layer; shape-tree covers the one walk known there (max_shape_id)",
    "oxml_slide.rs": _NO_TARGET
    + "the oxml element layer; shape-tree covers the one walk known there (max_shape_id)",
    "oxml_script.rs": _NO_TARGET
    + "the oxml element layer; shape-tree covers the one walk known there (max_shape_id)",
    "oxml_text.rs": _NO_TARGET
    + "the oxml element layer; shape-tree covers the one walk known there (max_shape_id)",
    "oxml_coreprops.rs": _NO_TARGET
    + "the core-properties element members: a fixed set of child reads and writes, no walk "
    "through user code beyond the getattr and setattr of the element",
    "oxml_table.rs": _NO_TARGET
    + "the oxml element layer; shape-tree covers the one walk known there (max_shape_id)",
    "oxml_paths.rs": _NO_TARGET
    + "the oxml element layer; shape-tree covers the one walk known there (max_shape_id)",
    "media.rs": _NO_TARGET
    + "Video and the media parts; tests/test_t24_recursion.py compares the user-code surfaces (a stream, a Video subclass) with python-pptx at four limits",
    "movie.rs": _NO_TARGET
    + "add_movie and Movie; tests/test_t24_recursion.py compares the user-code surfaces (a stream, a shapes subclass) with python-pptx at four limits and their first failing depth",
    "ole.rs": _NO_TARGET
    + "_OleFormat and add_ole_object; tests/test_t24_recursion.py compares the user-code surfaces with python-pptx at four limits",
    "parts.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "slide_parts.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "presentation.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "slide.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "notes.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "coreprops.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "image.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "picture.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "autoshape.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "dml.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "text.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
    "chart_xlsx.rs": _NO_TARGET
    + "parts, slides, text and pictures; add one when a nested or re-entrant walk is found here",
}
