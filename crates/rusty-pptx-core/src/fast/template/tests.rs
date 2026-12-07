//! `fill_template` over decks built from literal XML.

use super::*;
use crate::fast::edit::write_plan;
use crate::fast::tests::{builder, slide};
use crate::opc::constants::ct;

const A: &str = "a:";

fn run_xml(text: &str, props: &str) -> String {
    format!("<{A}r><{A}rPr {props}/><{A}t>{text}</{A}t></{A}r>")
}

fn para(inner: &str) -> String {
    format!("<a:p>{inner}</a:p>")
}

fn plain(text: &str) -> String {
    para(&run_xml(text, ""))
}

fn sp(id: u32, paragraphs: &str) -> String {
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"S{id}\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>"
    )
}

fn text(s: &str) -> Value {
    Value::Text(s.to_owned())
}

fn record(pairs: &[(&str, &str)]) -> Record {
    pairs
        .iter()
        .map(|(k, v)| ((*k).to_owned(), Field::Text((*v).to_owned())))
        .collect()
}

fn data(pairs: Vec<(&str, Value)>) -> Data {
    pairs.into_iter().map(|(k, v)| (k.to_owned(), v)).collect()
}

struct Filled {
    plan: Plan,
    report: FillReport,
    out: Vec<u8>,
}

fn try_fill(bytes: &[u8], data: &Data, missing: Missing) -> Result<Filled, TemplateError> {
    let archive = ZipArchive::new(bytes).unwrap();
    let (plan, report) = plan_fill(&archive, data, missing)?;
    let out = write_plan(&archive, &plan, Vec::new()).unwrap();
    Ok(Filled { plan, report, out })
}

fn fill(bytes: &[u8], data: &Data) -> Filled {
    try_fill(bytes, data, Missing::Error).unwrap()
}

fn member(bytes: &[u8], name: &str) -> String {
    let archive = ZipArchive::new(bytes).unwrap();
    let index = archive.index_of(name).unwrap();
    String::from_utf8(archive.read(index).unwrap()).unwrap()
}

fn texts(xml: &str) -> Vec<String> {
    xml.split("<a:t>")
        .skip(1)
        .map(|s| s.split("</a:t>").next().unwrap().to_owned())
        .collect()
}

fn one_slide(shapes: &str) -> Vec<u8> {
    builder().slide(slide(shapes)).bytes()
}

const SLIDE1: &str = "ppt/slides/slide1.xml";

#[test]
fn a_scalar_in_one_run_is_replaced_and_counted() {
    let bytes = one_slide(&sp(2, &plain("Hello {{name}}!")));
    let done = fill(&bytes, &data(vec![("name", text("Ada"))]));
    assert_eq!(texts(&member(&done.out, SLIDE1)), ["Hello Ada!"]);
    assert_eq!(done.report.replacements, 1);
    assert_eq!(done.report.changed_parts, ["/ppt/slides/slide1.xml"]);
    assert_eq!(done.plan.replaced.len(), 1);
}

#[test]
fn a_token_across_runs_takes_the_first_runs_formatting_and_keeps_the_rest() {
    let xml = sp(
        2,
        &para(&(run_xml("a {{na", "b=\"1\"") + &run_xml("me}} z", "i=\"1\""))),
    );
    let done = fill(&one_slide(&xml), &data(vec![("name", text("Ada"))]));
    let out = member(&done.out, SLIDE1);
    assert_eq!(texts(&out), ["a Ada", " z"]);
    assert!(out.contains("b=\"1\""));
    assert!(out.contains("i=\"1\""));
}

#[test]
fn escapes_decode_once_and_are_not_counted() {
    let xml = sp(2, &plain(r"\{{name}} and \\{{name}} and \q"));
    let done = fill(&one_slide(&xml), &data(vec![("name", text("{{name}}"))]));
    assert_eq!(
        texts(&member(&done.out, SLIDE1)),
        [r"{{name}} and \{{name}} and \q"]
    );
    assert_eq!(done.report.replacements, 0);
    assert_eq!(done.report.changed_parts.len(), 1);
}

#[test]
fn an_inserted_value_is_not_scanned_again() {
    let xml = sp(2, &plain("{{a}}{{b}}"));
    let done = fill(
        &one_slide(&xml),
        &data(vec![("a", text("{{b}}")), ("b", text("B"))]),
    );
    assert_eq!(texts(&member(&done.out, SLIDE1)), ["{{b}}B"]);
    assert_eq!(done.report.replacements, 2);
}

#[test]
fn control_characters_in_a_value_are_escaped() {
    let xml = sp(2, &plain("{{a}}"));
    let done = fill(&one_slide(&xml), &data(vec![("a", text("x\u{1}<&"))]));
    assert_eq!(texts(&member(&done.out, SLIDE1)), ["x_x0001_&lt;&amp;"]);
}

#[test]
fn a_deck_without_a_token_writes_no_part() {
    let xml = sp(2, &plain("nothing here"));
    let done = fill(&one_slide(&xml), &data(vec![("name", text("Ada"))]));
    assert!(done.plan.replaced.is_empty());
    assert_eq!(done.report, FillReport::default());
}

#[test]
fn the_missing_modes() {
    let bytes = one_slide(&sp(2, &plain("{{a}} {{b}} {{a}}")));
    let none = data(vec![]);
    let err = try_fill(&bytes, &none, Missing::Error).err().unwrap();
    let TemplateError::Missing { key, location } = err else {
        panic!("{err:?}");
    };
    assert_eq!(key, "a");
    assert!(location.contains("slide1.xml"), "{location}");
    let keep = try_fill(&bytes, &none, Missing::Keep).unwrap();
    assert!(keep.plan.replaced.is_empty());
    assert_eq!(keep.report.missing_keys, ["a", "b"]);
    let empty = try_fill(&bytes, &none, Missing::Empty).unwrap();
    assert_eq!(texts(&member(&empty.out, SLIDE1)), ["  "]);
    assert_eq!(empty.report.replacements, 3);
    assert_eq!(empty.report.missing_keys, ["a", "b"]);
}

#[test]
fn a_value_of_the_wrong_kind_fails_where_it_is_used() {
    let bytes = one_slide(&sp(2, &plain("{{a}}")));
    let wrong = data(vec![("a", Value::Other("int".into()))]);
    for mode in [Missing::Error, Missing::Keep, Missing::Empty] {
        assert!(matches!(
            try_fill(&bytes, &wrong, mode).err().unwrap(),
            TemplateError::Type(_)
        ));
    }
    let unused = data(vec![("a", text("x")), ("z", Value::Other("int".into()))]);
    assert!(try_fill(&bytes, &unused, Missing::Error).is_ok());
}

#[test]
fn a_marker_outside_its_place_is_literal() {
    let xml = sp(2, &plain("{{#rows}} {{@sales}}"));
    let done = fill(&one_slide(&xml), &data(vec![]));
    assert!(done.plan.replaced.is_empty());
}

fn cell(inner: &str) -> String {
    format!("<a:tc><a:txBody><a:bodyPr/>{inner}</a:txBody><a:tcPr/></a:tc>")
}

fn row(h: u32, cells: &[String]) -> String {
    format!("<a:tr h=\"{h}\">{}</a:tr>", cells.concat())
}

fn table_frame(rows: &[String]) -> String {
    format!(
        "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"4\" name=\"T\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"100\" cy=\"{}\"/></p:xfrm><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/table\"><a:tbl><a:tblPr/><a:tblGrid><a:gridCol w=\"50\"/><a:gridCol w=\"50\"/></a:tblGrid>{}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>",
        100 * rows.len(),
        rows.concat()
    )
}

fn items_deck() -> Vec<u8> {
    let rows = [
        row(100, &[cell(&plain("Name")), cell(&plain("Qty"))]),
        row(
            120,
            &[
                cell(&(plain("{{#items}}") + &plain("{{name}}"))),
                cell(&plain("{{qty}} of {{unit}}")),
            ],
        ),
        row(100, &[cell(&plain("Total {{total}}")), cell(&plain(""))]),
    ];
    builder().slide(slide(&table_frame(&rows))).bytes()
}

fn rows_of(out: &[u8]) -> Vec<String> {
    let xml = member(out, SLIDE1);
    xml.split("<a:tr ")
        .skip(1)
        .map(|r| texts(r).concat())
        .collect()
}

#[test]
fn a_prototype_row_expands_in_record_order_with_row_local_fallback() {
    let d = data(vec![
        (
            "items",
            Value::Rows(vec![
                record(&[("name", "A"), ("qty", "1")]),
                record(&[("name", "B"), ("qty", "2"), ("unit", "kg")]),
            ]),
        ),
        ("unit", text("pcs")),
        ("total", text("3")),
    ]);
    let done = fill(&items_deck(), &d);
    assert_eq!(
        rows_of(&done.out),
        ["NameQty", "A1 of pcs", "B2 of kg", "Total 3"]
    );
    assert_eq!(done.report.row_templates_expanded, 1);
    assert_eq!(done.report.rows_inserted, 2);
    assert_eq!(done.report.replacements, 7);
    let xml = member(&done.out, SLIDE1);
    assert!(xml.contains("cy=\"440\""), "{xml}");
    assert!(!xml.contains("{{#items}}"));
}

#[test]
fn zero_records_remove_the_prototype_and_resize_the_frame() {
    let d = data(vec![("items", Value::Rows(vec![])), ("total", text("0"))]);
    let done = fill(&items_deck(), &d);
    assert_eq!(rows_of(&done.out), ["NameQty", "Total 0"]);
    assert_eq!(done.report.row_templates_expanded, 1);
    assert_eq!(done.report.rows_inserted, 0);
    assert!(member(&done.out, SLIDE1).contains("cy=\"200\""));
}

#[test]
fn a_missing_repeat_follows_the_mode() {
    let d = data(vec![("total", text("0"))]);
    assert!(matches!(
        try_fill(&items_deck(), &d, Missing::Error).err().unwrap(),
        TemplateError::Missing { .. }
    ));
    let keep = try_fill(&items_deck(), &d, Missing::Keep).unwrap();
    assert_eq!(
        rows_of(&keep.out)[1],
        "{{#items}}{{name}}{{qty}} of {{unit}}"
    );
    assert_eq!(keep.report.row_templates_expanded, 0);
    assert_eq!(keep.report.missing_keys, ["items"]);
    let empty = try_fill(&items_deck(), &d, Missing::Empty).unwrap();
    assert_eq!(rows_of(&empty.out), ["NameQty", "Total 0"]);
    assert_eq!(empty.report.row_templates_expanded, 1);
}

#[test]
fn a_repeat_that_would_leave_no_row_is_refused() {
    let rows = [row(
        100,
        &[cell(&plain("{{#items}}")), cell(&plain("{{x}}"))],
    )];
    let bytes = builder().slide(slide(&table_frame(&rows))).bytes();
    let d = data(vec![("items", Value::Rows(vec![]))]);
    assert!(matches!(
        try_fill(&bytes, &d, Missing::Error).err().unwrap(),
        TemplateError::Fast(_)
    ));
}

#[test]
fn merged_and_identified_prototypes_are_refused() {
    let merged = "<a:tc gridSpan=\"2\"><a:txBody><a:bodyPr/><a:p><a:r><a:t>{{#items}}</a:t></a:r></a:p></a:txBody></a:tc>";
    let rows = [
        row(100, &[cell(&plain("h")), cell(&plain("h"))]),
        format!("<a:tr h=\"100\">{merged}</a:tr>"),
    ];
    let d = data(vec![("items", Value::Rows(vec![record(&[])]))]);
    let bytes = builder().slide(slide(&table_frame(&rows))).bytes();
    assert!(matches!(
        try_fill(&bytes, &d, Missing::Error).err().unwrap(),
        TemplateError::Fast(_)
    ));
    let identified = format!(
        "<a:tr h=\"100\">{}{}<a:extLst/></a:tr>",
        cell(&plain("{{#items}}")),
        cell(&plain("x"))
    );
    let rows = [
        row(100, &[cell(&plain("h")), cell(&plain("h"))]),
        identified,
    ];
    let bytes = builder().slide(slide(&table_frame(&rows))).bytes();
    let two = data(vec![("items", Value::Rows(vec![record(&[]), record(&[])]))]);
    assert!(try_fill(&bytes, &two, Missing::Error).is_err());
    let one = data(vec![("items", Value::Rows(vec![record(&[])]))]);
    assert!(try_fill(&bytes, &one, Missing::Error).is_ok());
}

#[test]
fn a_record_value_of_the_wrong_kind_is_a_type_error_at_its_use() {
    let mut bad = Record::new();
    bad.insert("name".to_owned(), Field::Other("int".into()));
    let d = data(vec![
        ("items", Value::Rows(vec![bad])),
        ("total", text("0")),
    ]);
    assert!(matches!(
        try_fill(&items_deck(), &d, Missing::Error).err().unwrap(),
        TemplateError::Type(_)
    ));
}

#[test]
fn cloning_is_bounded() {
    let many = (0..MAX_CLONED_ROWS + 1).map(|_| record(&[])).collect();
    let d = data(vec![("items", Value::Rows(many)), ("total", text("0"))]);
    assert!(matches!(
        try_fill(&items_deck(), &d, Missing::Error).err().unwrap(),
        TemplateError::Fast(FastError::Budget(_))
    ));
}

fn budget_message(cell_body: &str, records: usize) -> String {
    let rows = [row(
        120,
        &[cell(&(plain("{{#items}}") + &plain("x"))), cell(cell_body)],
    )];
    let deck = builder().slide(slide(&table_frame(&rows))).bytes();
    let many = (0..records).map(|_| record(&[])).collect();
    match try_fill(
        &deck,
        &data(vec![("items", Value::Rows(many))]),
        Missing::Error,
    )
    .err()
    .unwrap()
    {
        TemplateError::Fast(FastError::Budget(message)) => message,
        other => panic!("{other}"),
    }
}

#[test]
fn cloned_nodes_are_bounded_below_the_row_limit() {
    let message = budget_message(&plain("y").repeat(300), 5_000);
    assert!(message.contains("nodes"), "{message}");
}

#[test]
fn cloned_bytes_are_bounded_below_the_row_and_node_limits() {
    let message = budget_message(&plain(&"y".repeat(256 << 10)), 2_100);
    assert!(message.contains("byte limit"), "{message}");
}

#[test]
fn notes_are_filled_from_the_first_body_placeholder() {
    let notes = format!(
        "<p:notes {}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/><p:sp><p:nvSpPr><p:cNvPr id=\"3\" name=\"n\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"body\" idx=\"1\"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{}</p:txBody></p:sp></p:spTree></p:cSld></p:notes>",
        crate::fast::tests::NS,
        plain("Note {{name}}")
    );
    let bytes = builder()
        .slide(slide(&sp(2, &plain("x"))).rel(
            "rIdN",
            "notesSlide",
            "../notesSlides/notesSlide1.xml",
        ))
        .part(
            "ppt/notesSlides/notesSlide1.xml",
            ct::PML_NOTES_SLIDE,
            &notes,
        )
        .bytes();
    let done = fill(&bytes, &data(vec![("name", text("Ada"))]));
    assert_eq!(
        texts(&member(&done.out, "ppt/notesSlides/notesSlide1.xml")),
        ["Note Ada"]
    );
    assert_eq!(
        done.report.changed_parts,
        ["/ppt/notesSlides/notesSlide1.xml"]
    );
}

const REL_CT: &str = "application/vnd.openxmlformats-package.relationships+xml";
const R: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";

fn chart_xml(plot: &str) -> String {
    let ser = |i: usize| {
        format!(
            "<c:ser><c:idx val=\"{i}\"/><c:order val=\"{i}\"/><c:tx><c:strRef><c:f>Sheet1!$B$1</c:f><c:strCache><c:ptCount val=\"1\"/><c:pt idx=\"0\"><c:v>old</c:v></c:pt></c:strCache></c:strRef></c:tx><c:cat><c:strRef><c:f>Sheet1!$A$2:$A$2</c:f><c:strCache><c:ptCount val=\"1\"/><c:pt idx=\"0\"><c:v>c</c:v></c:pt></c:strCache></c:strRef></c:cat><c:val><c:numRef><c:f>Sheet1!$B$2:$B$2</c:f><c:numCache><c:formatCode>General</c:formatCode><c:ptCount val=\"1\"/><c:pt idx=\"0\"><c:v>1</c:v></c:pt></c:numCache></c:numRef></c:val></c:ser>"
        )
    };
    format!(
        "<c:chartSpace {}><c:chart><c:plotArea><c:{plot}><c:barDir val=\"col\"/><c:grouping val=\"clustered\"/>{}</c:{plot}></c:plotArea></c:chart><c:externalData r:id=\"rId1\"><c:autoUpdate val=\"0\"/></c:externalData></c:chartSpace>",
        crate::fast::tests::NS,
        ser(0)
    )
}

fn chart_frame(name: &str, rid: &str) -> String {
    format!(
        "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"5\" name=\"{name}\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"><c:chart r:id=\"{rid}\"/></a:graphicData></a:graphic></p:graphicFrame>"
    )
}

fn chart_rels(target: &str) -> String {
    format!(
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Type=\"{R}/package\" Target=\"{target}\"/></Relationships>"
    )
}

fn chart_deck(frame: &str, plot: &str) -> crate::fast::tests::Builder {
    builder()
        .slide(slide(frame).rel("rIdC", "chart", "../charts/chart1.xml"))
        .part("ppt/charts/chart1.xml", ct::DML_CHART, &chart_xml(plot))
        .part(
            "ppt/charts/_rels/chart1.xml.rels",
            REL_CT,
            &chart_rels("../embeddings/book1.xlsx"),
        )
        .part("ppt/embeddings/book1.xlsx", ct::SML_SHEET, "old workbook")
}

fn sales() -> ChartData {
    ChartData::new(
        vec!["Q1".into(), "Q2".into(), "Q3".into()],
        vec![
            ChartSeries {
                name: "North".into(),
                values: vec![Some(Num::Float(1.5)), None, Some(Num::Int(3.0))],
            },
            ChartSeries {
                name: "South <&>".into(),
                values: vec![
                    Some(Num::Int(4.0)),
                    Some(Num::Float(5.0)),
                    Some(Num::Int(6.0)),
                ],
            },
        ],
    )
    .unwrap()
}

#[test]
fn a_chart_gets_new_caches_and_a_new_workbook() {
    let bytes = chart_deck(&chart_frame("{{@sales}}", "rIdC"), "barChart").bytes();
    let done = fill(&bytes, &data(vec![("sales", Value::Chart(sales()))]));
    let xml = member(&done.out, "ppt/charts/chart1.xml");
    assert_eq!(xml.matches("<c:ser>").count(), 2, "{xml}");
    assert!(xml.contains("<c:v>Q3</c:v>"));
    assert!(xml.contains("<c:v>South &lt;&amp;&gt;</c:v>"));
    assert!(xml.contains("<c:f>Sheet1!$C$2:$C$4</c:f>"));
    assert!(xml.contains("<c:v>5.0</c:v>"));
    assert!(xml.contains("<c:ptCount val=\"3\"/>"));
    assert!(!xml.contains("<c:pt idx=\"1\"><c:v>1.5"));
    let book = ZipArchive::new(&done.out)
        .map(|a| {
            a.read(a.index_of("ppt/embeddings/book1.xlsx").unwrap())
                .unwrap()
        })
        .unwrap();
    assert_eq!(&book[..2], b"PK");
    assert_eq!(done.report.charts_updated, 1);
    assert_eq!(
        done.report.changed_parts,
        ["/ppt/charts/chart1.xml", "/ppt/embeddings/book1.xlsx"]
    );
    assert!(member(&done.out, SLIDE1).contains("{{@sales}}"));
}

#[test]
fn an_absent_chart_stays_in_the_keep_and_empty_modes() {
    let bytes = chart_deck(&chart_frame("{{@sales}}", "rIdC"), "barChart").bytes();
    assert!(matches!(
        try_fill(&bytes, &data(vec![]), Missing::Error)
            .err()
            .unwrap(),
        TemplateError::Missing { .. }
    ));
    for mode in [Missing::Keep, Missing::Empty] {
        let done = try_fill(&bytes, &data(vec![]), mode).unwrap();
        assert!(done.plan.replaced.is_empty());
        assert_eq!(done.report.missing_keys, ["sales"]);
    }
}

#[test]
fn absent_keys_are_met_in_document_order_across_kinds() {
    let shapes = format!(
        "{}{}",
        sp(2, &plain("{{first}}")),
        chart_frame("{{@later}}", "rIdC")
    );
    let bytes = chart_deck(&shapes, "barChart").bytes();
    let err = try_fill(&bytes, &data(vec![]), Missing::Error)
        .err()
        .unwrap();
    assert!(
        matches!(&err, TemplateError::Missing { key, .. } if key == "first"),
        "{err:?}"
    );
    let kept = try_fill(&bytes, &data(vec![]), Missing::Keep).unwrap();
    assert_eq!(kept.report.missing_keys, ["first", "later"]);
}

#[test]
fn a_chart_binding_outside_the_frame_name_is_literal() {
    let bytes = chart_deck(&chart_frame("Chart 5", "rIdC"), "barChart").bytes();
    let done = fill(&bytes, &data(vec![("sales", Value::Chart(sales()))]));
    assert!(done.plan.replaced.is_empty());
}

#[test]
fn unsupported_and_shared_charts_are_refused() {
    let d = data(vec![("sales", Value::Chart(sales()))]);
    let scatter = chart_deck(&chart_frame("{{@sales}}", "rIdC"), "scatterChart").bytes();
    assert!(try_fill(&scatter, &d, Missing::Error).is_err());
    let twice = format!(
        "{}{}",
        chart_frame("{{@sales}}", "rIdC"),
        chart_frame("other", "rIdC")
    );
    let shared = chart_deck(&twice, "barChart").bytes();
    assert!(try_fill(&shared, &d, Missing::Error).is_err());
    let two_slides = chart_deck(&chart_frame("{{@sales}}", "rIdC"), "barChart")
        .slide(slide(&chart_frame("x", "rIdC")).rel("rIdC", "chart", "../charts/chart1.xml"))
        .bytes();
    assert!(try_fill(&two_slides, &d, Missing::Error).is_err());
    let escaped = chart_deck(&chart_frame("{{@sales}}", "rIdC"), "barChart")
        .slide(slide("").rel("rId7", "chart", "../charts/chart&#49;.xml"))
        .bytes();
    assert!(try_fill(&escaped, &d, Missing::Error).is_err());
}

#[test]
fn chart_data_must_fit_a_worksheet() {
    let series = |n| {
        vec![ChartSeries {
            name: "s".into(),
            values: vec![Some(Num::Int(1.0)); n],
        }]
    };
    assert!(ChartData::new(vec![], series(0)).is_err());
    assert!(ChartData::new(vec!["a".into()], vec![]).is_err());
    assert!(ChartData::new(vec!["a".into(), "b".into()], series(1)).is_err());
    assert!(ChartData::new(vec!["a\u{1}".into()], series(1)).is_err());
    let nan = vec![ChartSeries {
        name: "s".into(),
        values: vec![Some(Num::Float(f64::NAN))],
    }];
    assert!(ChartData::new(vec!["a".into()], nan).is_err());
    let half = vec![ChartSeries {
        name: "s".into(),
        values: vec![Some(Num::Int(1.5))],
    }];
    assert!(ChartData::new(vec!["a".into()], half).is_err());
}
