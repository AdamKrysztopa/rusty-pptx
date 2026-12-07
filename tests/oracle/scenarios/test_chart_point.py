"""`pptx.chart.point`: the point sequences and `Point`.

Probes of python-pptx 1.0.2 (CPython 3.13, 2026-11-22) behind the scenarios:
  `_BasePoints.__getitem__` compares the index with 0 and `self.__len__()` and keeps the object
  it was given as `Point._idx`; `Point.format` and `.marker` create `c:dPt` in insertion order,
  matching an existing one by the *string* `"%d" % idx` against `c:idx/@val`, and a rejected
  index leaves `<c:dPt><c:idx/></c:dPt>` behind.
"""

# Closures are called inside their own iteration; the `_ser` properties bind them as defaults.
# ruff: noqa: B018, PLR0206

from types import SimpleNamespace

from tests.oracle.chart_kit import (
    chart,
    embedded_workbooks,
    kids,
    parse_c,
    reopen,
    xml,
)
from tests.oracle.harness import scenario


def ser_in(m, inner="", parent="c:barChart"):
    root = parse_c(
        m,
        f'<{parent} {{ns}}><c:ser><c:idx val="0"/><c:order val="0"/>{inner}</c:ser></{parent}>',
    )
    return root[0]


def cache(tag, count, kind="num", pts=""):
    ref = "numRef" if kind == "num" else "strRef"
    cache = "numCache" if kind == "num" else "strCache"
    cnt = "" if count is None else f'<c:ptCount val="{count}"/>'
    return f"<c:{tag}><c:{ref}><c:{cache}>{cnt}{pts}</c:{cache}></c:{ref}></c:{tag}>"


def mro_names(cls):
    return [k.__name__ for k in cls.__mro__]


def coll(m, c):
    return m.imp("chart.series").SeriesCollection(
        c._chartSpace.xpath(".//c:plotArea")[0]
    )


def dpts(ser):
    return [xml(e) for e in ser.xpath("c:dPt")]


def dpt_order(ser):
    return [str(e.xpath("string(c:idx/@val)")) for e in ser.xpath("c:dPt")]


class Ranged:
    """An index whose comparisons are the interpreter's own and counted."""

    def __init__(self, n):
        self.n = n
        self.log = []

    def __lt__(self, other):
        self.log.append(("lt", other))
        return self.n < other

    def __ge__(self, other):
        self.log.append(("ge", other))
        return self.n >= other


@scenario
def scn_points_access(m, out):
    mod = m.imp("chart.point")
    series_mod = m.imp("chart.series")
    prs, c = chart(m, "COLUMN_CLUSTERED", cats=4, series=1)
    s0 = coll(m, c)[0]
    pts = s0.points
    m.record("type", type(pts).__name__)
    m.record("mro", mro_names(type(pts)))
    m.record("identity", [pts is s0.points, pts[0] is pts[0]])
    m.relate("two lookups", pts[0], pts[0])
    m.relate("two collections", pts, mod.CategoryPoints(s0._ser))
    m.record("len", len(pts))
    m.record("direct len", pts.__len__())
    m.record("point", [type(pts[0]).__name__, pts[0]._idx, pts[3]._idx])
    m.record("iteration", [p._idx for p in pts])
    m.record("reversed", [p._idx for p in reversed(pts)])
    m.record("in", pts[0] in pts)
    for label, key in (
        ("-1", -1),
        ("4", 4),
        ("big", 10**30),
        ("-big", -(10**30)),
        ("3.5", 3.5),
        ("True", True),
        ("False", False),
        ("2.0", 2.0),
        ("str", "a"),
        ("None", None),
        ("slice", slice(1, 2)),
        ("tuple", (1,)),
        ("nan", float("nan")),
        ("inf", float("inf")),
    ):
        m.attempt(
            f"[{label}]", lambda key=key: (type(pts[key]).__name__, repr(pts[key]._idx))
        )
    r = Ranged(2)
    m.attempt("comparison order", lambda: pts[r]._idx is r)
    m.record("comparison log", r.log)
    r = Ranged(-1)
    m.attempt("comparison short circuit", lambda: pts[r])
    m.record("short circuit log", r.log)

    # a subclass answers __len__: it is called through self
    class Wide(mod.CategoryPoints):
        def __len__(self):
            return 99

    wide = Wide(s0._ser)
    m.record("subclass", [wide[50]._idx, len(wide)])
    m.attempt("subclass beyond", lambda: wide[99])

    class Counting(mod.CategoryPoints):
        calls = 0

        def __len__(self):
            Counting.calls += 1
            return 2

    cnt = Counting(s0._ser)
    m.record("one __len__ per index", [cnt[1]._idx, Counting.calls])
    m.attempt("negative first, no len", lambda: cnt[-1])
    m.record("calls after negative", Counting.calls)

    # counts: category, xy, bubble
    for label, cls, inner in (
        ("category", "CategoryPoints", cache("cat", 3, "str")),
        ("category none", "CategoryPoints", ""),
        ("category no ptCount", "CategoryPoints", cache("cat", None, "str")),
        ("category -1", "CategoryPoints", cache("cat", -1, "str")),
        ("category 2**70", "CategoryPoints", cache("cat", 2**70, "str")),
        ("category junk", "CategoryPoints", cache("cat", "x", "str")),
        ("category spaced", "CategoryPoints", cache("cat", " 3 ", "str")),
        ("category underscore", "CategoryPoints", cache("cat", "1_0", "str")),
        ("xy x3 y2", "XyPoints", cache("xVal", 3) + cache("yVal", 2)),
        ("xy x2 y3", "XyPoints", cache("xVal", 2) + cache("yVal", 3)),
        ("xy x only", "XyPoints", cache("xVal", 3)),
        ("xy y only", "XyPoints", cache("yVal", 3)),
        ("xy none", "XyPoints", ""),
        ("xy negative", "XyPoints", cache("xVal", -2) + cache("yVal", 5)),
        ("xy junk x", "XyPoints", cache("xVal", "x") + cache("yVal", 5)),
        ("xy junk y", "XyPoints", cache("xVal", 3) + cache("yVal", "y")),
        ("xy junk both", "XyPoints", cache("xVal", "x") + cache("yVal", "y")),
        (
            "bubble 3 4 5",
            "BubblePoints",
            cache("xVal", 3) + cache("yVal", 4) + cache("bubbleSize", 5),
        ),
        (
            "bubble 5 4 3",
            "BubblePoints",
            cache("xVal", 5) + cache("yVal", 4) + cache("bubbleSize", 3),
        ),
        (
            "bubble 5 3 4",
            "BubblePoints",
            cache("xVal", 5) + cache("yVal", 3) + cache("bubbleSize", 4),
        ),
        ("bubble no size", "BubblePoints", cache("xVal", 5) + cache("yVal", 3)),
        (
            "bubble junk size",
            "BubblePoints",
            cache("xVal", 5) + cache("yVal", 3) + cache("bubbleSize", "z"),
        ),
        (
            "bubble 2**70",
            "BubblePoints",
            cache("xVal", 2**70) + cache("yVal", 2**71) + cache("bubbleSize", 2**72),
        ),
    ):
        el = ser_in(m, inner)
        p = getattr(mod, cls)(el)
        m.attempt(f"{label} len()", len, p)
        m.attempt(f"{label} __len__()", p.__len__)

    # index access at the boundary of a count that does not fit isize
    huge = mod.CategoryPoints(ser_in(m, cache("cat", 2**70, "str")))
    m.attempt("huge [5]", lambda: huge[5]._idx)
    m.attempt("huge [2**70 - 1]", lambda: huge[2**70 - 1]._idx)
    m.attempt("huge [2**70]", lambda: huge[2**70])

    # the BasePoints class itself
    m.record("base mro", mro_names(mod._BasePoints))
    m.attempt("base instance", mod._BasePoints, s0._ser)

    class Base(mod._BasePoints):
        def __len__(self):
            return 2

    base = Base(s0._ser)
    m.attempt("base subclass [1]", lambda: base[1]._idx)
    m.attempt("base subclass [2]", lambda: base[2])
    m.attempt("no argument", mod.CategoryPoints)
    m.attempt("two arguments", mod.CategoryPoints, s0._ser, s0._ser)
    m.attempt("None ser len", lambda: len(mod.CategoryPoints(None)))
    m.attempt("None ser [0]", lambda: mod.CategoryPoints(None)[0])
    m.attempt("object ser len", lambda: len(mod.XyPoints(object())))
    m.record("state", sorted(k for k in vars(pts) if k.startswith("_")))
    m.attempt("hashable", lambda: hash(pts) == hash(pts))

    # one good step, then a failure, then recovery
    p3 = coll(m, c)[0].points[3]
    m.record("before edit", [len(pts), p3._idx])
    strip_pts = s0._ser.xpath("c:cat//c:ptCount")[0]
    strip_pts.set("val", "2")
    m.attempt("after shrink [3]", lambda: pts[3])
    m.record("after shrink", len(pts))
    strip_pts.set("val", "4")
    m.record("restored", [len(pts), pts[3]._idx])

    xs = coll(m, chart(m, "XY_SCATTER", cats=4, series=1)[1])[0]
    m.record(
        "xy points",
        [type(xs.points).__name__, len(xs.points), [p._idx for p in xs.points]],
    )
    bs = coll(m, chart(m, "BUBBLE", cats=3, series=1)[1])[0]
    m.record("bubble points", [type(bs.points).__name__, len(bs.points)])
    m.record("series module kept", type(series_mod.BubbleSeries.points).__name__)

    embedded_workbooks(m)
    again = reopen(m, prs, out, "points-access")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", [len(sr.points) for sr in coll(m, shape.chart)])
    return len(pts)


@scenario
def scn_point_format_marker_label_create_xml(m, out):
    mod = m.imp("chart.point")
    prs, c = chart(m, "LINE_MARKERS", cats=4, series=2)
    s0 = coll(m, c)[0]
    ser = s0._ser
    pts = s0.points
    m.record("before", kids(ser))
    p2 = pts[2]
    m.record("Point facts", [type(p2).__name__, mro_names(type(p2)), p2._idx])
    m.relate("points", pts[2], pts[2])
    m.attempt("hashable", lambda: hash(p2) == hash(p2))

    m.record("data_label type", type(p2.data_label).__name__)
    m.record("after data_label", kids(ser))
    m.record("data_label identity", p2.data_label is p2.data_label)
    f2 = p2.format
    m.record("format", [type(f2).__name__, f2 is p2.format])
    m.record("after pts[2].format", kids(ser))
    m.record("dPt 1", dpts(ser))
    m.record("format wraps the dPt", f2._element is ser.xpath("c:dPt")[0])
    p0 = pts[0]
    f0 = p0.format
    m.record("after pts[0].format", [kids(ser), dpt_order(ser)])
    mk1 = pts[1].marker
    m.record("after pts[1].marker", [kids(ser), dpt_order(ser)])
    m.record(
        "marker",
        [
            type(mk1).__name__,
            mk1 is pts[1].marker,
            mk1._element is ser.xpath("c:dPt")[2],
        ],
    )
    m.record(
        "re-read finds the existing",
        [pts[2].format._element is f2._element, dpt_order(ser)],
    )
    m.record(
        "marker after format on one point",
        [pts[0].marker._element is f0._element, dpt_order(ser)],
    )
    m.attempt("format assign", setattr, p2, "format", 1)
    m.attempt("marker del", delattr, p2, "marker")
    m.attempt("data_label assign", setattr, p2, "data_label", 1)
    m.record("dPt xml", dpts(ser))

    # an existing dPt whose idx is spelled differently is not matched
    odd = ser_in(
        m,
        '<c:dPt><c:idx val="01"/></c:dPt><c:dPt><c:idx val=" 1 "/></c:dPt><c:dPt><c:idx val="+1"/></c:dPt>'
        '<c:dPt><c:idx val="1.0"/></c:dPt><c:dPt><c:idx/></c:dPt>',
    )
    po = mod.Point(odd, 1)
    m.attempt("odd format", lambda: po.format._element is odd.xpath("c:dPt")[0])
    m.record("odd order", [dpt_order(odd), len(odd.xpath("c:dPt"))])
    m.attempt(
        "odd again", lambda: mod.Point(odd, 1).marker._element is po.format._element
    )
    m.record("odd count", len(odd.xpath("c:dPt")))

    # dPt goes after the last dPt and before dLbls, trendline, errBars, cat, val
    crowded = ser_in(
        m,
        "<c:spPr/><c:marker/><c:dPt><c:idx val='5'/></c:dPt><c:dLbls/><c:trendline/><c:errBars/><c:cat/><c:val/><c:smooth/>",
        parent="c:lineChart",
    )
    mod.Point(crowded, 3).format
    m.record("crowded", kids(crowded))
    mod.Point(crowded, 7).marker
    m.record("crowded 2", [kids(crowded), dpt_order(crowded)])
    sparse = ser_in(m, "<c:cat/><c:val/>", parent="c:barChart")
    mod.Point(sparse, 0).format
    m.record("sparse", kids(sparse))

    # indexes upstream turns into text: the failures and what they leave behind
    for label, idx in (
        ("3.5", 3.5),
        ("a", "a"),
        ("big", 10**30),
        ("-1", -1),
        ("True", True),
        ("2**32 - 1", 2**32 - 1),
        ("2**32", 2**32),
        ("None", None),
        ("2.0", 2.0),
        ("nan", float("nan")),
        ("'5'", "5"),
        ("neg float", -0.5),
    ):
        target = ser_in(m, "<c:cat/><c:val/>", parent="c:barChart")
        good = mod.Point(target, 0)
        good.format
        m.record(f"{label}: good step", dpt_order(target))
        bad = mod.Point(target, idx)
        m.attempt(f"{label} format", lambda bad=bad: type(bad.format).__name__)
        m.record(f"{label} xml", dpts(target))
        m.attempt(f"{label} marker", lambda bad=bad: type(bad.marker).__name__)
        m.record(f"{label} xml after marker", dpts(target))

    class MyInt(int):
        pass

    target = ser_in(m, "<c:cat/><c:val/>")
    m.attempt("int subclass", lambda: type(mod.Point(target, MyInt(4)).format).__name__)
    m.record("int subclass xml", dpts(target))
    m.attempt("no idx", mod.Point, target)
    m.attempt("three arguments", mod.Point, target, 1, 2)
    m.attempt("None ser format", lambda: mod.Point(None, 0).format)
    m.attempt("object ser marker", lambda: mod.Point(object(), 0).marker)
    m.record("data_label on stand-in", type(mod.Point(object(), 0).data_label).__name__)

    embedded_workbooks(m)
    again_c = reopen(m, prs, out, "point-format")
    for shape in again_c.slides[0].shapes:
        if shape.has_chart:
            first = coll(m, shape.chart)[0]
            m.record("reopened dPt", dpts(first._ser))
            m.record(
                "reopened re-read",
                [
                    first.points[2].format._element is first._ser.xpath("c:dPt")[0],
                    dpt_order(first._ser),
                ],
            )
    return dpt_order(ser)


@scenario
def scn_points_len_self_reads(m, out):
    mod = m.imp("chart.point")

    def native(n):
        inner = "".join(cache(tag, n) for tag in ("cat", "xVal", "yVal", "bubbleSize"))
        return ser_in(m, inner)

    def foreign(n):
        return SimpleNamespace(
            cat_ptCount_val=n,
            xVal_ptCount_val=n,
            yVal_ptCount_val=n,
            bubbleSize_ptCount_val=n,
        )

    for cls_name in ("CategoryPoints", "XyPoints", "BubblePoints"):
        base = getattr(mod, cls_name)
        for label, counts in (
            ("first smallest", (1, 5, 9)),
            ("middle smallest", (5, 1, 9)),
            ("last smallest", (9, 5, 1)),
            ("negative last", (9, 5, -1)),
        ):
            for kind_label, kinds in (
                ("native", (native, native, native)),
                ("foreign", (foreign, foreign, foreign)),
                ("native then foreign", (native, foreign, native)),
                ("foreign then native", (foreign, native, foreign)),
            ):
                reads = []
                sources = [make(n) for make, n in zip(kinds, counts)]

                class P(base):
                    @property
                    def _ser(self, reads=reads, sources=sources):
                        reads.append(len(reads))
                        return sources[min(len(reads), 3) - 1]

                points = P.__new__(P)
                tag = f"{cls_name} {label} {kind_label}"
                m.attempt(tag, points.__len__)
                m.record(tag + " reads", len(reads))

        for fail_at in (1, 2, 3):
            reads = []

            class Failing(base):
                @property
                def _ser(self, reads=reads, fail_at=fail_at):
                    reads.append(len(reads))
                    if len(reads) == fail_at:
                        raise LookupError(f"read {fail_at}")
                    return native(4)

            points = Failing.__new__(Failing)
            m.attempt(f"{cls_name} fails at {fail_at}", points.__len__)
            m.record(f"{cls_name} fails at {fail_at} reads", len(reads))

    prs, c = chart(m, "BUBBLE", cats=3, series=1)
    m.record("chart", len(coll(m, c)[0].points))
    embedded_workbooks(m)
    again = reopen(m, prs, out, "points-len-reads")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", len(coll(m, shape.chart)[0].points))


@scenario
def scn_points_native_element_members(m, out):
    mod = m.imp("chart.point")
    reads = (
        ("category len", lambda el: mod.CategoryPoints(el).__len__()),
        ("xy len", lambda el: mod.XyPoints(el).__len__()),
        ("bubble len", lambda el: mod.BubblePoints(el).__len__()),
        ("category [0]", lambda el: mod.CategoryPoints(el)[0]._idx),
        ("format", lambda el: type(mod.Point(el, 0).format).__name__),
        ("marker", lambda el: type(mod.Point(el, 1).marker).__name__),
        ("format str idx", lambda el: type(mod.Point(el, "a").format).__name__),
        ("data_label", lambda el: type(mod.Point(el, 0).data_label).__name__),
    )
    for element_label, text in (
        ("tc", "<a:tc {ns}/>"),
        ("dPt", "<c:dPt {ns}><c:idx val='3'/></c:dPt>"),
        ("barChart", "<c:barChart {ns}/>"),
        ("dLbls", "<c:dLbls {ns}/>"),
        ("smooth", "<c:smooth {ns} val='0'/>"),
    ):
        for read_label, read in reads:
            el = parse_c(m, text)
            m.attempt(f"{element_label} {read_label}", read, el)
            m.record(f"{element_label} {read_label} xml", xml(el))

    order = []

    class Ordered(mod.Point):
        def __getattribute__(self, name):
            if name in ("_ser", "_idx"):
                order.append(name)
            return super().__getattribute__(name)

    m.attempt(
        "read order on tc",
        lambda: type(Ordered(parse_c(m, "<a:tc {ns}/>"), 0).format).__name__,
    )
    m.record("tc order", list(order))
    del order[:]
    m.attempt(
        "read order on series",
        lambda: type(Ordered(ser_in(m), 0).format).__name__,
    )
    m.record("series order", list(order))

    prs, c = chart(m, "LINE_MARKERS", cats=3, series=1)
    ser = coll(m, c)[0]._ser
    mod.Point(ser, 1).format
    embedded_workbooks(m)
    again = reopen(m, prs, out, "points-native-members")
    for shape in again.slides[0].shapes:
        if shape.has_chart:
            m.record("reopened", dpts(coll(m, shape.chart)[0]._ser))
