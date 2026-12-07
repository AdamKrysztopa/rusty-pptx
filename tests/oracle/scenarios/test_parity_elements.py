"""The members xmlchemy generates, on every element class."""

import io
import json
import pathlib

from tests.oracle import images
from tests.oracle.harness import scenario
from tests.oracle.parity_kit import outcome, tree

REPO = pathlib.Path(__file__).resolve().parents[3]


def element_classes():
    rows = json.loads((REPO / "contracts" / "oxml.json").read_text("utf-8"))["rows"]
    members = {}
    for row in rows:
        if row["kind"] == "child":
            owner = row["id"].rsplit(".", 1)[0]
            members.setdefault(owner, []).extend(
                [(n, "child") for n in [row["id"].rsplit(".", 1)[1], *row["generated"]]]
            )
        elif row["kind"] == "attribute":
            owner, name = row["id"].rsplit(".", 1)
            members.setdefault(owner, []).append((name, "attribute"))
    for row in rows:
        if row["kind"] != "element" or not row.get("tags"):
            continue
        found = {}
        for ancestor in row["mro"]:
            for name, kind in members.get(ancestor, ()):
                found.setdefault(name, kind)
        yield row["id"].rsplit(".", 1)[1], row["tags"][0], sorted(found.items())


def blank(m, tag):
    nsdecls = m.imp("oxml.ns").nsdecls
    prefixes = dict.fromkeys((tag.split(":")[0], "a", "r", "p"))
    return m.imp("oxml").parse_xml(f"<{tag} {nsdecls(*prefixes)}/>")


def drive(m, tag, name):
    el = blank(m, tag)
    if name.startswith("_insert_"):
        prop = name[len("_insert_") :]
        return [
            outcome(m, lambda: getattr(el, name)(getattr(el, "_new_" + prop)())),
            tree(el),
            outcome(m, lambda: getattr(el, name)()),
        ]
    if name.startswith(("_add_", "_new_", "_remove", "get_or_", "add_")):
        steps = []
        for _ in range(2):
            steps.append(outcome(m, lambda: getattr(el, name)()))
            steps.append(tree(el))
        steps.append(outcome(m, lambda: getattr(el, name)(1)))
        if not name.startswith("_add_"):
            steps.append(outcome(m, lambda: getattr(el, name)(zz=1)))
        return steps
    steps = [outcome(m, lambda: getattr(el, name))]
    for add in (f"_add_{name}", f"get_or_add_{name}"):
        other = blank(m, tag)
        try:
            getattr(other, add)()
        except AttributeError:
            continue
        except Exception as exc:  # noqa: BLE001
            steps.append(type(exc).__name__)
            continue
        steps.append(outcome(m, lambda e=other: getattr(e, name)))
    steps.append(outcome(m, lambda: setattr(el, name, None)))
    return steps


ASSIGNED = (None, "x", "1", "ctr", b"x", 0, 1, -1, 100000, True, 2.5)


def members_of_enums(m):
    return (
        m.imp("util").Emu(5),
        m.imp("enum.dml").MSO_THEME_COLOR.ACCENT_1,
        m.imp("enum.dml").MSO_LINE.DASH,
        m.imp("enum.shapes").MSO_SHAPE.OVAL,
        m.imp("enum.shapes").PP_PLACEHOLDER.TITLE,
        m.imp("enum.text").MSO_ANCHOR.MIDDLE,
        m.imp("enum.text").PP_ALIGN.CENTER,
        m.imp("enum.text").MSO_UNDERLINE.WAVY_LINE,
        m.imp("enum.chart").XL_AXIS_CROSSES.MAXIMUM,
    )


def assign(m, tag, name):
    steps = [outcome(m, lambda: getattr(blank(m, tag), name))]
    for value in (*ASSIGNED, *members_of_enums(m)):
        el = blank(m, tag)
        steps.append(outcome(m, lambda e=el, v=value: setattr(e, name, v)))
        steps.append(tree(el))
        steps.append(outcome(m, lambda e=el: getattr(e, name)))
    return steps


@scenario(owner="T30", min_results=150)
def scn_every_generated_element_member(m, out):
    for cls, tag, members in element_classes():
        m.record(
            f"{cls} {tag}",
            [
                [name, (assign if kind == "attribute" else drive)(m, tag, name)]
                for name, kind in members
            ],
        )


@scenario(owner="T30")
def scn_line_of_a_raw_spPr(m, out):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shape = slide.shapes.add_shape(1, 0, 0, 10, 10)
    sp_pr = shape._element.spPr
    m.record("before", [sp_pr.ln, shape._element.ln])
    line = sp_pr.get_or_add_ln()
    m.record(
        "added",
        [
            line is sp_pr.ln,
            line is sp_pr.get_or_add_ln(),
            repr(line).split()[0],
            line.w,
        ],
    )
    line.w = m.imp("util").Pt(2)
    line.get_or_change_to_solidFill().get_or_change_to_srgbClr().val = "FF0000"
    line.prstDash_val = m.imp("enum.dml").MSO_LINE.DASH
    m.record("line", [line.w, type(line.w).__name__, line.prstDash_val, tree(line)])
    m.record("shape", [shape.line.width, shape.line.dash_style])
    prs.save(io.BytesIO())
    prs.save(f"{out}/line.pptx")


@scenario(owner="T30")
def scn_ordinary_element_navigation(m, out):
    data = m.imp("chart.data").CategoryChartData()
    data.categories = ["a"]
    data.add_series("s", (1,))
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    kind = m.imp("enum.chart").XL_CHART_TYPE.BAR_CLUSTERED
    frame = slide.shapes.add_chart(kind, 0, 0, 100, 100, data)
    chart_space = frame.chart._chartSpace
    plot_area = chart_space.chart.plotArea
    m.record("bar", [plot_area.xpath("c:barChart")[0].barDir.val])
    picture = slide.shapes.add_picture(io.BytesIO(images.png()), 0, 0)
    pic = picture._element
    m.record(
        "picture",
        [
            pic.blipFill.blip.rEmbed,
            pic.nvPicPr.cNvPr.id,
            pic.nvPicPr.cNvPr.name,
            pic.spPr.prstGeom.prst,
            pic.spPr.xfrm.off.x,
            pic.spPr.xfrm.ext.cx,
        ],
    )
    table = slide.shapes.add_table(1, 2, 0, 0, 100, 100)
    tbl = table.table._tbl
    m.record(
        "table",
        [
            table._element.graphic.graphicData.uri,
            len(tbl.tr_lst),
            [c.w for c in tbl.tblGrid.gridCol_lst],
            tbl.tr_lst[0].tc_lst[0].txBody.p_lst[0].r_lst,
            tbl.tr_lst[0].h,
        ],
    )
    m.record(
        "presentation",
        [s.rId for s in prs.part._element.sldIdLst.sldId_lst]
        + [s.id for s in prs.part._element.sldIdLst.sldId_lst],
    )
    m.generated_workbook("ppt/embeddings/Microsoft_Excel_Sheet1.xlsx")
    prs.save(f"{out}/navigated.pptx")
