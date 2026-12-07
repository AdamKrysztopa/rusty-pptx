"""`pptx.oxml.table`: `CT_Table` and its flags, `new_tbl`, `CT_TableCell` roles, spans, margins, text and paragraph
moves, and `CT_TableRow` / `CT_TableGrid` adders. The merge range of `TcRange` is reached through `_Cell.merge` and
`split` over tables of every awkward shape."""

# ruff: noqa: B023
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import itertools

from tests.oracle.harness import scenario

NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def tools(m):
    return (
        m.imp("oxml").parse_xml,
        m.imp("oxml.table").CT_Table,
        m.imp("oxml.table").CT_TableCell,
        m.imp("table"),
    )


def tc(text="", attrs="", extra=""):
    body = f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p>" if text else "<a:p/>"
    return f"<a:tc{attrs}><a:txBody><a:bodyPr/><a:lstStyle/>{body}</a:txBody><a:tcPr/>{extra}</a:tc>"


def grid_xml(rows, cols, body=None, tbl_attrs="", pr=""):
    rows_xml = "".join(
        '<a:tr h="10">'
        + "".join(tc(f"c{r * cols + c}") for c in range(cols))
        + "</a:tr>"
        for r in range(rows)
    )
    grid = "<a:tblGrid>" + '<a:gridCol w="10"/>' * cols + "</a:tblGrid>"
    return f"<a:tbl {NS}{tbl_attrs}>{pr}{grid}{body if body is not None else rows_xml}</a:tbl>"


def spans(tbl):
    return [
        [t.get("rowSpan"), t.get("gridSpan"), t.get("hMerge"), t.get("vMerge")]
        for t in tbl.iter_tcs()
    ]


def texts(tbl):
    return [t.text for t in tbl.iter_tcs()]


def norm(value):
    if isinstance(value, (list, tuple)):
        return [norm(v) for v in value]
    if hasattr(value, "xpath") and hasattr(value, "tag"):
        return ["element", value.tag]
    return value


@scenario
def scn_oxml_new_tbl(m, out):
    _, CT_Table, CT_TableCell, _ = tools(m)
    for args in (
        (1, 1, 10, 10),
        (2, 3, 100, 50),
        (3, 3, 10, 10),
        (3, 3, 2, 2),
        (2, 2, 0, 0),
        (2, 2, -10, -9),
        (2, 3, 7, 11),
        (5, 7, 12345, 6789),
        (1, 1, 27273042316900, 27273042316900),
        (2, 2, 27273042316900, 27273042316900),
        (True, True, 10, 10),
        (0, 3, 100, 50),
        (3, 0, 100, 50),
        (2.0, 3, 100, 50),
        (2, 3.0, 100, 50),
        (2, 3, 100.0, 50),
        (2, 3, 100, 50.5),
        (2, 3, 10**30, 50),
        (2, 3, 100, -(10**30)),
        ("2", 3, 100, 50),
        (2, None, 100, 50),
        (2, 3, "100", 50),
        (2, 3, 100),
        (2, 3, 100, 50, "{ABC}", 1),
    ):
        label = f"new_tbl{args}"
        m.attempt(label, lambda a=args: str(CT_Table.new_tbl(*a).xml))
    for style in (
        "{X}",
        "",
        None,
        5,
        ("a",),
        ("a", "b"),
        (),
        b"x",
        "&amp;",
        "<",
        "%s",
        "%",
    ):
        m.attempt(
            f"style {style!r}",
            lambda s=style: str(CT_Table.new_tbl(1, 1, 10, 10, s).xml),
        )
        m.attempt(
            f"style kw {style!r}",
            lambda s=style: str(CT_Table.new_tbl(1, 1, 10, 10, tableStyleId=s).xml),
        )
    m.attempt(
        "kwargs", lambda: str(CT_Table.new_tbl(rows=1, cols=2, width=10, height=10).xml)
    )
    m.attempt("bad kwarg", lambda: CT_Table.new_tbl(1, 1, 10, 10, nope=1))
    tbl = CT_Table.new_tbl(2, 2, 20, 20)
    m.attempt("via instance", lambda: str(tbl.new_tbl(1, 1, 10, 10).xml))
    m.record("tmpl", [CT_Table._tbl_tmpl(), tbl._tbl_tmpl()])
    m.attempt("tmpl args", CT_Table._tbl_tmpl, 1)
    m.record(
        "cell new",
        [str(CT_TableCell.new().xml), str(tbl.xpath("a:tr/a:tc")[0].new().xml)],
    )
    m.attempt("cell new args", CT_TableCell.new, 1)
    m.record("tag", [tbl.tag, [c.tag for c in tbl], tbl.xpath("a:tr")[0].get("h")])
    m.record("completed", True)


@scenario
def scn_oxml_table_flags(m, out):
    parse_xml, _, _, _ = tools(m)
    flags = ("bandCol", "bandRow", "firstCol", "firstRow", "lastCol", "lastRow")
    for label, attrs in (
        ("none", ""),
        ("true", ' firstRow="1" bandRow="true" lastCol="0" bandCol="false"'),
        ("odd", ' firstRow="yes"'),
        ("empty", ' firstRow=""'),
        ("spaces", ' firstRow=" 1 "'),
        ("upper", ' firstRow="TRUE"'),
    ):
        tbl = parse_xml(
            grid_xml(1, 1, pr=f"<a:tblPr{attrs}/>" if label != "none" else "")
        )
        for name in flags:
            m.attempt(f"{label} {name}", getattr, tbl, name)
    tbl = parse_xml(grid_xml(1, 1))
    for name in flags:
        for value in (
            True,
            False,
            1,
            0,
            1.0,
            0.0,
            None,
            "x",
            "",
            (1,),
            (1, 2),
            (),
            [],
            2,
            -1,
            object,
        ):
            label = f"{name} = {value!r}"
            m.attempt(label, setattr, tbl, name, value)
            m.attempt(label + " now", getattr, tbl, name)
        m.record(f"{name} xml", str(tbl.xml))
    m.attempt("get helper", tbl._get_boolean_property, "firstRow")
    m.attempt("get helper tag", tbl._get_boolean_property, "tag")
    m.attempt("get helper unknown", tbl._get_boolean_property, "nope")
    m.attempt("get helper int", tbl._get_boolean_property, 5)
    m.attempt("get helper none", tbl._get_boolean_property, None)
    m.attempt("set helper", tbl._set_boolean_property, "lastRow", True)
    m.attempt("set helper bad", tbl._set_boolean_property, "lastRow", "x")
    m.attempt("set helper tuple", tbl._set_boolean_property, "lastRow", (1,))
    m.attempt("set helper name", tbl._set_boolean_property, "nope", True)
    m.attempt("set helper int name", tbl._set_boolean_property, 5, True)
    m.attempt("set helper args", tbl._set_boolean_property, "lastRow")
    m.record("final", str(tbl.xml))
    m.record("completed", True)


@scenario
def scn_oxml_table_rows_columns_and_cells(m, out):
    parse_xml, _, _, _ = tools(m)
    tbl = parse_xml(grid_xml(3, 4))
    for label, idx in itertools.product(
        ("row", "col"),
        (
            0,
            1,
            2,
            3,
            4,
            -1,
            -3,
            -4,
            -5,
            10**30,
            -(10**30),
            1.0,
            "0",
            None,
            True,
            slice(0, 1),
            (0,),
        ),
    ):
        r, c = (idx, 0) if label == "row" else (0, idx)
        m.attempt(
            f"tc{(r, c)}",
            lambda r=r, c=c: (
                norm(tbl.tc(r, c)) if not isinstance(tbl.tc(r, c), list) else "list"
            ),
        )
    m.attempt("tc few", tbl.tc, 1)
    m.attempt("tc kw", lambda: norm(tbl.tc(row_idx=1, col_idx=1)))
    m.attempt("tc extra", tbl.tc, 1, 1, 1)
    m.record("iter", [texts(tbl), [x.tag for x in tbl.iter_tcs()][:2]])
    it = tbl.iter_tcs()
    m.record("iter protocol", [iter(it) is it, it.__next__().text])
    m.attempt("iter args", tbl.iter_tcs, 1)
    rows = tbl.xpath("a:tr")
    it = tbl.iter_tcs()
    first = next(it)
    extra = parse_xml(tc("late").replace("<a:tc>", f"<a:tc {NS}>"))
    rows[1].append(extra)
    tbl.remove(rows[2])
    m.record("mutated while iterating", [first.text, [t.text for t in it]])
    again = tbl.iter_tcs()
    new_row = parse_xml(f'<a:tr {NS} h="3"/>')
    tbl.append(new_row)
    m.record("rows snapshot", [len(list(again)), len(list(tbl.iter_tcs()))])
    for height in (
        5,
        0,
        -3,
        10**30,
        1.5,
        "5",
        None,
        True,
        27273042316900,
        27273042316901,
        -27273042329600,
        -27273042329601,
    ):
        m.attempt(
            f"add_tr({height!r})", lambda h=height: norm(tbl.add_tr(h)) if True else 0
        )
        m.attempt(f"add_tr kw {height!r}", lambda h=height: norm(tbl.add_tr(height=h)))
    m.record("rows", [t.get("h") for t in tbl.xpath("a:tr")])
    m.attempt("add_tr args", tbl.add_tr)
    grid = tbl.xpath("a:tblGrid")[0]
    for width in (5, 0, -3, 10**30, 1.5, "5", None, True):
        m.attempt(f"add_gridCol({width!r})", lambda w=width: norm(grid.add_gridCol(w)))
        m.attempt(
            f"add_gridCol kw {width!r}", lambda w=width: norm(grid.add_gridCol(width=w))
        )
    m.record("grid", [g.get("w") for g in grid])
    m.attempt("add_gridCol args", grid.add_gridCol)
    row = tbl.xpath("a:tr")[0]
    before = len(row)
    m.record("add_tc", [norm(row.add_tc()), len(row) - before, str(row[-1].xml)])
    m.attempt("add_tc args", row.add_tc, 1)
    m.record("row_idx", [r.row_idx for r in tbl.xpath("a:tr")])
    m.record("cell idx", [[t.row_idx, t.col_idx] for t in tbl.iter_tcs()][:6])
    m.record("tbl of cell", [t.tbl is tbl for t in tbl.iter_tcs()][:3])
    loose = parse_xml(tc("x").replace("<a:tc>", f"<a:tc {NS}>"))
    m.attempt("loose col_idx", lambda: loose.col_idx)
    m.attempt("loose row_idx", lambda: loose.row_idx)
    m.attempt("loose tbl", lambda: loose.tbl)
    loose_row = parse_xml(f'<a:tr {NS} h="1"/>')
    m.attempt("loose tr row_idx", lambda: loose_row.row_idx)
    m.attempt(
        "new tc", lambda: [str(loose_row._new_tc().xml), str(loose_row.add_tc().xml)]
    )
    odd_parent = parse_xml(f"<a:tblGrid {NS}><a:tc/></a:tblGrid>")
    m.attempt("tc in grid row_idx", lambda: odd_parent[0].row_idx)
    m.attempt("tc in grid col_idx", lambda: odd_parent[0].col_idx)
    m.attempt("tc in grid tbl", lambda: odd_parent[0].tbl)
    commented = parse_xml(
        grid_xml(1, 2, body='<a:tr h="1"><!--c--><a:tc/><!--d--><a:tc/></a:tr>')
    )
    m.record(
        "commented",
        [
            [t.col_idx for t in commented.iter_tcs()],
            [t.row_idx for t in commented.iter_tcs()],
        ],
    )
    nested = parse_xml(
        f'<a:tbl {NS}><a:tblGrid/><a:tr h="1"><a:tc><a:txBody><a:bodyPr/><a:p/><a:tbl><a:tblGrid/><a:tr h="1"><a:tc/></a:tr></a:tbl></a:txBody></a:tc></a:tr></a:tbl>'
    )
    inner = nested.xpath(".//a:tbl")[0]
    m.record("nested", [nested.xpath(".//a:tc")[1].tbl is nested, inner.tag])
    m.record("completed", True)


@scenario
def scn_oxml_cell_members(m, out):
    parse_xml, _, _, _ = tools(m)
    MSO_ANCHOR = m.imp("enum.text").MSO_ANCHOR
    attrs_cases = (
        "",
        ' gridSpan="2"',
        ' gridSpan="2" vMerge="1"',
        ' rowSpan="2"',
        ' rowSpan="2" hMerge="1"',
        ' gridSpan="2" rowSpan="2"',
        ' hMerge="1"',
        ' vMerge="1"',
        ' hMerge="1" vMerge="1"',
        ' gridSpan="0"',
        ' gridSpan="-2"',
        ' gridSpan="x"',
        ' rowSpan="x"',
        ' gridSpan=" 3 "',
        ' gridSpan="99999999999999999999999999"',
        ' rowSpan="-99999999999999999999999999"',
        ' hMerge="true"',
        ' hMerge="2"',
        ' hMerge="yes"',
        ' vMerge="false"',
    )
    for attrs in attrs_cases:
        t = parse_xml(
            f"<a:tc {NS}{attrs}><a:txBody><a:bodyPr/><a:p/></a:txBody></a:tc>"
        )
        for name in ("is_merge_origin", "is_spanned"):
            m.attempt(f"{attrs!r} {name}", getattr, t, name)
    t = parse_xml(f"<a:tc {NS}><a:txBody><a:bodyPr/><a:p/></a:txBody></a:tc>")
    for name in ("marL", "marR", "marT", "marB"):
        m.attempt(
            f"{name} bare", lambda n=name: [getattr(t, n), type(getattr(t, n)).__name__]
        )
        for value in (
            5,
            0,
            -5,
            2**31 - 1,
            2**31,
            -(2**31),
            -(2**31) - 1,
            10**30,
            None,
            1.5,
            "5",
            True,
            (1,),
            object,
        ):
            label = f"{name} = {value!r}"
            m.attempt(label, setattr, t, name, value)
            m.attempt(
                label + " now",
                lambda n=name: [getattr(t, n), type(getattr(t, n)).__name__],
            )
        m.attempt(f"{name} clear", setattr, t, name, None)
    m.record("tcPr", [str(c.xml) for c in t.xpath("a:tcPr")])
    for raw in ("5", " 5 ", "1_0", "+7", "-0", "x", "", "1.5", "٣", "0x10", "9" * 5000):
        t2 = parse_xml(f'<a:tc {NS}><a:tcPr marL="{raw}" marT="{raw}"/></a:tc>')
        m.attempt(f"raw mar {raw[:12]!r}", lambda: [t2.marL, t2.marT])
    for anchor in ("t", "ctr", "b", "just", "dist", "x", ""):
        t3 = parse_xml(f'<a:tc {NS}><a:tcPr anchor="{anchor}"/></a:tc>')
        m.attempt(f"anchor {anchor!r}", getattr, t3, "anchor")
    t4 = parse_xml(f"<a:tc {NS}/>")
    m.attempt("anchor bare", getattr, t4, "anchor")
    m.attempt("anchor none on bare", setattr, t4, "anchor", None)
    m.record("bare xml", str(t4.xml))
    for value in (MSO_ANCHOR.MIDDLE, MSO_ANCHOR.TOP, None, "ctr", 5, MSO_ANCHOR.MIXED):
        m.attempt(f"anchor = {value!r}", setattr, t4, "anchor", value)
        m.attempt(f"anchor now {value!r}", getattr, t4, "anchor")
    m.record("tcPr after anchor", str(t4.xml))
    m.attempt("get_marX", t4._get_marX, "marL", 5)
    m.attempt("get_marX default", t4._get_marX, "nope", 7)
    m.attempt("get_marX float default", t4._get_marX, "nope", 7.9)
    m.attempt("get_marX str default", t4._get_marX, "nope", "12")
    m.attempt("get_marX bad default", t4._get_marX, "nope", "x")
    m.attempt("get_marX none default", t4._get_marX, "nope", None)
    bare = parse_xml(f"<a:tc {NS}/>")
    m.attempt("get_marX bare float", bare._get_marX, "marL", 7.9)
    m.attempt("get_marX bare str", bare._get_marX, "marL", "12")
    m.attempt("set_marX none bare", bare._set_marX, "marL", None)
    m.attempt("set_marX", bare._set_marX, "marL", 9)
    m.attempt("set_marX bad name", bare._set_marX, "nope", 9)
    m.attempt("set_marX int name", bare._set_marX, 5, 9)
    m.attempt("set_marX args", bare._set_marX, "marL")
    m.record("set_marX xml", str(bare.xml))
    texts_cases = (
        "",
        "<a:p/>",
        "<a:p><a:r><a:t>a</a:t></a:r></a:p>",
        "<a:p><a:r><a:t>a</a:t></a:r></a:p><a:p><a:r><a:t>b</a:t></a:r><a:br/><a:r><a:t>c</a:t></a:r></a:p>",
        "<a:p/><a:p/>",
        "<a:p><a:r><a:t> </a:t></a:r></a:p>",
    )
    for body in texts_cases:
        t5 = parse_xml(f"<a:tc {NS}><a:txBody><a:bodyPr/>{body}</a:txBody></a:tc>")
        m.attempt(f"text {body[:40]!r}", getattr, t5, "text")
    m.attempt("text without txBody", getattr, parse_xml(f"<a:tc {NS}/>"), "text")
    m.attempt("new txBody", lambda: str(t4._new_txBody().xml))
    gradient = parse_xml(f"<a:tcPr {NS}/>")
    m.attempt("grad fill", lambda: str(gradient._new_gradFill().xml))
    for src_body, dst_body in itertools.product(
        (
            "<a:p/>",
            "<a:p><a:r><a:t>s</a:t></a:r></a:p>",
            "<a:p><a:r><a:t>s1</a:t></a:r></a:p><a:p><a:r><a:t>s2</a:t></a:r></a:p>",
            "<a:p/><a:p/>",
        ),
        ("<a:p/>", "<a:p><a:r><a:t>d</a:t></a:r></a:p>", "<a:p/><a:p/>"),
    ):
        pair = parse_xml(
            f"<a:tr {NS}><a:tc><a:txBody><a:bodyPr/>{dst_body}</a:txBody></a:tc>"
            f"<a:tc><a:txBody><a:bodyPr/>{src_body}</a:txBody></a:tc></a:tr>"
        )
        dst, src = pair[0], pair[1]
        label = f"append {src_body[:25]!r} to {dst_body[:25]!r}"
        m.attempt(label, dst.append_ps_from, src)
        m.record(label + " xml", str(pair.xml))
    pair = parse_xml(f"<a:tr {NS}><a:tc/><a:tc/></a:tr>")
    m.attempt("append between bare", pair[0].append_ps_from, pair[1])
    m.record("append bare xml", str(pair.xml))
    m.attempt("append from none", pair[0].append_ps_from, None)
    m.attempt("append from self", pair[0].append_ps_from, pair[0])
    m.attempt("append args", pair[0].append_ps_from)
    other = parse_xml(
        f"<a:tc {NS}><a:txBody><a:bodyPr/><a:p><a:r><a:t>far</a:t></a:r></a:p></a:txBody></a:tc>"
    )
    m.attempt("append from other document", pair[0].append_ps_from, other)
    m.record("other document xml", [str(pair.xml), str(other.xml)])
    m.record("completed", True)


@scenario
def scn_oxml_tc_range_through_merge_and_split(m, out):
    parse_xml, _, _, tablemod = tools(m)
    Table, _Cell = tablemod.Table, tablemod._Cell

    class Frame:
        part = None
        height = 0
        width = 0

    def table_of(xml):
        return Table(parse_xml(xml), Frame())

    def corners(rows, cols):
        coords = list(itertools.product(range(rows), range(cols)))
        return [(a, b) for a in coords for b in coords]

    for label, make in (
        ("plain 2x3", lambda: grid_xml(2, 3)),
        (
            "with comments",
            lambda: grid_xml(
                2,
                3,
                body="".join(
                    '<a:tr h="1"><!--c-->'
                    + "".join(tc(f"c{r * 3 + c}") for c in range(3))
                    + "</a:tr>"
                    for r in range(2)
                ),
            ),
        ),
        (
            "ragged",
            lambda: grid_xml(
                2,
                3,
                body='<a:tr h="1">'
                + tc("a")
                + tc("b")
                + tc("c")
                + "</a:tr>"
                + '<a:tr h="1">'
                + tc("d")
                + tc("e")
                + "</a:tr>",
            ),
        ),
        (
            "preset spans",
            lambda: grid_xml(
                2,
                3,
                body='<a:tr h="1">'
                + tc("a", ' gridSpan="2"')
                + tc("b", ' hMerge="1"')
                + tc("c")
                + "</a:tr>"
                + '<a:tr h="1">'
                + tc("d")
                + tc("e")
                + tc("f")
                + "</a:tr>",
            ),
        ),
        (
            "extLst row",
            lambda: grid_xml(
                1,
                2,
                body='<a:tr h="1">' + tc("a") + tc("b") + "<a:extLst/></a:tr>",
            ),
        ),
    ):
        rows = 2 if "1" not in label else 1
        cols = 3 if "extLst" not in label else 2
        for a, b in corners(rows, cols):
            t = table_of(make())
            name = f"{label} {a}->{b}"

            def go(t=t, a=a, b=b):
                t.cell(*a).merge(t.cell(*b))

            m.attempt(name, go)
            m.record(name + " xml", [spans(t._tbl), texts(t._tbl)])
            m.attempt(name + " split", lambda t=t, a=a: t.cell(*a).split())
            m.record(name + " split xml", spans(t._tbl))
    rows = table_of(grid_xml(2, 2))
    stray = parse_xml(grid_xml(1, 1))
    other = Table(stray, Frame())
    m.attempt("merge across documents", rows.cell(0, 0).merge, other.cell(0, 0))
    detached = _Cell(parse_xml(tc("x").replace("<a:tc>", f"<a:tc {NS}>")), rows)
    m.attempt("merge detached", rows.cell(0, 0).merge, detached)
    m.attempt("merge from detached", detached.merge, rows.cell(0, 0))
    m.attempt("split detached", detached.split)
    huge = table_of(
        grid_xml(
            2,
            2,
            body='<a:tr h="1">'
            + tc("a", ' gridSpan="99999999999999999999999"')
            + tc("b")
            + '</a:tr><a:tr h="1">'
            + tc("c")
            + tc("d")
            + "</a:tr>",
        )
    )
    m.attempt("huge span split", huge.cell(0, 0).split)
    m.attempt("huge span origin", lambda: huge.cell(0, 0).is_merge_origin)
    neg = table_of(
        grid_xml(
            2,
            2,
            body='<a:tr h="1">'
            + tc("a", ' gridSpan="2" rowSpan="-1"')
            + tc("b")
            + '</a:tr><a:tr h="1">'
            + tc("c")
            + tc("d")
            + "</a:tr>",
        )
    )
    m.attempt("negative rowSpan split", neg.cell(0, 0).split)
    m.record("negative state", spans(neg._tbl))
    wide = table_of(
        grid_xml(
            2,
            2,
            body='<a:tr h="1">'
            + tc("a", ' gridSpan="-1"')
            + tc("b")
            + '</a:tr><a:tr h="1">'
            + tc("c")
            + tc("d")
            + "</a:tr>",
        )
    )
    m.attempt("negative gridSpan origin", lambda: wide.cell(0, 0).is_merge_origin)
    m.record("completed", True)
