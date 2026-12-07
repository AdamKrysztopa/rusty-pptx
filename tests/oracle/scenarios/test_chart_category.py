"""Read-side chart `Category` (a `str` subclass)."""

# Every closure defined in a loop below is called inside its own iteration.
# ruff: noqa: B023

import sys
from types import SimpleNamespace

from tests.oracle.chart_kit import parse_c, tree, xml
from tests.oracle.harness import scenario


@scenario
def scn_chart_category_placeholder(m, out):
    cls = m.imp("chart.category").Category
    m.record("mro", cls.__mro__)
    for args in ((None,), (None, 0), (None, 3)):
        cat = m.record(f"Category{args}", cls(*args))
        m.record(f"Category{args}.idx", cat.idx)
        m.record(f"Category{args}.label", cat.label)
        m.record(f"Category{args} is str", isinstance(cat, str))
        m.relate(f"Category{args} vs ''", cat, "")
    m.attempt("Category(None, 1, 2)", cls, None, 1, 2)
    m.attempt("Category()", cls)
    m.attempt("Category('x')", cls, "x")
    return cls(None, 7).idx


@scenario
def scn_chart_category_point(m, out):
    """The `pt` branches of `__new__` and `idx` with a stand-in for `c:pt`: the class reads
    only `pt.v.text` and `pt.idx`."""
    cls = m.imp("chart.category").Category
    for text, idx, arg in (("Q1", 0, ()), ("", 3, (9,)), ("Ünï", 2**40, (None,))):
        pt = SimpleNamespace(v=SimpleNamespace(text=text), idx=idx)
        cat = cls(pt, *arg)
        label = f"Category(pt[{text!r}, {idx}], *{arg})"
        m.record(label, cat)
        m.record(f"{label}.idx", cat.idx)
        m.record(f"{label}.label", cat.label)
        m.record(f"{label}._element is pt", cat._element is pt)
        m.relate(f"{label} vs text", cat, text)
    m.attempt("Category(pt without v)", cls, SimpleNamespace(idx=1))
    m.attempt(
        "Category(pt without idx).idx",
        lambda: cls(SimpleNamespace(v=SimpleNamespace(text="x"))).idx,
    )
    m.attempt(
        "Category(pt, 1, 2)",
        cls,
        SimpleNamespace(v=SimpleNamespace(text="x"), idx=0),
        1,
        2,
    )
    return cls(SimpleNamespace(v=SimpleNamespace(text="z"), idx=5)).idx


@scenario(owner="T26")
def scn_chart_category_from_chart(m, out):
    prs = m.root.Presentation(m.fixture("cht-axis-props.pptx"))
    chart = prs.slides[0].shapes[0].chart
    for i, cat in enumerate(chart.plots[0].categories):
        m.record(f"[{i}]", cat)
        m.record(f"[{i}].idx", cat.idx)
        m.record(f"[{i}].label", cat.label)
    return len(chart.plots[0].categories)


def flat_cat(pts, count='<c:ptCount val="4"/>', source="strRef"):
    """A `c:cat` holding one cache."""
    cache = "numCache" if source == "numRef" else "strCache"
    return (
        f"<c:cat><c:{source}><c:{cache}>{count}{pts}</c:{cache}></c:{source}></c:cat>"
    )


def multi_cat(levels, count='<c:ptCount val="4"/>'):
    """A `c:cat` holding a `c:multiLvlStrRef`; `levels` is one `c:lvl` body per level."""
    body = "".join(f"<c:lvl>{level}</c:lvl>" for level in levels)
    return (
        "<c:cat><c:multiLvlStrRef><c:multiLvlStrCache>"
        f"{count}{body}</c:multiLvlStrCache></c:multiLvlStrRef></c:cat>"
    )


def pt(idx, text):
    return f'<c:pt idx="{idx}"><c:v>{text}</c:v></c:pt>'


def x_chart(m, *cats):
    """A `c:barChart` with one series per item of `cats` (the series' `c:cat`, or nothing)."""
    sers = "".join(
        f'<c:ser><c:idx val="{i}"/><c:order val="{i}"/>{cat}</c:ser>'
        for i, cat in enumerate(cats)
    )
    return parse_c(m, f"<c:barChart {{ns}}>{sers}</c:barChart>")


FLAT = flat_cat(pt(0, "a") + pt(2, "c"))
LEAVES = pt(0, "SF") + pt(1, "LA") + pt(2, "NY") + pt(3, "AL")
MULTI = multi_cat([LEAVES, pt(0, "CA") + pt(2, "NY"), pt(1, "US")])


class Indexed:
    def __init__(self, n):
        self.n = n

    def __index__(self):
        return self.n

    def __repr__(self):
        return f"Indexed({self.n})"


KEYS = [
    0,
    1,
    2,
    3,
    4,
    -1,
    -4,
    -5,
    True,
    False,
    10**30,
    -(10**30),
    2**63 - 1,
    -(2**63),
    1.0,
    "a",
    None,
    slice(0, 2),
    slice(None),
    (0,),
    Indexed(1),
    Indexed(9),
]


def key_label(key):
    return "Indexed" if isinstance(key, Indexed) else f"{key!r:.30}"


def facts(value):
    """What a read of a category, or of a nested label tuple, shows."""
    if isinstance(value, str):
        return [type(value).__name__, str(value), repr(value.idx), value.label]
    if isinstance(value, list):
        return [facts(item) for item in value]
    return type(value).__name__


def describe(m, label, cats):
    m.attempt(f"{label} len", len, cats)
    m.attempt(f"{label} depth", getattr, cats, "depth")
    m.attempt(f"{label} list", lambda: [facts(c) for c in cats])
    m.attempt(
        f"{label} levels",
        lambda: [[facts(c) for c in level] for level in cats.levels],
    )
    m.attempt(f"{label} flattened", getattr, cats, "flattened_labels")


@scenario
def scn_plots_and_categories_indexing(m, out):
    mod = m.imp("chart.category")
    Categories, CategoryLevel = mod.Categories, mod.CategoryLevel
    for label, cat in (("flat", FLAT), ("multi", MULTI)):
        el = x_chart(m, cat)
        cats = Categories(el)
        describe(m, label, cats)
        for key in KEYS:
            m.attempt(f"{label} [{key_label(key)}]", lambda: facts(cats[key]))
        m.record(f"{label} reads add nothing", xml(el))
        m.record(f"{label} new each", cats[0] is cats[0])
        m.record(f"{label} str equality", cats[0] == cats[0])
        m.record(f"{label} contains", [name in cats for name in ("a", "c", "SF", "")])
        m.attempt(f"{label} index", cats.index, "c")
        m.attempt(f"{label} index NY", cats.index, "NY")
        m.record(f"{label} count", cats.count(""))
        m.record(f"{label} reversed", [str(c) for c in reversed(cats)])
        m.record(f"{label} levels new", cats.levels is cats.levels)
        m.record(f"{label} hash", hash(cats) == hash(cats))
        m.relate(f"{label} vs", cats, Categories(el))
        m.attempt(f"{label} depth assign", setattr, cats, "depth", 1)
        m.attempt(f"{label} levels assign", setattr, cats, "levels", 1)
        m.attempt(f"{label} flattened assign", setattr, cats, "flattened_labels", ())
        for i, level in enumerate(cats.levels):
            tag = f"{label} level {i}"
            m.record(f"{tag} type", [type(level).__name__, len(level), bool(level)])
            for key in KEYS:
                m.attempt(f"{tag} [{key_label(key)}]", lambda: facts(level[key]))
            m.record(f"{tag} iter", [facts(c) for c in level])
            m.record(f"{tag} reversed", [str(c) for c in reversed(level)])
            m.record(f"{tag} contains", ["CA" in level, "zz" in level])
            m.attempt(f"{tag} index", level.index, "NY")
            m.record(f"{tag} count", level.count("NY"))
            m.record(f"{tag} element", [level._element is level._lvl])

    ordered = Categories(
        x_chart(m, multi_cat([pt(3, "x") + pt(1, "y")], '<c:ptCount val="4"/>'))
    )
    level = ordered.levels[0]
    m.record("document order", [facts(c) for c in level])
    m.record("document order [True]", str(level[True]))

    el = x_chart(m, FLAT)
    cats = Categories(el)
    it = iter(cats)
    m.record(
        "iterator",
        [type(it).__name__, iter(it) is it, it.__name__, it.__qualname__],
    )
    first_v = el.xpath(".//c:pt[@idx='2']/c:v")[0]
    first_v.text = "late"
    m.record("next 1", str(next(it)))
    el.xpath(".//c:pt[@idx='0']/c:v")[0].text = "edited"
    m.record("rest", [str(c) for c in it])
    m.attempt("after end", next, it)
    it = iter(cats)
    m.attempt("send first", it.send, 1)
    m.record("send None", str(it.send(None)))
    m.attempt("throw", it.throw, KeyError("boom"))
    m.attempt("next after throw", next, it)
    it = iter(cats)
    m.record("one", str(next(it)))
    m.record("close", it.close())
    m.attempt("next after close", next, it)
    unread = iter(Categories(None))
    m.record("creation reads nothing", type(unread).__name__)
    m.attempt("first next over None", next, unread)
    m.attempt("next after failure", next, unread)
    for key, value in (("xChart", None), ("level", 1)):
        m.attempt(f"Categories bad kw {key}", Categories, **{key: value})
    for label, args in (("none", ()), ("two", (1, 2))):
        m.attempt(f"Categories {label}", lambda: type(Categories(*args)).__name__)
        m.attempt(f"CategoryLevel {label}", lambda: type(CategoryLevel(*args)).__name__)
    m.record("mro", [k.__name__ for k in Categories.__mro__])
    m.record("level mro", [k.__name__ for k in CategoryLevel.__mro__])
    return len(KEYS)


@scenario
def scn_category_edge_labels(m, out):
    Categories = m.imp("chart.category").Categories
    cases = {
        "no ser": x_chart(m),
        "no cat": x_chart(m, ""),
        "empty cat": x_chart(m, "<c:cat/>"),
        "numeric": x_chart(m, flat_cat(pt(0, "1.5"), '<c:ptCount val="2"/>', "numRef")),
        "empty v": x_chart(m, flat_cat('<c:pt idx="0"><c:v/></c:pt>')),
        "no v": x_chart(m, flat_cat('<c:pt idx="1"/>')),
        "dup and beyond": x_chart(
            m,
            flat_cat(pt(0, "a") + pt(0, "z") + pt(7, "q"), '<c:ptCount val="2"/>'),
        ),
        "negative idx": x_chart(m, flat_cat(pt(-1, "n") + pt(1, "b"))),
        "second ser only": x_chart(m, "", FLAT),
        "first ser wins": x_chart(m, FLAT, flat_cat(pt(0, "other"), "")),
        "no count": x_chart(m, flat_cat(pt(0, "a"), "")),
        "count zero": x_chart(m, flat_cat(pt(0, "a"), '<c:ptCount val="0"/>')),
        "count negative": x_chart(m, flat_cat(pt(0, "a"), '<c:ptCount val="-3"/>')),
        "count text": x_chart(m, flat_cat(pt(0, "a"), '<c:ptCount val="x"/>')),
        "count missing val": x_chart(m, flat_cat(pt(0, "a"), "<c:ptCount/>")),
        "count spaced": x_chart(m, flat_cat(pt(0, "a"), '<c:ptCount val=" 2 "/>')),
        "idx text": x_chart(m, flat_cat(pt("x", "a") + pt(1, "b"))),
        "idx missing": x_chart(m, flat_cat("<c:pt><c:v>a</c:v></c:pt>")),
        "huge idx": x_chart(m, flat_cat(pt(10**30, "a") + pt(1, "b"))),
        "markup in v": x_chart(
            m, flat_cat('<c:pt idx="0"><c:v>a<!--c-->b</c:v></c:pt>')
        ),
        "unicode": x_chart(m, flat_cat(pt(0, "zażółć &amp; &lt;x&gt; 𝄞"))),
        "multi none": x_chart(m, multi_cat([])),
        "multi empty parent": x_chart(
            m, multi_cat([pt(0, "a") + pt(1, "b"), ""], '<c:ptCount val="2"/>')
        ),
        "multi empty leaf": x_chart(m, multi_cat(["", pt(0, "p")])),
        "multi empty middle": x_chart(
            m, multi_cat([pt(0, "a"), "", pt(0, "r")], '<c:ptCount val="1"/>')
        ),
        "multi late parent": x_chart(
            m,
            multi_cat(
                [pt(0, "a") + pt(1, "b") + pt(2, "c"), pt(1, "P") + pt(2, "Q")],
                '<c:ptCount val="3"/>',
            ),
        ),
        "multi unordered": x_chart(
            m,
            multi_cat(
                [pt(2, "c") + pt(0, "a"), pt(2, "Q") + pt(0, "P") + pt(1, "R")],
                '<c:ptCount val="3"/>',
            ),
        ),
        "multi bad parent idx": x_chart(
            m, multi_cat([pt(0, "a"), pt("x", "P")], '<c:ptCount val="1"/>')
        ),
        "multi bad late parent idx": x_chart(
            m,
            multi_cat([pt(0, "a"), pt(1, "P") + pt("x", "Q")], '<c:ptCount val="1"/>'),
        ),
        "multi bad leaf idx": x_chart(
            m, multi_cat([pt("x", "a"), pt(0, "P")], '<c:ptCount val="1"/>')
        ),
        "multi leaf without v": x_chart(
            m, multi_cat(['<c:pt idx="0"/>', pt(0, "P")], '<c:ptCount val="1"/>')
        ),
        "multi parent without v": x_chart(
            m, multi_cat([pt(0, "a"), '<c:pt idx="0"/>'], '<c:ptCount val="1"/>')
        ),
        "multi empty v": x_chart(
            m,
            multi_cat(
                [pt(0, "a"), '<c:pt idx="0"><c:v/></c:pt>'], '<c:ptCount val="1"/>'
            ),
        ),
        "lvl under strRef": x_chart(
            m,
            "<c:cat><c:strRef><c:strCache><c:ptCount val='2'/><c:lvl>"
            f"{pt(0, 'in')}</c:lvl>{pt(1, 'out')}</c:strCache></c:strRef></c:cat>",
        ),
        "literal": x_chart(
            m,
            f"<c:cat><c:strLit><c:ptCount val='2'/>{pt(1, 'lit')}</c:strLit></c:cat>",
        ),
    }
    for label, el in cases.items():
        cats = Categories(el)
        describe(m, label, cats)
        for key in (0, 1, -1):
            m.attempt(f"{label} [{key}]", lambda: facts(cats[key]))
        m.record(f"{label} xml", xml(el))
    prev = (
        sys.get_int_max_str_digits() if hasattr(sys, "get_int_max_str_digits") else None
    )
    if prev is not None:
        sys.set_int_max_str_digits(640)
        try:
            long = "9" * 700
            for label, el in (
                (
                    "count digits",
                    x_chart(m, flat_cat("", f'<c:ptCount val="{long}"/>')),
                ),
                ("idx digits", x_chart(m, flat_cat(pt(long, "a")))),
            ):
                describe(m, label, Categories(el))
        finally:
            sys.set_int_max_str_digits(prev)
    return len(cases)


class Recorder:
    """A stand-in element that logs every attribute read and call."""

    def __init__(self, log, path="el", answers=None):
        self.log = log
        self.path = path
        self.answers = answers or {}

    def __repr__(self):
        return f"<Recorder {self.path}>"

    def __getattr__(self, name):
        path = f"{self.path}.{name}"
        self.log.append(f"get {path}")
        if path in self.answers:
            return self.answers[path]
        return Recorder(self.log, path, self.answers)

    def __getitem__(self, key):
        self.log.append(f"item {self.path} {key!r}")
        if isinstance(key, int) and key >= 2:
            raise IndexError("no more")
        return Recorder(self.log, f"{self.path}[]", self.answers)

    def __len__(self):
        self.log.append(f"len {self.path}")
        return 0


@scenario
def scn_category_foreign_elements(m, out):
    mod = m.imp("chart.category")
    Categories, CategoryLevel = mod.Categories, mod.CategoryLevel
    for stand_in in (None, object()):
        name = type(stand_in).__name__
        describe(m, name, Categories(stand_in))
        m.attempt(f"{name} [0]", lambda: facts(Categories(stand_in)[0]))
        m.attempt(f"{name} level len", len, CategoryLevel(stand_in))
        m.attempt(f"{name} level [0]", lambda: facts(CategoryLevel(stand_in)[0]))
    for member in ("depth", "flattened_labels", "levels", "len", "item", "iter"):
        log = []
        cats = Categories(Recorder(log))
        read = {
            "len": lambda: len(cats),
            "item": lambda: facts(cats[2]),
            "iter": lambda: [facts(c) for c in cats],
        }.get(member, lambda: type(getattr(cats, member)).__name__)
        m.attempt(f"rec {member}", read)
        m.record(f"rec {member} log", log)
    for label, answers in (
        ("no cat", {"el.cat": None}),
        ("flat", {"el.cat.multiLvlStrRef": None, "el.cat_pts": [None, None]}),
        ("values", {"el.cat_pt_count": 3, "el.cat_pts": ("t",), "el.cat.lvls": []}),
    ):
        log = []
        cats = Categories(Recorder(log, answers=answers))
        describe(m, label, cats)
        m.record(f"{label} log", log)

    class Pt:
        def __init__(self, text, idx, log):
            self.text = text
            self._idx = idx
            self.log = log

        @property
        def v(self):
            self.log.append(f"v {self.text}")
            return SimpleNamespace(text=self.text)

        @property
        def idx(self):
            self.log.append(f"idx {self.text}")
            return self._idx

    log = []
    levels = [
        SimpleNamespace(pt_lst=[Pt("a", 0, log), Pt("b", 5, log)]),
        SimpleNamespace(pt_lst=(Pt("P", 0, log), Pt("Q", 3, log), Pt("R", 9, log))),
    ]
    fake = SimpleNamespace(
        cat=SimpleNamespace(multiLvlStrRef=True, lvls=levels),
        cat_pts=[levels[0].pt_lst[0]],
        cat_pt_count="three",
    )
    describe(m, "fake", Categories(fake))
    m.record("fake log", log)
    m.attempt("fake [0]", lambda: facts(Categories(fake)[0]))
    return 1


@scenario
def scn_category_overrides(m, out):
    """What a subclass or a replaced module global changes: the upstream statements go through
    `self` and the module."""
    mod = m.imp("chart.category")
    Categories, Category = mod.Categories, mod.Category
    log = []

    class Levels(Categories):
        @property
        def levels(self):
            log.append("levels")
            return list(reversed(super().levels))

    class Parent(Categories):
        def _parentage(self, categories, levels):
            log.append(f"_parentage {len(categories)} {type(levels).__name__}")
            return super()._parentage(categories, levels)

    class Flat(Categories):
        def _iter_flattened_categories(self):
            log.append("_iter_flattened_categories")
            yield ("z", "y")
            yield (Category(None, 0),)

    class Iter(Categories):
        def __iter__(self):
            log.append("__iter__")
            yield Category(None, 1)

    class Item(Categories):
        def __getitem__(self, idx):
            log.append(f"__getitem__ {idx}")
            return super().__getitem__(idx)

    class Moved(Categories):
        @property
        def _xChart(self):
            log.append("_xChart")
            return x_chart(m, FLAT)

        @_xChart.setter
        def _xChart(self, value):
            log.append("_xChart set")

    class Plain(Categories):
        pass

    for cls in (Levels, Parent, Flat, Iter, Item, Moved, Plain):
        for label, cat in (("flat", FLAT), ("multi", MULTI)):
            log.clear()
            cats = cls(x_chart(m, cat))
            describe(m, f"{cls.__name__} {label}", cats)
            m.record(f"{cls.__name__} {label} log", log)
    cats = Categories(x_chart(m, MULTI))
    cats._parentage = lambda categories, levels: ("mine", categories[0])
    m.attempt("instance _parentage", lambda: facts(list(cats.flattened_labels[0])))
    m.attempt("instance _parentage rows", lambda: len(cats.flattened_labels))
    cats = Categories(x_chart(m, MULTI))
    cats._iter_flattened_categories = lambda: iter([(Category(None, 0),)])
    m.record("instance _iter", cats.flattened_labels)

    cats = Categories(x_chart(m, MULTI))
    levels = cats.levels
    leaf = cats[0]
    for label, categories, remaining in (
        ("none", (leaf,), []),
        ("empty tuple", [leaf, leaf], ()),
        ("one", (leaf,), levels[1:]),
        ("list", [leaf], levels[1:2]),
        ("empty level", (leaf,), [[]]),
        ("no leaf", (), levels[1:]),
        ("bad levels", (leaf,), 3),
        ("bad categories", 3, levels[1:]),
        ("string level", (leaf,), ["ab"]),
        ("generator categories", None, levels[1:]),
    ):
        if label == "generator categories":
            categories = (c for c in [leaf])
        m.attempt(
            f"_parentage {label}",
            lambda: facts(list(cats._parentage(categories, remaining))),
        )
    m.attempt("_parentage arity", cats._parentage, ())
    it = cats._iter_flattened_categories()
    m.record("flattened iterator", [type(it).__name__, it.__name__, it.__qualname__])
    m.record("flattened next", [str(c) for c in next(it)])
    m.record("flattened rest", [[str(c) for c in row] for row in it])
    m.attempt("flattened after end", next, it)
    it = Categories(x_chart(m, ""))._iter_flattened_categories()
    m.record("flattened empty", list(it))

    saved = (mod.Category, mod.CategoryLevel)

    class Marked(Category):
        @property
        def label(self):
            return "<" + str(self) + ">"

    try:
        mod.Category = Marked
        cats = Categories(x_chart(m, MULTI))
        describe(m, "patched Category", cats)
        m.record("patched type", type(cats[0]).__name__)
        describe(m, "patched Category flat", Categories(x_chart(m, FLAT)))
        mod.Category = saved[0]
        mod.CategoryLevel = lambda lvl: ["level", lvl.tag.split("}")[1]]
        describe(m, "patched CategoryLevel", Categories(x_chart(m, MULTI)))
    finally:
        mod.Category, mod.CategoryLevel = saved
    m.record("restored", mod.Category is Category)
    return 1


def deep(m, levels, leaves=1):
    leaf = "".join(pt(i, f"leaf{i}") for i in range(leaves))
    bodies = [leaf] + [pt(0, f"L{i}") for i in range(1, levels)]
    return x_chart(m, multi_cat(bodies, f'<c:ptCount val="{leaves}"/>'))


@scenario
def scn_deep_category_levels(m, out):
    """`flattened_labels` recurses once per level upstream (`category.py:142`), and every frame
    keeps a slice of the remaining levels and a tuple of the ones passed, so upstream's memory
    grows with the square of the level count: 6000 levels hold about 0.3 GB, 20000 about 3 GB."""
    Categories = m.imp("chart.category").Categories
    prev = sys.getrecursionlimit()
    try:
        for limit, counts in (
            (1000, (1, 2, 3, 600, 1200)),
            (4000, (2500, 5000)),
            (12000, (6000,)),
        ):
            sys.setrecursionlimit(limit)
            for count in counts:
                cats = Categories(deep(m, count, 2))
                m.record(f"{limit} {count} depth", cats.depth)

                def flattened():
                    try:
                        rows = cats.flattened_labels
                    except RecursionError as error:
                        if sys.version_info >= (3, 12):
                            raise
                        # Before 3.12 the interpreter words an overflow in a C call "while calling a
                        # Python object", where in upstream's lap the limit falls (as in
                        # test_t20c_binding's cyclic inheritance case).
                        words = str(error).removesuffix(
                            " while calling a Python object"
                        )
                        raise RecursionError(words) from None
                    return [len(rows), len(rows[0]), rows[0][:3], rows[-1][-3:]]

                m.attempt(f"{limit} {count} flattened", flattened)
                m.record(f"{limit} {count} after", cats.depth)
    finally:
        sys.setrecursionlimit(prev)
    return prev


CHART_DECKS = (
    "cht-axis-props.pptx",
    "cht-category-access.pptx",
    "cht-chart-props.pptx",
    "cht-chart-type.pptx",
    "cht-charts.pptx",
    "cht-datalabels.pptx",
    "cht-gridlines-props.pptx",
    "cht-legend-props.pptx",
    "cht-legend.pptx",
    "cht-marker-props.pptx",
    "cht-plot-props.pptx",
    "cht-point-access.pptx",
    "cht-point-props.pptx",
    "cht-replace-data.pptx",
    "cht-series.pptx",
    "cht-ticklabels-props.pptx",
    "ph-populated-placeholders.pptx",
    "shp-access-chart.pptx",
    "shp-common-props.pptx",
    "shp-shapes.pptx",
)


@scenario
def scn_read_every_chart_in_corpus(m, out):
    seen = 0
    for deck in CHART_DECKS:
        prs = m.root.Presentation(m.fixture(deck))
        for si, slide in enumerate(prs.slides):
            for hi, shape in enumerate(slide.shapes):
                if not getattr(shape, "has_chart", False):
                    continue
                c = shape.chart
                tag = f"{deck} {si} {hi}"
                before = str(c._chartSpace.xml)
                m.attempt(f"{tag} style", getattr, c, "chart_style")
                m.attempt(f"{tag} type", getattr, c, "chart_type")
                m.attempt(f"{tag} series", lambda: len(c.series))
                m.attempt(f"{tag} plots", lambda: [type(p).__name__ for p in c.plots])
                for pi, plot in enumerate(c.plots):
                    ptag = f"{tag} plot {pi}"
                    cats = plot.categories
                    describe(m, ptag, cats)
                    m.attempt(f"{ptag} series", lambda: len(plot.series))
                    for attr in (
                        "vary_by_categories",
                        "has_data_labels",
                        "gap_width",
                        "overlap",
                        "bubble_scale",
                    ):
                        if hasattr(type(plot), attr):
                            m.attempt(f"{ptag} {attr}", getattr, plot, attr)
                m.record(f"{tag} unchanged", str(c._chartSpace.xml) == before)
                seen += 1
        prs.save(f"{out}/{deck}")
    return seen


@scenario
def scn_category_self_reads(m, out):
    """Every attribute a `Categories` or `CategoryLevel` member reads through `self`, in order,
    with an element that changes from one read to the next."""
    mod = m.imp("chart.category")
    members = {
        "len": len,
        "item": lambda c: facts(c[1]),
        "slice": lambda c: facts(c[slice(0, 1)]),
        "iter": lambda c: [facts(x) for x in c],
        "depth": lambda c: c.depth,
        "levels": lambda c: [[facts(x) for x in level] for level in c.levels],
        "flattened": lambda c: c.flattened_labels,
    }
    for label, member in members.items():
        for first, second in ((FLAT, MULTI), (MULTI, FLAT), (MULTI, "")):
            log, answers = [], [x_chart(m, first), x_chart(m, second)]

            class Watched(mod.Categories):
                def __getattribute__(self, name):
                    if name in (
                        "_xChart",
                        "levels",
                        "_parentage",
                        "_iter_flattened_categories",
                    ):
                        log.append(name)
                        if name == "_xChart":
                            return answers[(log.count("_xChart") - 1) % 2]
                    return super().__getattribute__(name)

            cats = Watched(answers[0])
            log.clear()
            tag = f"{label} {first == FLAT} {second == FLAT}"
            m.attempt(tag, member, cats)
            m.record(f"{tag} reads", log)
    for label, member in (
        ("len", len),
        ("item", lambda level: facts(level[0])),
        ("iter", lambda level: [facts(x) for x in level]),
    ):
        log = []
        answers = [
            x_chart(m, MULTI).xpath(".//c:lvl")[0],
            x_chart(m, MULTI).xpath(".//c:lvl")[1],
        ]

        class Level(mod.CategoryLevel):
            def __getattribute__(self, name):
                if name in ("_lvl", "_element"):
                    log.append(name)
                    return answers[(len(log) - 1) % 2]
                return super().__getattribute__(name)

        level = Level(answers[0])
        log.clear()
        m.attempt(f"level {label}", member, level)
        m.record(f"level {label} reads", log)

    cls = mod.Categories
    saved = cls.__dict__["levels"]
    try:
        cls.levels = property(lambda self: [])
        m.record("patched levels", cls(x_chart(m, MULTI)).flattened_labels)
        cls.levels = saved
        original = cls.__dict__["_parentage"]
        cls._parentage = lambda self, categories, levels: categories + categories
        m.record(
            "patched _parentage",
            [facts(list(row)) for row in [cls(x_chart(m, MULTI)).flattened_labels]],
        )
        cls._parentage = original
    finally:
        cls.levels = saved
    m.record("restored", cls(x_chart(m, MULTI)).flattened_labels)
    category = mod.Category
    label = category.__dict__["label"]
    try:
        category.label = property(lambda self: "<" + str(self) + ">")
        m.record("patched label", cls(x_chart(m, MULTI)).flattened_labels)
        m.record("patched label flat", cls(x_chart(m, FLAT)).flattened_labels)
    finally:
        category.label = label
    init = category.__dict__["__init__"]
    try:

        def boom(self, pt, idx=None):
            raise RuntimeError("init boom")

        category.__init__ = boom
        m.attempt("patched init", lambda: cls(x_chart(m, MULTI)).flattened_labels)
    finally:
        category.__init__ = init
    m.record("restored again", cls(x_chart(m, FLAT)).flattened_labels)
    return 1


@scenario
def scn_category_other_elements(m, out):
    """`Categories` and `CategoryLevel` over elements of other classes, those that have the
    member they read included."""
    mod = m.imp("chart.category")
    inner = (
        f"<c:ser><c:order val='0'/>{multi_cat([pt(0, 'a'), pt(0, 'p')])}</c:ser>"
        f"<c:lvl>{pt(0, 'lv')}</c:lvl>{pt(0, 'direct')}"
    )
    for tag in (
        "barChart",
        "bar3DChart",
        "plotArea",
        "ser",
        "cat",
        "lvl",
        "strCache",
        "dLbls",
        "nothing",
    ):
        el = parse_c(m, f"<c:{tag} {{ns}}>{inner}</c:{tag}>")
        cats = mod.Categories(el)
        describe(m, f"cats {tag}", cats)
        m.attempt(f"cats {tag} [0]", lambda: facts(cats[0]))
        level = mod.CategoryLevel(el)
        m.attempt(f"level {tag} len", len, level)
        m.attempt(f"level {tag} [0]", lambda: facts(level[0]))
        m.record(f"{tag} xml", tree(el))
    return 1


class Once:
    """An iterable whose `__iter__` may run once, over `items`."""

    def __init__(self, items, log):
        self.items = iter(items)
        self.log = log
        self.asked = 0

    def __iter__(self):
        self.asked += 1
        self.log.append(f"iter {self.asked}")
        if self.asked > 1:
            raise RuntimeError("iter called twice")
        return self

    def __next__(self):
        self.log.append("next")
        return next(self.items)


@scenario
def scn_category_iterators_taken_once(m, out):
    """Each generator asks its source for an iterator once and advances that iterator."""
    mod = m.imp("chart.category")
    log = []
    cats = mod.Categories(SimpleNamespace(cat_pts=Once([None, None], log)))
    it = iter(cats)
    for turn in range(3):
        m.attempt(f"item {turn}", lambda: facts(next(it)))
    m.record("items log", list(log))

    log.clear()
    leaves = Once([mod.Category(None, 0), mod.Category(None, 1)], log)

    class Cats(mod.Categories):
        @property
        def levels(self):
            return [leaves]

    it = Cats(None)._iter_flattened_categories()
    for turn in range(3):
        m.attempt(f"row {turn}", lambda: facts(list(next(it))))
    m.record("rows log", list(log))
    return 1


@scenario
def scn_category_replaced_class_members(m, out):
    """A replaced `Category`, or a member put on the shipped classes, is seen by the flattened
    walk as it is by iteration."""
    mod = m.imp("chart.category")
    original = mod.Category
    level = mod.CategoryLevel

    class Marked(original):
        def __str__(self):
            return "override"

    class Category(Marked):
        pass

    def look(label):
        for name, cat in (("flat", FLAT), ("multi", MULTI)):
            cats = mod.Categories(x_chart(m, cat))
            m.attempt(f"{label} {name} flattened", lambda: cats.flattened_labels)
            m.attempt(f"{label} {name} labels", lambda: [c.label for c in cats])

    mod.Category = Category
    try:
        look("inherited override")
    finally:
        mod.Category = original

    class Plain(original):
        pass

    Plain.__qualname__ = "Category"
    Plain.__str__ = lambda self: "plain"
    mod.Category = Plain
    try:
        look("same name")
    finally:
        mod.Category = original

    seen = []

    def watched_setattr(self, name, value):
        seen.append(name)
        object.__setattr__(self, name, value)

    for member, patch in (
        ("__str__", lambda self: "patched"),
        ("__setattr__", watched_setattr),
        ("_pt", property(lambda self: None, lambda self, value: None)),
        ("_idx", property(lambda self: 0, lambda self, value: seen.append("_idx"))),
    ):
        setattr(original, member, patch)
        try:
            look(f"Category.{member}")
        finally:
            delattr(original, member)
        m.record(f"Category.{member} seen", sorted(set(seen)))
        seen.clear()
    for member, patch in (
        ("__bool__", lambda self: False),
        ("__len__", lambda self: 0),
    ):
        had = member in level.__dict__
        saved = level.__dict__.get(member)
        setattr(level, member, patch)
        try:
            look(f"CategoryLevel.{member}")
        finally:
            if had:
                setattr(level, member, saved)
            else:
                delattr(level, member)
    look("restored")
    return 1
