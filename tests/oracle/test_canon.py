from __future__ import annotations

import ast
import dataclasses
import io
import pathlib
import sys
import warnings
import zipfile

import openpyxl
import pytest
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Font
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.table import Table

from oracle.canon import Diff, compare, diagnose
from oracle.canon.compare import PARSED_CONTENT_TYPES
from oracle.mutants import CORPUS, edit, read, replace

BASE = read("txt-text.pptx")
SLIDE = "ppt/slides/slide1.xml"
DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
NS = f'xmlns:a="{A}" xmlns:p="{P}"'
DECKS = sorted(p.name for p in CORPUS.iterdir() if p.suffix in {".pptx", ".pptm"})


def slide(body: str, decl: str = DECL) -> bytes:
    return edit(BASE, {SLIDE: (decl + body).encode()})


def categories(a: bytes, b: bytes, **kw) -> set[str]:
    return {d.category for d in compare(a, b, **kw)}


def rendered(a: bytes, b: bytes, **kw) -> list[str]:
    return [str(d) for d in compare(a, b, **kw)]


def test_diff_renders_member_path_what():
    d = Diff("ppt/slides/slide1.xml", "/p:sld/@x", "attribute differs: '1' != '2'")
    assert str(d) == "ppt/slides/slide1.xml:/p:sld/@x: attribute differs: '1' != '2'"
    assert d.category == "attribute differs"
    with pytest.raises(dataclasses.FrozenInstanceError):
        d.member = "x"  # type: ignore[misc]


@pytest.mark.parametrize("deck", DECKS)
def test_corpus_deck_equals_itself(deck):
    data = read(deck)
    assert compare(data, data) == []


@pytest.mark.parametrize("deck", DECKS)
def test_python_pptx_save_is_deterministic(deck):
    pptx = pytest.importorskip("pptx")

    def open_save() -> bytes:
        out = io.BytesIO()
        pptx.Presentation(io.BytesIO(read(deck))).save(out)
        return out.getvalue()

    first = open_save()
    assert rendered(first, open_save()) == []
    assert rendered(read(deck), first) == []


def test_canon_is_independent_of_both_libraries():
    roots = set()
    for path in pathlib.Path(__file__).parent.joinpath("canon").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                roots.add(node.module.split(".")[0])
    assert not roots & {"pptx", "rusty_pptx"}
    if sys.version_info >= (3, 10):
        assert roots - set(sys.stdlib_module_names) <= {"lxml", "openpyxl"}


def test_parsed_content_types_match_upstream_registry():
    pptx = pytest.importorskip("pptx")
    from pptx.opc.package import XmlPart

    upstream = {
        ct
        for ct, cls in pptx.content_type_to_part_class_map.items()
        if issubclass(cls, XmlPart)
    }
    assert PARSED_CONTENT_TYPES == upstream


def test_whitespace_only_text_is_significant():
    a = slide(f"<p:sld {NS}><a:t> </a:t></p:sld>")
    b = slide(f"<p:sld {NS}><a:t/></p:sld>")
    assert rendered(a, b) == [
        "ppt/slides/slide1.xml:/p:sld/a:t/text(): text differs: ' ' != None"
    ]


def test_blank_text_between_elements_is_insignificant():
    a = slide(f"<p:sld {NS}><p:cSld><a:t>x</a:t><a:t/></p:cSld></p:sld>")
    b = slide(
        f"<p:sld {NS}>\n  <p:cSld>\n    <a:t>x</a:t>\n  <a:t/></p:cSld>\n</p:sld>"
    )
    assert rendered(a, b) == []


def test_mixed_content_tail_is_significant():
    a = slide(f"<p:sld {NS}><a:p>x<a:br/> </a:p></p:sld>")
    b = slide(f"<p:sld {NS}><a:p>x<a:br/></a:p></p:sld>")
    assert rendered(a, b) == [
        "ppt/slides/slide1.xml:/p:sld/a:p/a:br/tail(): tail differs: ' ' != None"
    ]


def test_attribute_order_prefixes_and_declaration_placement_are_ignored():
    a = slide(f'<p:sld {NS}><p:cSld><a:off x="1" y="2"/></p:cSld></p:sld>')
    b = slide(
        f'<pml:sld xmlns:pml="{P}"><pml:cSld xmlns:dml="{A}">'
        f'<dml:off y="2" x="1"/></pml:cSld></pml:sld>'
    )
    assert rendered(a, b) == []


def test_namespace_uri_is_significant_under_same_prefix():
    a = slide(f"<p:sld {NS}><a:off/></p:sld>")
    b = slide(f'<p:sld xmlns:a="urn:other" xmlns:p="{P}"><a:off/></p:sld>')
    assert categories(a, b) == {"element name differs"}


def test_child_order_is_significant():
    a = slide(f"<p:sld {NS}><a:b/><a:c/></p:sld>")
    b = slide(f"<p:sld {NS}><a:c/><a:b/></p:sld>")
    assert compare(a, b)


def test_attribute_categories():
    a = slide(f'<p:sld {NS}><a:off x="1" y="2"/></p:sld>')
    assert categories(a, slide(f'<p:sld {NS}><a:off x="1"/></p:sld>')) == {
        "attribute missing"
    }
    assert categories(a, slide(f'<p:sld {NS}><a:off x="1" y="2" z="3"/></p:sld>')) == {
        "attribute extra"
    }
    assert rendered(a, slide(f'<p:sld {NS}><a:off x="1" y="3"/></p:sld>')) == [
        "ppt/slides/slide1.xml:/p:sld/a:off/@y: attribute differs: '2' != '3'"
    ]


def test_child_element_categories():
    a = slide(f"<p:sld {NS}><a:b/><a:c/></p:sld>")
    assert categories(a, slide(f"<p:sld {NS}><a:b/></p:sld>")) == {"element missing"}
    assert categories(a, slide(f"<p:sld {NS}><a:b/><a:c/><a:d/></p:sld>")) == {
        "element extra"
    }
    assert categories(a, slide(f"<p:sld {NS}><a:b/><a:d/></p:sld>")) == {
        "element name differs"
    }


def test_comments_and_processing_instructions_are_significant():
    a = slide(f"<p:sld {NS}><!--x--><?pi data?><a:b/></p:sld>")
    assert categories(a, slide(f"<p:sld {NS}><!--y--><?pi data?><a:b/></p:sld>")) == {
        "comment differs"
    }
    assert categories(a, slide(f"<p:sld {NS}><!--x--><?pi other?><a:b/></p:sld>")) == {
        "pi differs"
    }
    assert categories(a, slide(f"<p:sld {NS}><?pi data?><a:b/></p:sld>")) == {
        "comment missing"
    }
    assert categories(a, slide(f"<p:sld {NS}><!--x--><a:b/></p:sld>")) == {"pi missing"}


def test_prolog_nodes_are_significant():
    a = slide(f"<p:sld {NS}/>")
    b = slide(f"<!--prolog--><p:sld {NS}/>")
    assert categories(a, b) == {"prolog differs"}


def test_xml_declaration_is_significant():
    a = slide(f"<p:sld {NS}/>")
    b = slide(f"<p:sld {NS}/>", decl='<?xml version="1.0" encoding="UTF-8"?>\n')
    assert categories(a, b) == {"xml declaration differs"}


def test_internal_dtd_subset_forces_byte_comparison():
    a = slide(
        '<!DOCTYPE p:sld [<!ENTITY e "one">]><p:sld ' + NS + ">&e;</p:sld>", decl=""
    )
    b = slide(
        '<!DOCTYPE p:sld [<!ENTITY e "two">]><p:sld ' + NS + ">&e;</p:sld>", decl=""
    )
    assert categories(a, b) == {"doctype differs"}


def test_malformed_xml_is_reported():
    a = slide(f"<p:sld {NS}/>")
    b = slide(f"<p:sld {NS}>")
    assert categories(a, b) == {"xml malformed"}


PREFIXED = [
    ('xmlns:mc="{MC}" {decl} mc:Ignorable="{v}"', "p14"),
    ('xmlns:mc="{MC}" {decl} mc:MustUnderstand="{v}"', "p14"),
    ('xmlns:mc="{MC}" {decl} mc:PreserveAttributes="{v}:a {v}:b"', None),
    ('xmlns:mc="{MC}" {decl} mc:ProcessContent="{v}:*"', None),
    ('xmlns:xsi="{XSI}" {decl} xsi:type="{v}:T"', None),
]


def _prefixed_slide(template: str, prefix: str, uri: str | None) -> bytes:
    decl = f'xmlns:{prefix}="{uri}"' if uri else ""
    attrs = template.format(MC=MC, XSI=XSI, decl=decl, v=prefix)
    return slide(f"<p:sld {NS} {attrs}/>")


@pytest.mark.parametrize("template", [t for t, _ in PREFIXED])
def test_prefix_bearing_value_resolves_to_uri(template):
    a = _prefixed_slide(template, "p14", P14)
    assert rendered(a, _prefixed_slide(template, "x", P14)) == []
    assert categories(a, _prefixed_slide(template, "p14", "urn:other")) == {
        "attribute differs"
    }
    assert categories(a, _prefixed_slide(template, "p14", None)) == {
        "namespace binding lost"
    }


def test_identical_unbound_prefix_on_both_sides_is_equal():
    attrs = f'xmlns:mc="{MC}" mc:Ignorable="p14"'
    a = slide(f"<p:sld {NS} {attrs}><p:cSld/></p:sld>")
    b = slide(f"<p:sld {NS} {attrs}>\n  <p:cSld/>\n</p:sld>")
    assert rendered(a, b) == []


def test_mc_choice_requires_resolves_to_uri():
    def doc(prefix: str, uri: str | None, requires: str) -> bytes:
        decl = f' xmlns:{prefix}="{uri}"' if uri else ""
        return slide(
            f'<p:sld {NS} xmlns:mc="{MC}"><mc:AlternateContent>'
            f'<mc:Choice Requires="{requires}"{decl}/></mc:AlternateContent></p:sld>'
        )

    a = doc("p14", P14, "p14")
    assert rendered(a, doc("v", P14, "v")) == []
    assert categories(a, doc("p14", "urn:other", "p14")) == {"attribute differs"}
    assert categories(a, doc("p14", None, "p14")) == {"namespace binding lost"}


def test_requires_binding_lost_in_real_chart():
    base = read("cht-charts.pptx")
    chart = "ppt/charts/chart1.xml"
    mutated = replace(base, chart, b'xmlns:c14="', b'xmlns:c14x="')
    mutated = replace(mutated, chart, b"<c14:style", b"<c14x:style")
    assert rendered(base, mutated) == [
        (
            "ppt/charts/chart1.xml:/c:chartSpace/mc:AlternateContent/mc:Choice/@Requires: "
            "namespace binding lost: "
            "'c14' -> ('http://schemas.microsoft.com/office/drawing/2007/8/2/chart',) != "
            "'c14' -> (unbound 'c14',)"
        )
    ]


def test_parsed_part_whitespace_reformat_is_equal_but_opaque_part_is_not():
    a = read("cht-charts.pptx")
    reformatted = replace(a, "ppt/slides/slide1.xml", b"><p:cSld>", b">\n  <p:cSld>")
    assert rendered(a, reformatted) == []
    reformatted = replace(a, "ppt/presProps.xml", b"><p:", b">\n  <p:")
    assert categories(a, reformatted) == {"opaque bytes differ"}


def test_not_a_zip_is_a_diff():
    assert categories(b"junk", BASE) == {"package unreadable"}


def _add_duplicate(data: bytes, name: str, payload: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            dst.writestr(info, src.read(info))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            dst.writestr(name, payload)
    return out.getvalue()


def test_duplicate_member_is_detected():
    name = "ppt/presProps.xml"
    with zipfile.ZipFile(io.BytesIO(BASE)) as z:
        payload = z.read(name)
    assert rendered(BASE, _add_duplicate(BASE, name, payload)) == [
        "ppt/presProps.xml:/: duplicate member: 1 != 2 copies"
    ]


def test_earlier_content_types_copies_are_compared_as_bytes():
    ct = "[Content_Types].xml"
    with zipfile.ZipFile(io.BytesIO(BASE)) as z:
        payload = z.read(ct)
    a = _add_duplicate(BASE, ct, payload)
    first = payload.replace(b"</Types>", b"<!--x--></Types>")
    b = _add_duplicate(edit(BASE, {ct: first}), ct, payload)
    assert categories(a, b) == {"opaque bytes differ"}


def test_duplicate_member_copies_are_each_compared():
    name = "ppt/presProps.xml"
    a = _add_duplicate(BASE, name, b"<x/>")
    b = _add_duplicate(BASE, name, b"<y/>")
    assert categories(a, b) == {"opaque bytes differ"}


def test_unreadable_member_is_a_diff():
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(BASE)) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            dst.writestr(info.filename, src.read(info), zipfile.ZIP_STORED)
    raw = bytearray(out.getvalue())
    with zipfile.ZipFile(io.BytesIO(bytes(raw))) as z:
        info = z.getinfo("ppt/presProps.xml")
    start = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
    raw[start + 60] ^= 0x01
    assert "member unreadable" in categories(out.getvalue(), bytes(raw))


CT = "[Content_Types].xml"
SLIDE_CT = b"application/vnd.openxmlformats-officedocument.presentationml.slide+xml"


def test_content_type_differs():
    b = replace(
        BASE,
        CT,
        b'PartName="/ppt/slides/slide1.xml" ContentType="' + SLIDE_CT,
        (b'PartName="/ppt/slides/slide1.xml" ContentType="application/xml'),
    )
    assert rendered(BASE, b) == [
        (
            "ppt/slides/slide1.xml:[Content_Types].xml: content type differs: "
            f"'{SLIDE_CT.decode()}' != 'application/xml'"
        )
    ]


def test_dangling_override_is_a_diff():
    b = replace(
        BASE,
        CT,
        b"</Types>",
        (
            b'<Override PartName="/ppt/slides/slide99.xml" ContentType="'
            + SLIDE_CT
            + b'"/></Types>'
        ),
    )
    assert categories(BASE, b) == {"content type override dangling"}


def test_unused_default_is_a_diff():
    b = replace(
        BASE,
        CT,
        b"</Types>",
        b'<Default Extension="gif" ContentType="image/gif"/></Types>',
    )
    assert categories(BASE, b) == {"content type default unused"}


def test_content_types_structure_is_compared():
    b = replace(BASE, CT, b"</Types>", b"<Junk/></Types>")
    assert categories(BASE, b) == {"content types content differs"}
    b = replace(
        BASE, CT, b'<Default Extension="xml"', b'<Default Foo="1" Extension="xml"'
    )
    assert categories(BASE, b) == {"content types content differs"}


RELS = "ppt/slides/_rels/slide1.xml.rels"


def test_rel_categories():
    layout = b'Target="../slideLayouts/slideLayout1.xml"'
    absolute = replace(
        BASE, RELS, layout, b'Target="/ppt/slideLayouts/slideLayout1.xml"'
    )
    assert categories(BASE, absolute) == {"rel target text differs"}
    hyperlink_type = b"relationships/hyperlink"
    retyped = replace(BASE, RELS, hyperlink_type, b"relationships/hyperlinkX")
    assert categories(BASE, retyped) == {"rel type differs"}
    internal = replace(BASE, RELS, b' TargetMode="External"', b"")
    assert "rel mode differs" in categories(BASE, internal)
    bogus = replace(BASE, RELS, layout, layout + b' TargetMode="Bogus"')
    assert rendered(BASE, bogus) == [
        (
            "ppt/slides/_rels/slide1.xml.rels:/Relationships/Relationship[@Id='rId1']"
            "/@TargetMode: rel mode differs: 'Internal' != 'Bogus'"
        )
    ]
    explicit = replace(BASE, RELS, layout, layout + b' TargetMode="Internal"')
    assert rendered(BASE, explicit) == []
    extra_attr = replace(BASE, RELS, layout, layout + b' Foo="1"')
    assert categories(BASE, extra_attr) == {"rels content differs"}


def test_rel_missing_and_extra():
    with zipfile.ZipFile(io.BytesIO(BASE)) as z:
        rels = z.read(RELS)
    renumbered = rels.replace(b'Id="rId1"', b'Id="rId77"')
    assert renumbered != rels
    assert categories(BASE, edit(BASE, {RELS: renumbered})) == {
        "rel missing",
        "rel extra",
    }


EMBED = "ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"
CHARTS = read("cht-charts.pptx")
GENERATED = frozenset({EMBED})


def _workbook(mutate=None) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws["A1"] = "label"
    ws["B2"] = 4.5
    ws["B3"] = 2
    ws.column_dimensions["A"].width = 11
    wb.create_sheet("Sheet2")["A1"] = "other"
    if mutate:
        mutate(wb)
    out = io.BytesIO()
    wb.save(out)
    return edit(CHARTS, {EMBED: out.getvalue()})


def _set(coord: str, value):
    def mutate(wb):
        wb["Sheet1"][coord] = value

    return mutate


def _attr(target, name, value):
    def mutate(wb):
        setattr(target(wb), name, value)

    return mutate


WORKBOOK_CASES = {
    "value": (_set("B2", 4.25), "workbook value differs"),
    "type": (_set("B3", "2"), "workbook cell type differs"),
    "cell": (_set("C9", 1), "workbook cell extra"),
    "formula": (_set("B3", "=1+1"), "workbook formula differs"),
    "number_format": (
        _attr(lambda wb: wb["Sheet1"]["B2"], "number_format", "0.00"),
        "workbook number format differs",
    ),
    "visibility": (
        _attr(lambda wb: wb["Sheet2"], "sheet_state", "hidden"),
        ("workbook sheet visibility differs"),
    ),
    "column_width": (
        _attr(lambda wb: wb["Sheet1"].column_dimensions["A"], "width", 12),
        "workbook column width differs",
    ),
    "hyperlink": (
        _attr(lambda wb: wb["Sheet1"]["A1"], "hyperlink", "https://example.com"),
        "workbook hyperlink differs",
    ),
    "epoch": (
        _attr(lambda wb: wb, "epoch", openpyxl.utils.datetime.CALENDAR_MAC_1904),
        "workbook date epoch differs",
    ),
    "sheet_order": (
        lambda wb: wb.move_sheet("Sheet2", -1),
        "workbook sheet order differs",
    ),
    "merged_cells": (
        lambda wb: wb["Sheet1"].merge_cells("A5:B5"),
        "workbook merged cells differ",
    ),
    "tables": (
        lambda wb: wb["Sheet1"].add_table(Table(displayName="T1", ref="A1:A3")),
        "workbook tables differ",
    ),
    "defined_names": (
        lambda wb: wb.defined_names.add(DefinedName("X", attr_text="Sheet1!$A$1")),
        "workbook defined names differ",
    ),
    "row_height": (
        _attr(lambda wb: wb["Sheet1"].row_dimensions[2], "height", 30),
        "workbook row height differs",
    ),
}


def _styled(wb):
    ws = wb["Sheet1"]
    ws["B2"].font = Font(bold=True)
    ws.conditional_formatting.add(
        "B2:B3", CellIsRule(operator="greaterThan", formula=["3"], font=Font(bold=True))
    )


def test_workbook_rule_ignores_serialization():
    base = _workbook()
    other = _workbook()
    with zipfile.ZipFile(io.BytesIO(base)) as z:
        inner = z.read(EMBED)
    repacked = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(inner)) as src,
        zipfile.ZipFile(repacked, "w") as dst,
    ):
        for info in reversed(src.infolist()):
            dst.writestr(info.filename, src.read(info), zipfile.ZIP_STORED)
    assert repacked.getvalue() != inner
    repacked_deck = edit(base, {EMBED: repacked.getvalue()})
    assert rendered(base, repacked_deck, generated_workbooks=GENERATED) == []
    assert rendered(base, other, generated_workbooks=GENERATED) == []


def test_workbook_not_listed_as_generated_is_byte_exact():
    plain, styled = _workbook(), _workbook(_styled)
    assert categories(plain, styled) == {"opaque bytes differ"}
    assert rendered(plain, styled, generated_workbooks=GENERATED) == []


@pytest.mark.parametrize("case", sorted(WORKBOOK_CASES))
def test_workbook_rule_catches(case):
    mutate, expected = WORKBOOK_CASES[case]
    found = categories(_workbook(), _workbook(mutate), generated_workbooks=GENERATED)
    assert expected in found


def test_unreadable_workbook_is_a_diff():
    broken = edit(CHARTS, {EMBED: b"not a workbook"})
    assert categories(_workbook(), broken, generated_workbooks=GENERATED) == {
        "workbook unreadable"
    }


def test_diagnose_identical_decks():
    assert diagnose(BASE, BASE) == "same graph, different names: no renames"
