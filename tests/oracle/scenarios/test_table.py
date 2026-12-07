"""`pptx.table`: `Table`, `_Cell` (merge, split, margins, anchor, fill, text), the row and column objects and
their collections, and the graphic frame that carries a table."""

# ruff: noqa: B023
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import itertools

from tests.oracle.harness import scenario

CELLS = "tbl-cell.pptx"
SHAPES = "shp-shapes.pptx"
CHART = "shp-access-chart.pptx"
OLE = "shp-access-ole-object.pptx"

ODD = (
    None,
    True,
    False,
    0,
    1,
    -1,
    2,
    10**30,
    -(10**30),
    1.0,
    0.5,
    "1",
    "x",
    (1,),
    (1, 2),
    (),
    [],
    object,
)


def norm(value):
    if isinstance(value, (list, tuple)):
        return [norm(v) for v in value]
    if hasattr(value, "xpath") and hasattr(value, "tag"):
        return ["element", value.tag]
    return value


def deck(m):
    prs = m.root.Presentation()
    return prs, prs.slides.add_slide(prs.slide_layouts[6])


def add_table(m, slide, rows, cols, left=100, top=200, width=1000, height=500):
    return slide.shapes.add_table(rows, cols, left, top, width, height)


def spans(table):
    return [
        [tc.get("rowSpan"), tc.get("gridSpan"), tc.get("hMerge"), tc.get("vMerge")]
        for tc in table._tbl.iter_tcs()
    ]


def xml_of(element, path):
    return [str(found.xml) for found in element.xpath(path)]


def texts(table):
    return [cell.text for cell in table.iter_cells()]


def fill_texts(table):
    for i, cell in enumerate(table.iter_cells()):
        cell.text = f"c{i}"


def dims(shape):
    return [shape.left, shape.top, shape.width, shape.height]


@scenario
def scn_table_build_style_flags(m, out):
    prs, slide = deck(m)
    MSO_SHAPE_TYPE = m.imp("enum.shapes").MSO_SHAPE_TYPE
    shape = add_table(m, slide, 3, 4)
    table = shape.table
    m.record(
        "frame",
        [
            type(shape),
            shape.has_table,
            shape.has_chart,
            shape.shape_type == MSO_SHAPE_TYPE.TABLE,
            shape.name,
            shape.shape_id,
            dims(shape),
            type(table),
            len(table.rows),
            len(table.columns),
        ],
    )
    m.record("grid", [[c.width for c in table.columns], [r.height for r in table.rows]])
    m.record("xml", str(table._tbl.xml))
    flags = (
        "first_col",
        "first_row",
        "horz_banding",
        "last_col",
        "last_row",
        "vert_banding",
    )
    m.record("flags", [getattr(table, f) for f in flags])
    for name in flags:
        for value in ODD:
            label = f"{name} = {value!r}"
            m.attempt(label, setattr, table, name, value)
            m.attempt(label + " now", getattr, table, name)
    m.record("tblPr", xml_of(table._tbl, "a:tblPr"))
    for name in flags:
        m.attempt(f"{name} off", setattr, table, name, False)
    m.record("tblPr off", xml_of(table._tbl, "a:tblPr"))
    m.record(
        "lazy",
        [
            table.rows is table.rows,
            table.columns is table.columns,
            shape.table is shape.table,
            shape.table == shape.table,
            table.part is slide.part,
            table.part is shape.part,
        ],
    )
    m.attempt("part type", lambda: type(table.part))
    exact = add_table(m, slide, 2, 3, 0, 0, 10, 7)
    m.record(
        "remainders",
        [
            [c.width for c in exact.table.columns],
            [r.height for r in exact.table.rows],
            dims(exact),
        ],
    )
    one = add_table(m, slide, 1, 1, 5, 6, 7, 8)
    m.record("1x1", [str(one.table._tbl.xml), one.shape_id, one.name])
    prs.save(f"{out}/table-build.pptx")
    again = m.root.Presentation(f"{out}/table-build.pptx")
    tables = [s for s in again.slides[0].shapes if s.has_table]
    m.record(
        "reopened",
        [
            [type(s) for s in again.slides[0].shapes],
            [str(s.table._tbl.xml) for s in tables],
            [dims(s) for s in tables],
        ],
    )
    m.record("completed", True)


@scenario
def scn_add_table_arguments(m, out):
    prs, slide = deck(m)
    shapes = slide.shapes
    for label, args in (
        ("zero rows", (0, 2, 1, 2, 30, 40)),
        ("zero cols", (2, 0, 1, 2, 30, 40)),
        ("negative rows", (-1, 2, 1, 2, 30, 40)),
        ("float rows", (2.0, 2, 1, 2, 30, 40)),
        ("float cols", (2, 2.0, 1, 2, 30, 40)),
        ("str rows", ("2", 2, 1, 2, 30, 40)),
        ("none rows", (None, 2, 1, 2, 30, 40)),
        ("bool rows", (True, True, 1, 2, 30, 40)),
        ("huge width", (2, 2, 1, 2, 10**30, 40)),
        ("negative width", (2, 2, 1, 2, -30, 40)),
        ("float width", (2, 2, 1, 2, 30.5, 40)),
        ("str left", (2, 2, "1", 2, 30, 40)),
        ("float left", (2, 2, 1.5, 2, 30, 40)),
        ("none top", (2, 2, 1, None, 30, 40)),
        ("small", (3, 3, 1, 2, 2, 2)),
        ("few args", (2, 2, 1, 2, 30)),
        ("many args", (2, 2, 1, 2, 30, 40, 50)),
    ):
        before = len(shapes)
        m.attempt(label, lambda a=args: type(shapes.add_table(*a)))
        m.record(label + " after", [len(shapes), len(shapes) - before])
    m.attempt(
        "kwargs",
        lambda: str(
            shapes.add_table(
                rows=2, cols=2, left=1, top=2, width=30, height=40
            ).table._tbl.xml
        ),
    )
    m.attempt("bad kwarg", lambda: shapes.add_table(2, 2, 1, 2, 30, 40, extra=1))
    m.record("ids", [s.shape_id for s in shapes])
    m.record("names", [s.name for s in shapes])
    m.record("xml", [str(s._element.xml) for s in shapes][:3])
    prs.save(f"{out}/add-table-arguments.pptx")
    m.record("completed", True)


@scenario
def scn_resize_rows_cols_propagates_frame(m, out):
    prs, slide = deck(m)
    shape = add_table(m, slide, 3, 3, 10, 20, 900, 600)
    table = shape.table
    m.record("start", [dims(shape), [c.width for c in table.columns]])
    table.columns[0].width = 100
    m.record("col 0", [dims(shape), [c.width for c in table.columns]])
    table.rows[1].height = 77
    m.record("row 1", [dims(shape), [r.height for r in table.rows]])
    for label, setter in (
        ("col float", lambda: setattr(table.columns[1], "width", 5.5)),
        ("col str", lambda: setattr(table.columns[1], "width", "5")),
        ("col none", lambda: setattr(table.columns[1], "width", None)),
        ("col huge", lambda: setattr(table.columns[1], "width", 10**30)),
        ("col neg", lambda: setattr(table.columns[1], "width", -5)),
        ("col bool", lambda: setattr(table.columns[1], "width", True)),
        ("row float", lambda: setattr(table.rows[2], "height", 5.5)),
        ("row str", lambda: setattr(table.rows[2], "height", "5")),
        ("row huge", lambda: setattr(table.rows[2], "height", 10**30)),
        ("row neg", lambda: setattr(table.rows[2], "height", -9)),
        ("row bool", lambda: setattr(table.rows[2], "height", False)),
    ):
        m.attempt(label, setter)
        m.attempt(
            label + " state",
            lambda: [
                dims(shape),
                [c.width for c in table.columns],
                [r.height for r in table.rows],
            ],
        )
    for label, idx in (
        ("neg", -1),
        ("len", 3),
        ("big", 10**6),
        ("huge", 10**30),
        ("float", 1.5),
        ("str", "a"),
        ("none", None),
        ("bool", True),
        ("slice", slice(0, 2)),
        ("tuple", (1,)),
    ):
        m.attempt(f"columns[{label}]", lambda i=idx: type(table.columns[i]))
        m.attempt(f"rows[{label}]", lambda i=idx: type(table.rows[i]))
        m.attempt(f"cells[{label}]", lambda i=idx: type(table.rows[0].cells[i]))
    table.columns[1].width = 100
    table.rows[2].height = 50
    m.record(
        "sequence",
        [
            len(table.columns),
            len(table.rows),
            len(table.rows[0].cells),
            [type(c) for c in table.columns],
            [type(r) for r in table.rows],
            [type(c) for c in table.rows[0].cells],
            [c.width for c in iter(table.columns)],
            list(map(type, table.rows)),
        ],
    )
    m.attempt(
        "columns iter twice", lambda: [list(table.columns), list(table.columns)] and 1
    )
    m.attempt("bool", lambda: [bool(table.columns), bool(table.rows)])
    m.attempt("hash rows", lambda: isinstance(hash(table.rows), int))
    m.attempt("column parent", lambda: table.columns[0]._parent is table.columns)
    m.attempt("row parent", lambda: table.rows[0]._parent is table.rows)
    m.attempt(
        "cell parent", lambda: table.rows[0].cells[0]._parent is table.rows[0].cells
    )
    m.attempt("notify", table.columns.notify_width_changed)
    m.attempt("notify rows", table.rows.notify_height_changed)
    m.attempt("notify table", table.notify_height_changed)
    m.attempt("notify args", table.notify_width_changed, 1)
    m.record("end", [dims(shape), str(table._tbl.xml)])
    prs.save(f"{out}/resize.pptx")
    again = m.root.Presentation(f"{out}/resize.pptx")
    t = again.slides[0].shapes[0].table
    m.record(
        "reopened",
        [
            dims(again.slides[0].shapes[0]),
            [c.width for c in t.columns],
            [r.height for r in t.rows],
        ],
    )
    m.record("completed", True)


@scenario
def scn_table_cells_and_iteration(m, out):
    prs = m.root.Presentation(m.fixture(CELLS))
    for s_idx, slide in enumerate(prs.slides):
        for sh_idx, shape in enumerate(slide.shapes):
            if not shape.has_table:
                continue
            table = shape.table
            label = f"slide {s_idx} shape {sh_idx}"
            cells = list(table.iter_cells())
            m.record(
                label,
                [
                    len(table.rows),
                    len(table.columns),
                    len(cells),
                    [c.text for c in cells],
                    [
                        [c.is_merge_origin, c.is_spanned, c.span_height, c.span_width]
                        for c in cells
                    ],
                    [
                        [
                            table.cell(r, c) == cells[r * len(table.columns) + c]
                            for c in range(len(table.columns))
                        ]
                        for r in range(len(table.rows))
                    ],
                ],
            )
            it = table.iter_cells()
            m.record(label + " iter", [iter(it) is it, type(next(it)).__name__])
            m.record(label + " rest", [len(list(it)), list(it)])
            for bad in (
                (-1, 0),
                (0, -1),
                (len(table.rows), 0),
                (0, len(table.columns)),
                (0.5, 0),
                ("a", 0),
                (None, 0),
                (10**30, 0),
                (0, 10**30),
                (True, True),
                (slice(0, 1), 0),
                (0, slice(0, 1)),
            ):
                m.attempt(f"{label} cell{bad}", lambda b=bad: type(table.cell(*b)))
            m.attempt(f"{label} cell few", table.cell, 1)
            m.attempt(
                f"{label} cell kw", lambda: type(table.cell(row_idx=0, col_idx=0))
            )
            m.attempt(f"{label} cell extra", table.cell, 0, 0, 0)
            m.record(
                f"{label} relations",
                [
                    table.cell(0, 0) == table.cell(0, 0),
                    table.cell(0, 0) != table.cell(0, 0),
                    table.cell(0, 0) is table.cell(0, 0),
                    table.cell(0, 0) == table.cell(0, 1),
                    table.cell(0, 0) == 5,
                    table.cell(0, 0) != 5,
                    table.cell(0, 0) == None,
                ],
            )
            m.attempt(f"{label} hash", hash, table.cell(0, 0))
            m.attempt(f"{label} in set", lambda: {table.cell(0, 0)})
            m.attempt(
                f"{label} row cells",
                lambda: [[c.text for c in r.cells] for r in table.rows],
            )
            m.attempt(
                f"{label} row cells len", lambda: [len(r.cells) for r in table.rows]
            )
            m.attempt(
                f"{label} parents",
                lambda: [
                    table.cell(0, 0)._parent is table,
                    table.cell(0, 0)._tc is table._tbl.tc(0, 0),
                ],
            )
    one = prs.slides[0].shapes[0].table
    it = one.iter_cells()
    first = next(it)
    first_row = one._tbl.xpath("a:tr")[0]
    first_row.getparent().remove(first_row)
    m.attempt("iter after row removed", lambda: [c.text for c in it])
    m.attempt("iter exhausted", lambda: list(it))
    m.attempt("iter after exhaustion next", next, it)
    m.record("first", type(first).__name__)
    m.record("completed", True)


@scenario
def scn_merge_every_cell_mixed_rectangle(m, out):
    prs, slide = deck(m)
    rows, cols = 3, 3
    coords = list(itertools.product(range(rows), range(cols)))
    for a, b in itertools.product(coords, coords):
        table = add_table(m, slide, rows, cols).table
        fill_texts(table)
        label = f"{a} -> {b}"
        m.attempt(label, table.cell(*a).merge, table.cell(*b))
        m.record(label + " spans", spans(table))
        m.record(label + " texts", texts(table))
        m.record(
            label + " roles",
            [
                [c.is_merge_origin, c.is_spanned, c.span_height, c.span_width]
                for c in table.iter_cells()
            ],
        )
    table = add_table(m, slide, 4, 5).table
    fill_texts(table)
    table.cell(1, 1).merge(table.cell(2, 3))
    m.record("mixed spans", spans(table))
    m.record("mixed xml", str(table._tbl.xml))
    m.record("mixed texts", texts(table))
    table.cell(0, 0).merge(table.cell(0, 4))
    table.cell(3, 0).merge(table.cell(3, 4))
    m.record("rows merged", [spans(table), texts(table)])
    table.cell(0, 0).split()
    m.record("after split", [spans(table), texts(table)])
    prs.save(f"{out}/merge-all.pptx")
    again = m.root.Presentation(f"{out}/merge-all.pptx")
    last = [s for s in again.slides[0].shapes if s.has_table][-1].table
    m.record("reopened", [spans(last), texts(last)])
    m.record("completed", True)


@scenario
def scn_merge_reversed_corners_overlap_cross_table_errors(m, out):
    prs, slide = deck(m)
    _, other_slide = deck(m)
    table = add_table(m, slide, 3, 3).table
    fill_texts(table)
    m.record("start", spans(table))
    m.attempt("bottom-right to top-left", table.cell(2, 2).merge, table.cell(0, 0))
    m.record("after reversed", [spans(table), texts(table)])
    m.attempt("overlap", table.cell(1, 1).merge, table.cell(2, 2))
    m.attempt("overlap inside", table.cell(0, 1).merge, table.cell(1, 2))
    m.attempt("overlap spanned corner", table.cell(1, 1).merge, table.cell(1, 1))
    m.record("after overlap", [spans(table), texts(table)])
    second = add_table(m, slide, 3, 3).table
    fill_texts(second)
    m.attempt("same slide other table", table.cell(0, 0).merge, second.cell(1, 1))
    m.attempt("same slide other table 2", second.cell(0, 0).merge, table.cell(1, 1))
    third = add_table(m, other_slide, 3, 3).table
    m.attempt("other presentation", second.cell(0, 0).merge, third.cell(1, 1))
    m.attempt("other presentation 2", third.cell(0, 0).merge, second.cell(1, 1))
    m.record("after cross", [spans(second), spans(third)])
    for label, other in (
        ("none", None),
        ("int", 5),
        ("str", "a"),
        ("shape", slide.shapes[0]),
        ("table", second),
        ("tuple", (1, 2)),
    ):
        m.attempt(f"merge with {label}", second.cell(0, 0).merge, other)
    m.attempt("merge no args", second.cell(0, 0).merge)
    m.attempt("merge kw", lambda: second.cell(2, 0).merge(other_cell=second.cell(2, 2)))
    m.attempt("merge extra", second.cell(0, 0).merge, second.cell(0, 0), 1)
    m.record("after bad", [spans(second), texts(second)])
    single = add_table(m, slide, 1, 1).table
    m.attempt("single", single.cell(0, 0).merge, single.cell(0, 0))
    m.record("single", spans(single))
    row = add_table(m, slide, 1, 4).table
    fill_texts(row)
    row.cell(0, 3).merge(row.cell(0, 1))
    m.record("row", [spans(row), texts(row)])
    col = add_table(m, slide, 4, 1).table
    fill_texts(col)
    col.cell(3, 0).merge(col.cell(1, 0))
    m.record("col", [spans(col), texts(col)])
    ragged = add_table(m, slide, 3, 3).table
    row_two = ragged._tbl.xpath("a:tr")[1]
    row_two.remove(row_two.xpath("a:tc")[2])
    m.attempt("ragged merge", ragged.cell(0, 0).merge, ragged.cell(2, 2))
    m.record("ragged state", spans(ragged))
    m.attempt("ragged merge 2", ragged.cell(0, 1).merge, ragged.cell(1, 1))
    m.record("ragged state 2", spans(ragged))
    prs.save(f"{out}/merge-errors.pptx")
    m.record("completed", True)


@scenario
def scn_split_restores(m, out):
    prs = m.root.Presentation(m.fixture(CELLS))
    for s_idx, slide in enumerate(prs.slides):
        for sh_idx, shape in enumerate(slide.shapes):
            if not shape.has_table:
                continue
            table = shape.table
            label = f"slide {s_idx} shape {sh_idx}"
            m.record(label + " before", [spans(table), texts(table)])
            for r, c in itertools.product(
                range(len(table.rows)), range(len(table.columns))
            ):
                cell = table.cell(r, c)
                m.attempt(f"{label} split ({r},{c})", cell.split)
            m.record(label + " after", [spans(table), texts(table)])
    prs2, slide = deck(m)
    table = add_table(m, slide, 4, 4).table
    fill_texts(table)
    table.cell(0, 0).merge(table.cell(2, 2))
    m.record("merged", [spans(table), texts(table)])
    m.attempt("split spanned", table.cell(0, 1).split)
    m.attempt("split args", table.cell(0, 0).split, 1)
    m.attempt("split", table.cell(0, 0).split)
    m.record("split", [spans(table), texts(table)])
    m.attempt("split again", table.cell(0, 0).split)
    m.attempt("resplit unmerged", table.cell(3, 3).split)
    table.cell(1, 1).merge(table.cell(2, 3))
    cell = table.cell(1, 1)
    odd = cell._tc
    odd.set("gridSpan", "9")
    m.attempt("split span beyond table", cell.split)
    m.record("beyond", spans(table))
    odd.set("gridSpan", "2")
    odd.set("rowSpan", "-3")
    m.attempt("split negative rowSpan", cell.split)
    m.record("negative", spans(table))
    odd.set("rowSpan", "0")
    odd.set("gridSpan", "3")
    m.attempt("split zero rowSpan", cell.split)
    m.record("zero", spans(table))
    odd.set("gridSpan", "99999999999999999999999")
    m.attempt("split huge gridSpan", cell.split)
    odd.set("gridSpan", "x")
    m.attempt("split bad gridSpan", cell.split)
    m.attempt("bad gridSpan role", lambda: cell.is_merge_origin)
    prs2.save(f"{out}/split.pptx")
    m.record("completed", True)


@scenario
def scn_cell_margins_anchor_fill(m, out):
    prs = m.root.Presentation(m.fixture(CELLS))
    MSO_ANCHOR = m.imp("enum.text").MSO_ANCHOR
    table = prs.slides[0].shapes[0].table
    cell = table.cell(0, 0)
    sides = ("left", "right", "top", "bottom")
    m.record(
        "margins",
        [
            [type(getattr(cell, f"margin_{s}")), getattr(cell, f"margin_{s}")]
            for s in sides
        ],
    )
    m.record(
        "default margins", [getattr(table.cell(1, 0), f"margin_{s}") for s in sides]
    )
    fresh_prs, slide = deck(m)
    fresh = add_table(m, slide, 2, 2).table
    target = fresh.cell(0, 0)
    for side in sides:
        name = f"margin_{side}"
        m.record(
            f"{name} default", [getattr(target, name), type(getattr(target, name))]
        )
        for value in (
            *ODD,
            45720,
            91440,
            2**31 - 1,
            2**31,
            -(2**31),
            -(2**31) - 1,
            2**63,
            True,
        ):
            label = f"{name} = {value!r}"
            m.attempt(label, setattr, target, name, value)
            m.attempt(
                label + " now",
                lambda: [getattr(target, name), type(getattr(target, name))],
            )
        m.attempt(f"{name} none", setattr, target, name, None)
        m.attempt(
            f"{name} cleared", lambda: [getattr(target, name), str(target._tc.xml)]
        )
    untouched = fresh.cell(1, 1)
    m.attempt("none on bare cell", setattr, untouched, "margin_left", None)
    m.record("bare tcPr", str(untouched._tc.xml))
    m.attempt("static", lambda: untouched._validate_margin_value("a"))
    m.attempt("static ok", lambda: untouched._validate_margin_value(5))
    m.attempt("static none", lambda: untouched._validate_margin_value(None))
    m.attempt("static tuple", lambda: untouched._validate_margin_value((1, 2)))
    m.attempt("static one-tuple", lambda: untouched._validate_margin_value((1,)))
    m.attempt("static class", lambda: type(untouched)._validate_margin_value(1.5))
    for label, idx in (("inherited", (0, 1)), ("middle", (0, 2)), ("bottom", (0, 3))):
        anchor = table.cell(*idx).vertical_anchor
        m.record(f"anchor {label}", [anchor, type(anchor)])
    for value in (
        *ODD,
        MSO_ANCHOR.TOP,
        MSO_ANCHOR.MIDDLE,
        MSO_ANCHOR.BOTTOM,
        MSO_ANCHOR.MIDDLE,
        "ctr",
        "mixed",
    ):
        label = f"anchor = {value!r}"
        m.attempt(label, setattr, target, "vertical_anchor", value)
        m.attempt(label + " now", lambda: target.vertical_anchor)
    m.attempt("anchor none", setattr, target, "vertical_anchor", None)
    m.attempt("anchor cleared", lambda: [target.vertical_anchor, str(target._tc.xml)])
    m.attempt("anchor none bare", setattr, untouched, "vertical_anchor", None)
    m.record("anchor bare xml", str(untouched._tc.xml))
    fill = target.fill
    m.record(
        "fill",
        [type(fill), fill is target.fill, fill.type, xml_of(target._tc, "a:tcPr")],
    )
    fill.solid()
    fill.fore_color.rgb = m.imp("dml.color").RGBColor(1, 2, 3)
    m.record("solid", [fill.type, fill.fore_color.rgb, xml_of(target._tc, "a:tcPr")])
    fill.gradient()
    m.record("gradient", [fill.type, xml_of(target._tc, "a:tcPr")])
    fill.patterned()
    m.record("patterned", [fill.type, xml_of(target._tc, "a:tcPr")])
    fill.background()
    m.record("background", [fill.type, xml_of(target._tc, "a:tcPr")])
    other = fresh.cell(1, 0).fill
    m.record("other fill", [other.type, str(fresh.cell(1, 0)._tc.xml)])
    for text in (
        "",
        "one",
        "a\nb",
        "a\vb",
        "a\n",
        "\n",
        " ",
        "a\x07b",
        "é",
        "\t",
        5,
        None,
        b"x",
        ["a"],
    ):
        label = f"text = {text!r}"
        m.attempt(label, setattr, fresh.cell(1, 1), "text", text)
        m.attempt(
            label + " now",
            lambda: [fresh.cell(1, 1).text, xml_of(fresh.cell(1, 1)._tc, "a:txBody")],
        )
    cell11 = fresh.cell(1, 1)
    m.record(
        "text frame",
        [
            type(cell11.text_frame),
            cell11.text_frame is cell11.text_frame,
            cell11.text_frame._parent is cell11,
            cell11.text_frame._txBody.tag,
        ],
    )
    m.record("text frame paragraphs", [p.text for p in cell11.text_frame.paragraphs])
    tc = cell11._tc
    tc.remove(tc.xpath("a:txBody")[0])
    m.record("no txBody", [cell11.text, str(tc.xml)])
    m.attempt("text frame regenerates", lambda: str(cell11.text_frame._txBody.xml))
    fresh_prs.save(f"{out}/cell-props.pptx")
    again = m.root.Presentation(f"{out}/cell-props.pptx")
    t = again.slides[0].shapes[0].table
    m.record(
        "reopened",
        [
            [getattr(t.cell(0, 0), f"margin_{s}") for s in sides],
            t.cell(0, 0).vertical_anchor,
            t.cell(0, 0).fill.type,
            t.cell(1, 1).text,
        ],
    )
    m.record("completed", True)


@scenario
def scn_chart_on_table_frame_raises(m, out):
    prs, slide = deck(m)
    MSO_SHAPE_TYPE = m.imp("enum.shapes").MSO_SHAPE_TYPE
    shape = add_table(m, slide, 2, 2)
    m.attempt("chart", lambda: shape.chart)
    m.attempt("table", lambda: type(shape.table))
    m.record(
        "kinds",
        [shape.has_chart, shape.has_table, shape.shape_type == MSO_SHAPE_TYPE.TABLE],
    )
    deck_prs = m.root.Presentation(m.fixture(CHART))
    for s_idx, s in enumerate(deck_prs.slides):
        for i, sh in enumerate(s.shapes):
            label = f"chart deck {s_idx}.{i}"
            if type(sh).__name__ != "GraphicFrame":
                continue
            m.record(
                label,
                [sh.has_chart, sh.has_table, sh.shape_type == MSO_SHAPE_TYPE.CHART],
            )
            m.attempt(label + " table", lambda sh=sh: sh.table)
            if not sh.has_chart:
                m.attempt(label + " chart", lambda sh=sh: sh.chart)
    ole_prs = m.root.Presentation(m.fixture(OLE))
    for s_idx, s in enumerate(ole_prs.slides):
        for i, sh in enumerate(s.shapes):
            if type(sh).__name__ != "GraphicFrame":
                continue
            label = f"ole deck {s_idx}.{i}"
            m.record(label, [sh.has_chart, sh.has_table, sh.shape_type])
            m.attempt(label + " table", lambda sh=sh: sh.table)
            m.attempt(label + " chart", lambda sh=sh: sh.chart)
    gd = shape._element.xpath("a:graphic/a:graphicData")[0]
    for uri in (
        "foobar",
        "",
        "http://schemas.openxmlformats.org/drawingml/2006/diagram",
        "http://schemas.openxmlformats.org/presentationml/2006/ole",
    ):
        gd.set("uri", uri)
        label = f"uri {uri!r}"
        m.record(label, [shape.has_chart, shape.has_table, shape.shape_type])
        m.attempt(label + " table", lambda: shape.table)
        m.attempt(label + " chart", lambda: shape.chart)
    gd.attrib.pop("uri")
    m.attempt("no uri has_chart", lambda: shape.has_chart)
    m.attempt("no uri has_table", lambda: shape.has_table)
    m.attempt("no uri shape_type", lambda: shape.shape_type)
    m.attempt("shadow", lambda: shape.shadow)
    prs.save(f"{out}/chart-on-table.pptx")
    m.record("completed", True)
