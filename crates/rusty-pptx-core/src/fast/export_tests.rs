//! The JSON writer and the text and Markdown renderers, on decks built from literal XML.

use serde_json::{Value, json};

use super::model::{
    DeckModel, ParagraphModel, PlotModel, SeriesModel, ShapeModel, SlideModel, TextFrameModel,
};
use super::tests::{Builder, NS, builder, slide};
use super::{FastError, extract, extract_text, to_markdown};

fn ct_notes() -> &'static str {
    crate::opc::constants::ct::PML_NOTES_SLIDE
}

fn compact(deck: &DeckModel) -> String {
    let mut out = Vec::new();
    deck.write_json(&mut out).unwrap();
    String::from_utf8(out).unwrap()
}

fn pretty(deck: &DeckModel, indent: usize) -> String {
    let mut out = Vec::new();
    deck.write_json_indented(&mut out, Some(indent)).unwrap();
    String::from_utf8(out).unwrap()
}

fn parsed(text: &str) -> Value {
    serde_json::from_str(text).unwrap()
}

fn frame(texts: &[&str]) -> TextFrameModel {
    TextFrameModel {
        paragraphs: texts
            .iter()
            .map(|t| ParagraphModel {
                text: (*t).to_owned(),
                ..ParagraphModel::default()
            })
            .collect(),
    }
}

fn shape_with(frame: Option<TextFrameModel>) -> ShapeModel {
    ShapeModel {
        shape_id: 1,
        name: String::new(),
        kind: "TEXT_BOX",
        left: None,
        top: None,
        width: None,
        height: None,
        rotation: 0.0,
        placeholder: None,
        text_frame: frame,
        table: None,
        chart: None,
        picture: None,
        shapes: Vec::new(),
        hidden: false,
        alt_text: None,
        alt_title: None,
    }
}

fn deck_with_shape(shape: ShapeModel) -> DeckModel {
    DeckModel {
        slides: vec![SlideModel {
            index: 0,
            slide_id: 256,
            partname: "/ppt/slides/slide1.xml".to_owned(),
            name: String::new(),
            layout_partname: None,
            layout_name: None,
            shapes: vec![shape],
            notes: None,
            part_index: None,
            hidden: false,
        }],
        ..DeckModel::default()
    }
}

fn text_box(id: u32, paragraphs: &str) -> String {
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"T{id}\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>"
    )
}

fn placeholder(id: u32, ph: &str, paragraphs: &str) -> String {
    format!(
        "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"P{id}\"/><p:cNvSpPr/><p:nvPr><p:ph {ph}/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>"
    )
}

fn para(text: &str) -> String {
    format!("<a:p><a:r><a:t>{text}</a:t></a:r></a:p>")
}

fn group(id: u32, children: &str) -> String {
    format!(
        "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"{id}\" name=\"G{id}\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{children}</p:grpSp>"
    )
}

fn table_frame(id: u32, rows: &[Vec<&str>]) -> String {
    let rows: String = rows
        .iter()
        .map(|row| {
            let cells: String = row
                .iter()
                .map(|c| match *c {
                    "<spanned>" => "<a:tc hMerge=\"1\"/>".to_owned(),
                    "<none>" => "<a:tc/>".to_owned(),
                    raw if raw.starts_with("<a:") => {
                        format!("<a:tc><a:txBody><a:bodyPr/>{raw}</a:txBody></a:tc>")
                    }
                    text => format!(
                        "<a:tc><a:txBody><a:bodyPr/>{}</a:txBody></a:tc>",
                        text.split('\n').map(para).collect::<String>()
                    ),
                })
                .collect();
            format!("<a:tr h=\"100\">{cells}</a:tr>")
        })
        .collect();
    format!(
        "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"{id}\" name=\"Tbl\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/table\"><a:tbl><a:tblGrid><a:gridCol w=\"10\"/></a:tblGrid>{rows}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>"
    )
}

fn notes_xml(body: &str) -> String {
    format!(
        "<p:notes {NS}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{body}</p:spTree></p:cSld></p:notes>"
    )
}

fn with_notes(b: Builder, n: usize, body: &str) -> Builder {
    b.part(
        &format!("ppt/notesSlides/notesSlide{n}.xml"),
        ct_notes(),
        &notes_xml(body),
    )
}

fn notes_rel(n: usize) -> String {
    format!("../notesSlides/notesSlide{n}.xml")
}

#[test]
fn an_empty_deck_is_an_object_with_empty_lists_in_the_field_order() {
    let deck = DeckModel::default();
    assert_eq!(
        compact(&deck),
        r#"{"_":"Deck","schema_version":1,"slide_width":null,"slide_height":null,"core_properties":null,"slides":[],"parts":[],"relationships":[],"diagnostics":[],"sections":[]}"#
    );
    assert_eq!(
        pretty(&deck, 2),
        "{\n  \"_\": \"Deck\",\n  \"schema_version\": 1,\n  \"slide_width\": null,\n  \"slide_height\": null,\n  \"core_properties\": null,\n  \"slides\": [],\n  \"parts\": [],\n  \"relationships\": [],\n  \"diagnostics\": [],\n  \"sections\": []\n}"
    );
    assert_eq!(pretty(&deck, 0).lines().nth(1), Some("\"_\": \"Deck\","));
}

#[test]
fn both_writer_modes_decode_to_the_same_value_with_nested_indentation() {
    let b = builder().slide(slide(&text_box(2, &para("hi"))));
    let deck = b.parse();
    let flat = compact(&deck);
    for indent in [0, 1, 2, 4, 32] {
        let text = pretty(&deck, indent);
        assert_eq!(parsed(&text), parsed(&flat), "indent {indent}");
        assert!(text.ends_with('}') && !text.ends_with('\n'));
    }
    let two = pretty(&deck, 2);
    assert!(
        two.contains("\n          \"_\": \"Shape\","),
        "slides > item > shapes > item is three levels deep:\n{two}"
    );
    assert!(two.contains("\"runs\": ["));
    assert!(!flat.contains(": ") && !flat.contains(", ") && !flat.contains('\n'));
}

#[test]
fn strings_escape_quotes_backslashes_and_every_control_character() {
    let mut text = String::from("q\"b\\s/é€😀\u{7f}\u{2028}");
    for c in 0u8..0x20 {
        text.push(char::from(c));
    }
    let deck = deck_with_shape(shape_with(Some(frame(&[&text]))));
    let out = compact(&deck);
    assert!(out.contains(r"\u000b") && out.contains(r"\u0000") && out.contains(r"\u001f"));
    assert!(out.contains(r"\n") && out.contains(r"\r") && out.contains(r"\t"));
    assert!(out.contains("é€😀"), "non-ASCII stays UTF-8");
    assert!(out.bytes().all(|b| b >= 0x20), "no raw control byte");
    let value = parsed(&out);
    assert_eq!(
        value["slides"][0]["shapes"][0]["text_frame"]["paragraphs"][0]["text"],
        Value::String(text)
    );
}

fn series(values: Vec<Option<f64>>) -> SeriesModel {
    SeriesModel {
        name: String::new(),
        index: 0,
        values,
        x_values: None,
        bubble_sizes: None,
    }
}

#[test]
fn floats_keep_full_precision_signed_zero_and_a_float_token() {
    let numbers = [
        0.1 + 0.2,
        f64::MIN_POSITIVE,
        5e-324,
        -0.0,
        0.0,
        1.0,
        1e16,
        1e21,
        -1.5e-9,
        f64::MAX,
        123_456_789.123_456_78,
    ];
    let mut shape = shape_with(None);
    shape.rotation = -0.0;
    shape.chart = Some(super::model::ChartModel {
        partname: "/c".to_owned(),
        chart_type: None,
        plots: vec![PlotModel {
            kind: "BarPlot",
            categories: super::model::CategoriesModel::default(),
            series: vec![series(numbers.iter().copied().map(Some).collect())],
        }],
        title: None,
    });
    let out = compact(&deck_with_shape(shape));
    let value = parsed(&out);
    let shape = &value["slides"][0]["shapes"][0];
    let back: Vec<f64> = shape["chart"]["plots"][0]["series"][0]["values"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_f64().unwrap())
        .collect();
    for (a, b) in numbers.iter().zip(&back) {
        assert_eq!(a.to_bits(), b.to_bits(), "{a:e} came back as {b:e}");
    }
    assert!(
        shape["chart"]["plots"][0]["series"][0]["values"]
            .as_array()
            .unwrap()
            .iter()
            .all(|v| v.is_f64()),
        "an integral float must not read back as an integer: {out}"
    );
    assert_eq!(
        shape["rotation"].as_f64().unwrap().to_bits(),
        (-0.0f64).to_bits()
    );
    assert!(out.contains(r#""rotation":-0.0"#));
}

#[test]
fn a_non_finite_scalar_in_a_model_is_null() {
    let mut shape = shape_with(None);
    shape.rotation = f64::NAN;
    shape.chart = Some(super::model::ChartModel {
        partname: "/c".to_owned(),
        chart_type: None,
        plots: vec![PlotModel {
            kind: "BarPlot",
            categories: super::model::CategoriesModel::default(),
            series: vec![series(vec![
                Some(f64::INFINITY),
                Some(f64::NEG_INFINITY),
                Some(f64::NAN),
                Some(1.5),
                None,
            ])],
        }],
        title: None,
    });
    let value = parsed(&compact(&deck_with_shape(shape)));
    let shape = &value["slides"][0]["shapes"][0];
    assert_eq!(shape["rotation"], Value::Null);
    assert_eq!(
        shape["chart"]["plots"][0]["series"][0]["values"],
        json!([null, null, null, 1.5, null])
    );
}

fn chart_deck(series_xml: &str, plot: &str) -> Builder {
    let space = format!(
        "<c:chartSpace {NS}><c:chart><c:plotArea><c:{plot}>{series_xml}</c:{plot}></c:plotArea></c:chart></c:chartSpace>"
    );
    let frame = "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"2\" name=\"Chart\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"><c:chart r:id=\"rIdC\"/></a:graphicData></a:graphic></p:graphicFrame>";
    builder()
        .slide(slide(frame).rel("rIdC", "chart", "../charts/chart1.xml"))
        .part(
            "ppt/charts/chart1.xml",
            crate::opc::constants::ct::DML_CHART,
            &space,
        )
}

fn cache(count: usize, pts: &[(usize, &str)]) -> String {
    let pts: String = pts
        .iter()
        .map(|(i, v)| format!("<c:pt idx=\"{i}\"><c:v>{v}</c:v></c:pt>"))
        .collect();
    format!(
        "<c:numRef><c:f>S!A1</c:f><c:numCache><c:formatCode>General</c:formatCode><c:ptCount val=\"{count}\"/>{pts}</c:numCache></c:numRef>"
    )
}

fn scatter(x: &str, y: &str) -> Builder {
    chart_deck(
        &format!(
            "<c:ser><c:idx val=\"0\"/><c:order val=\"0\"/><c:xVal>{x}</c:xVal><c:yVal>{y}</c:yVal></c:ser>"
        ),
        "scatterChart",
    )
}

#[test]
fn a_non_finite_cache_point_is_none_with_a_diagnostic_and_strict_stops() {
    let y = cache(
        6,
        &[
            (0, "NaN"),
            (1, "inf"),
            (2, "-Infinity"),
            (3, "1e999"),
            (4, "2.5"),
            (5, "-1e999"),
        ],
    );
    let b = scatter(&cache(1, &[(0, "1")]), &y);
    let deck = b.parse();
    let series = &deck.slides[0].shapes[0].chart.as_ref().unwrap().plots[0].series[0];
    assert_eq!(
        series.values,
        [None, None, None, None, Some(2.5), None],
        "every non-finite literal is a missing value"
    );
    assert_eq!(series.x_values, Some(vec![Some(1.0)]));
    assert_eq!(deck.diagnostics.len(), 1);
    assert_eq!(deck.diagnostics[0].code, "chart-bad-number");
    assert!(deck.diagnostics[0].message.starts_with("5 value(s)"));
    assert!(matches!(b.parse_err(true), FastError::Strict(d) if d.code == "chart-bad-number"));
    let value = parsed(&compact(&deck));
    assert_eq!(
        value["slides"][0]["shapes"][0]["chart"]["plots"][0]["series"][0]["values"],
        json!([null, null, null, null, 2.5, null])
    );
}

#[test]
fn non_finite_x_and_bubble_points_are_none_with_a_bad_number_diagnostic() {
    let x = cache(3, &[(0, "nan"), (1, "7"), (2, "1e400")]);
    let size = cache(2, &[(0, "inf"), (1, "3")]);
    let sers = format!(
        "<c:ser><c:idx val=\"0\"/><c:order val=\"0\"/><c:xVal>{x}</c:xVal><c:yVal>{}</c:yVal><c:bubbleSize>{size}</c:bubbleSize></c:ser>",
        cache(1, &[(0, "1")])
    );
    let deck = chart_deck(&sers, "bubbleChart").parse();
    let series = &deck.slides[0].shapes[0].chart.as_ref().unwrap().plots[0].series[0];
    assert_eq!(series.x_values, Some(vec![None, Some(7.0), None]));
    assert_eq!(series.bubble_sizes, Some(vec![None, Some(3.0)]));
    let codes: Vec<_> = deck.diagnostics.iter().map(|d| d.code).collect();
    assert_eq!(codes, ["chart-bad-number", "chart-bad-number"]);
}

#[test]
fn a_non_finite_point_in_a_numeric_x_cache_is_a_bad_number_and_a_string_cache_is_not() {
    let numeric = scatter(&cache(2, &[(0, "INF"), (1, "4")]), &cache(1, &[(0, "1")])).parse();
    let series = &numeric.slides[0].shapes[0].chart.as_ref().unwrap().plots[0].series[0];
    assert_eq!(series.x_values, Some(vec![None, Some(4.0)]));
    let codes: Vec<_> = numeric.diagnostics.iter().map(|d| d.code).collect();
    assert_eq!(codes, ["chart-bad-number"]);

    let strings = "<c:strRef><c:f>S!A1</c:f><c:strCache><c:ptCount val=\"1\"/><c:pt idx=\"0\"><c:v>a</c:v></c:pt></c:strCache></c:strRef>";
    let text = scatter(strings, &cache(1, &[(0, "1")])).parse();
    let series = &text.slides[0].shapes[0].chart.as_ref().unwrap().plots[0].series[0];
    assert_eq!(series.x_values, None);
    let codes: Vec<_> = text.diagnostics.iter().map(|d| d.code).collect();
    assert_eq!(codes, ["chart-x-not-numeric"]);
}

#[test]
fn addresses_follow_the_collections_and_the_notes_carry_the_slide_identity() {
    let nested = group(
        20,
        &format!("{}{}", text_box(21, &para("inner")), text_box(21, "")),
    );
    let b = with_notes(
        builder()
            .slide(slide(&format!(
                "{}{nested}{}",
                text_box(5, &para("a")),
                table_frame(7, &[vec!["x", "y"], vec!["z", "<none>"]])
            )))
            .slide(slide("").rel("rIdN", "notesSlide", &notes_rel(1))),
        1,
        &format!(
            "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"img\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"sldImg\"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp><p:sp><p:nvSpPr><p:cNvPr id=\"3\" name=\"n\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"body\" idx=\"1\"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{}</p:txBody></p:sp>",
            para("spoken")
        ),
    );
    let value = parsed(&compact(&b.parse()));
    let shapes = &value["slides"][0]["shapes"];
    assert_eq!(shapes[0]["path"], json!([0]));
    assert_eq!(shapes[1]["shapes"][0]["path"], json!([1, 0]));
    assert_eq!(shapes[1]["shapes"][1]["path"], json!([1, 1]));
    assert_eq!(
        shapes[1]["shapes"][0]["shape_id"], shapes[1]["shapes"][1]["shape_id"],
        "duplicate ids keep distinct addresses"
    );
    let run = &shapes[1]["shapes"][0]["text_frame"]["paragraphs"][0]["runs"][0];
    assert_eq!(run["path"], json!([1, 0, 0, 0]));
    assert_eq!(
        (&run["slide_index"], &run["slide_id"]),
        (&json!(0), &json!(256))
    );
    let cell = &shapes[2]["table"]["rows"][1]["cells"][0];
    assert_eq!(cell["path"], json!([2, 1, 0]));
    assert_eq!(
        cell["text_frame"]["paragraphs"][0]["path"],
        json!([2, 1, 0, 0])
    );
    let notes = &value["slides"][1]["notes"]["text_frame"]["paragraphs"][0];
    assert_eq!(notes["path"], json!([1, 0]));
    assert_eq!(
        (&notes["slide_index"], &notes["slide_id"]),
        (&json!(1), &json!(257))
    );
}

#[test]
fn chart_paths_use_the_collection_position_and_diagnostics_keep_theirs() {
    let s = |idx: u32, order: u32| {
        format!(
            "<c:ser><c:idx val=\"{idx}\"/><c:order val=\"{order}\"/><c:val>{}</c:val></c:ser>",
            cache(1, &[(0, "x")])
        )
    };
    let deck = chart_deck(&format!("{}{}", s(7, 1), s(3, 0)), "barChart").parse();
    let value = parsed(&compact(&deck));
    let plot = &value["slides"][0]["shapes"][0]["chart"]["plots"][0];
    assert_eq!(plot["path"], json!([0, 0]));
    assert_eq!(plot["series"][0]["path"], json!([0, 0, 0]));
    assert_eq!(plot["series"][1]["path"], json!([0, 0, 1]));
    assert_eq!(plot["series"][0]["index"], json!(3));
    assert_eq!(value["diagnostics"][0]["path"], json!([0, 0, 0]));
    assert_eq!(value["diagnostics"][0]["code"], json!("chart-bad-number"));
}

#[test]
fn a_slide_shares_the_relationships_of_its_part_and_an_unknown_part_has_none() {
    let b = builder().slide(slide("").external("rIdX", "hyperlink", "https://example.test/"));
    let mut deck = b.parse();
    let value = parsed(&compact(&deck));
    let rels = value["slides"][0]["relationships"].as_array().unwrap();
    assert!(
        rels.iter()
            .any(|r| r["r_id"] == "rIdX" && r["is_external"] == true)
    );
    let part = value["parts"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["partname"] == "/ppt/slides/slide1.xml")
        .unwrap();
    assert_eq!(part["relationships"], value["slides"][0]["relationships"]);
    deck.slides[0].part_index = None;
    assert_eq!(
        parsed(&compact(&deck))["slides"][0]["relationships"],
        json!([])
    );
}

#[test]
fn core_properties_write_moments_without_a_zone_and_zero_padded() {
    use super::model::{CorePropsModel, Moment, PyInt};
    let mut deck = DeckModel::default();
    let blank = String::new;
    deck.core_properties = Some(CorePropsModel {
        title: "T".to_owned(),
        subject: blank(),
        author: blank(),
        keywords: blank(),
        comments: blank(),
        category: blank(),
        last_modified_by: blank(),
        content_status: blank(),
        identifier: blank(),
        language: blank(),
        version: blank(),
        revision: PyInt::Big("100000000000000000000000000000000000000000".to_owned()),
        created: Some(Moment {
            year: 7,
            month: 1,
            day: 2,
            hour: 3,
            minute: 4,
            second: 5,
        }),
        modified: None,
        last_printed: None,
    });
    let out = compact(&deck);
    assert!(out.contains(r#""created":"0007-01-02T03:04:05","modified":null"#));
    assert!(out.contains(r#""revision":100000000000000000000000000000000000000000,"#));
}

fn texts(b: &Builder, notes: bool, tables: bool) -> Vec<super::SlideTextModel> {
    extract_text(&b.parse(), notes, tables, true)
}

#[test]
fn text_takes_the_first_top_level_idx_zero_placeholder_as_title_and_keeps_shape_order() {
    let nested_title = group(30, &placeholder(31, "type=\"title\"", &para("nested")));
    let b = builder().slide(slide(&format!(
        "{}{}{}{}{}",
        text_box(2, &para("first")),
        nested_title,
        placeholder(3, "type=\"ctrTitle\"", &para("Big")),
        placeholder(4, "type=\"title\"", &para("Second title")),
        text_box(5, &format!("{}{}", para("a"), "<a:p/>")),
    )));
    let out = texts(&b, false, true);
    assert_eq!(out.len(), 1);
    assert_eq!((out[0].index, out[0].slide_id), (0, 256));
    assert_eq!(out[0].title.as_deref(), Some("Big"));
    assert_eq!(out[0].text, "first\nnested\nBig\nSecond title\na\n");
    assert_eq!(out[0].notes, None);
}

#[test]
fn text_with_no_title_or_a_title_without_a_frame_has_no_title() {
    let pic = "<p:pic><p:nvPicPr><p:cNvPr id=\"9\" name=\"p\"/><p:cNvPicPr/><p:nvPr><p:ph type=\"pic\"/></p:nvPr></p:nvPicPr><p:blipFill/><p:spPr/></p:pic>";
    let bare = "<p:sp><p:nvSpPr><p:cNvPr id=\"8\" name=\"t\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"title\"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>";
    let empty = placeholder(7, "type=\"title\"", "");
    let b = builder()
        .slide(slide(&text_box(2, &para("x"))))
        .slide(slide(&format!("{pic}{}", text_box(2, &para("x")))))
        .slide(slide(bare))
        .slide(slide(&empty));
    let out = texts(&b, false, true);
    let titles: Vec<_> = out.iter().map(|t| t.title.as_deref()).collect();
    assert_eq!(titles, [None, None, None, Some("")]);
    assert_eq!(out[3].text, "");
    assert_eq!(out.len(), 4, "empty slides still have a record");
}

#[test]
fn paragraphs_join_with_a_line_feed_and_keep_breaks_and_fields_in_place() {
    let p = "<a:p><a:r><a:t>one</a:t></a:r><a:br/><a:fld id=\"{1}\" type=\"slidenum\"><a:t>7</a:t></a:fld><a:r><a:t>!</a:t></a:r></a:p><a:p/><a:p><a:r><a:t>two</a:t></a:r></a:p>";
    let out = texts(&builder().slide(slide(&text_box(2, p))), false, true);
    assert_eq!(out[0].text, "one\u{b}7!\n\ntwo");
}

#[test]
fn tables_export_in_place_with_tabs_and_empty_slots_and_can_be_turned_off() {
    let table = table_frame(
        3,
        &[
            vec!["a", "<spanned>", "c\nd"],
            vec!["<none>", "e", ""],
            vec![],
        ],
    );
    let b = builder().slide(slide(&format!(
        "{}{table}{}",
        text_box(2, &para("before")),
        text_box(4, &para("after"))
    )));
    assert_eq!(
        texts(&b, false, true)[0].text,
        "before\na\t\tc\nd\n\te\t\n\nafter"
    );
    assert_eq!(texts(&b, false, false)[0].text, "before\nafter");
}

#[test]
fn notes_are_none_when_off_or_without_a_frame_and_empty_when_the_frame_is_empty() {
    let body = |inner: &str| {
        format!(
            "<p:sp><p:nvSpPr><p:cNvPr id=\"3\" name=\"n\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"body\" idx=\"1\"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{inner}</p:txBody></p:sp>"
        )
    };
    let image = "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"img\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"sldImg\"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>";
    let mut b = builder();
    for n in 1..=4 {
        b = b.slide(slide("").rel("rIdN", "notesSlide", &notes_rel(n)));
    }
    b = b.slide(slide(""));
    let b = with_notes(b, 1, &body(&format!("{}{}", para("a"), para("b"))));
    let b = with_notes(b, 2, &body(""));
    let b = with_notes(b, 3, image);
    let b = with_notes(b, 4, &body("<a:p/>"));
    let on: Vec<_> = texts(&b, true, true).into_iter().map(|t| t.notes).collect();
    assert_eq!(
        on,
        [
            Some("a\nb".to_owned()),
            Some(String::new()),
            None,
            Some(String::new()),
            None
        ]
    );
    assert!(texts(&b, false, true).iter().all(|t| t.notes.is_none()));
}

fn markdown(b: &Builder, notes: bool, tables: bool) -> String {
    to_markdown(&b.parse(), notes, tables, true)
}

#[test]
fn markdown_has_a_heading_per_slide_a_block_per_paragraph_and_one_final_line_feed() {
    assert_eq!(to_markdown(&DeckModel::default(), true, true, true), "");
    let b = builder()
        .slide(slide(&format!(
            "{}{}",
            placeholder(2, "type=\"title\"", &para("  Hello \t  world ")),
            text_box(3, &format!("{}<a:p/>{}", para("one"), para("two")))
        )))
        .slide(slide(&text_box(4, &para("only"))))
        .slide(slide(""));
    assert_eq!(
        markdown(&b, true, true),
        "## Slide 1 — Hello world\n\none\n\ntwo\n\n## Slide 2\n\nonly\n\n## Slide 3\n"
    );
}

#[test]
fn markdown_title_is_not_repeated_and_a_blank_title_has_no_suffix() {
    let b = builder()
        .slide(slide(&format!(
            "{}{}",
            placeholder(2, "type=\"title\"", &para("T")),
            placeholder(3, "type=\"subTitle\" idx=\"1\"", &para("T"))
        )))
        .slide(slide(&placeholder(2, "type=\"title\"", &para("  "))));
    assert_eq!(
        markdown(&b, true, true),
        "## Slide 1 — T\n\nT\n\n## Slide 2\n"
    );
}

#[test]
fn markdown_escapes_syntax_and_html_and_turns_breaks_into_br() {
    let p = "<a:p><a:r><a:t>a*b_c[d]e`f|g\\h ~ &amp;&lt;x&gt;</a:t></a:r><a:br/><a:r><a:t>two&#13;&#10;three&#13;four&#10;five</a:t></a:r></a:p>";
    let out = markdown(&builder().slide(slide(&text_box(2, p))), false, true);
    assert_eq!(
        out,
        "## Slide 1\n\na\\*b\\_c\\[d\\]e\\`f\\|g\\\\h \\~ &amp;&lt;x&gt;<br>two<br>three<br>four<br>five\n"
    );
}

#[test]
fn markdown_makes_block_markers_literal() {
    let lines = ["# h", "- x", "+ x", "12. x", "3) x", " indented", "\tTab"];
    let paras: String = lines.iter().map(|t| para(t)).collect();
    let out = markdown(&builder().slide(slide(&text_box(2, &paras))), false, true);
    assert_eq!(
        out,
        "## Slide 1\n\n\\# h\n\n\\- x\n\n\\+ x\n\n12\\. x\n\n3\\) x\n\n&#32;indented\n\n&#9;Tab\n"
    );
}

#[test]
fn markdown_tables_are_pipe_tables_ragged_ones_are_text_rows_and_empty_ones_are_skipped() {
    let grid = table_frame(
        3,
        &[
            vec!["h1", "h2"],
            vec!["a|b", "<spanned>"],
            vec!["c", "d\ne"],
        ],
    );
    let ragged = table_frame(4, &[vec!["x", "y"], vec!["z"]]);
    let none = table_frame(5, &[vec![], vec![]]);
    let b = builder().slide(slide(&format!("{grid}{ragged}{none}")));
    assert_eq!(
        markdown(&b, true, true),
        "## Slide 1\n\n| h1 | h2 |\n| --- | --- |\n| a\\|b |  |\n| c | d<br>e |\n\nx \\| y<br>\nz\n"
    );
    assert_eq!(markdown(&b, true, false), "## Slide 1\n");
}

#[test]
fn markdown_notes_follow_the_body_and_an_empty_frame_still_has_its_heading() {
    let body = |inner: &str| {
        format!(
            "<p:sp><p:nvSpPr><p:cNvPr id=\"3\" name=\"n\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"body\" idx=\"1\"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{inner}</p:txBody></p:sp>"
        )
    };
    let b = builder()
        .slide(slide(&text_box(2, &para("s"))).rel("rIdN", "notesSlide", &notes_rel(1)))
        .slide(slide("").rel("rIdN", "notesSlide", &notes_rel(2)));
    let b = with_notes(b, 1, &body(&format!("{}{}", para("n1"), para("n2"))));
    let b = with_notes(b, 2, &body(""));
    assert_eq!(
        markdown(&b, true, true),
        "## Slide 1\n\ns\n\n### Notes\n\nn1\n\nn2\n\n## Slide 2\n\n### Notes\n"
    );
    assert_eq!(markdown(&b, false, true), "## Slide 1\n\ns\n\n## Slide 2\n");
}

#[test]
fn the_exports_work_from_one_extracted_model_and_do_not_need_a_package() {
    let b = builder().slide(slide(&text_box(2, &para("x"))));
    let deck = extract(&b.package(), false).unwrap();
    drop(b);
    assert_eq!(extract_text(&deck, true, true, true)[0].text, "x");
}

#[test]
fn a_paragraph_with_a_bullet_is_a_list_item_nested_under_the_items_above_it() {
    let marked = |level: i64, bullet: &str, text: &str| {
        format!("<a:p><a:pPr lvl=\"{level}\">{bullet}</a:pPr><a:r><a:t>{text}</a:t></a:r></a:p>")
    };
    let dot = "<a:buChar char=\"o\"/>";
    let number = "<a:buAutoNum type=\"alphaLcPeriod\" startAt=\"3\"/>";
    let first = [
        marked(0, dot, "dot"),
        marked(1, number, "number"),
        marked(2, "<a:buBlip/>", "- picture"),
        marked(12, dot, "deep"),
        marked(1, dot, "back"),
        marked(0, dot, " "),
        marked(2, dot, "under back"),
        marked(1, "<a:buNone/>", "plain"),
        marked(3, dot, "orphan"),
        marked(0, number, "one"),
        marked(4, dot, "under one"),
    ]
    .concat();
    let second = marked(2, dot, "next frame");
    let deck = extract(
        &builder()
            .slide(slide(&(text_box(2, &first) + &text_box(3, &second))))
            .package(),
        false,
    )
    .unwrap();
    let expected = [
        "## Slide 1",
        "- dot",
        "  1. number",
        "     - \\- picture",
        "       - deep",
        "  - back",
        "    - under back",
        "plain",
        "- orphan",
        "1. one",
        "   - under one",
        "<!-- -->",
        "- next frame",
    ];
    assert_eq!(
        to_markdown(&deck, true, true, true),
        expected.join("\n\n") + "\n"
    );
}

fn marked(level: i64, bullet: &str, text: &str) -> String {
    format!("<a:p><a:pPr lvl=\"{level}\">{bullet}</a:pPr><a:r><a:t>{text}</a:t></a:r></a:p>")
}

const DOT: &str = "<a:buChar char=\"o\"/>";
const NUMBER: &str = "<a:buAutoNum type=\"arabicPeriod\"/>";

#[test]
fn a_paragraph_without_a_bullet_ends_the_list_even_when_it_is_blank() {
    let paragraphs = [
        marked(0, NUMBER, "a"),
        "<a:p><a:pPr><a:buNone/></a:pPr></a:p>".to_owned(),
        marked(1, DOT, "b"),
        marked(1, DOT, " "),
        marked(1, DOT, "c"),
    ]
    .concat();
    let b = builder().slide(slide(&text_box(2, &paragraphs)));
    let deck = extract(&b.package(), false).unwrap();
    assert_eq!(
        to_markdown(&deck, true, true, true),
        "## Slide 1\n\n1. a\n\n<!-- -->\n\n- b\n\n- c\n"
    );
}

#[test]
fn a_table_cell_writes_its_own_markers_and_numbers_them_by_level() {
    let numbered = [
        marked(0, NUMBER, "First"),
        marked(1, NUMBER, "inner"),
        marked(1, NUMBER, " "),
        marked(1, NUMBER, "inner two"),
        marked(0, NUMBER, "Second"),
        marked(1, NUMBER, "inner again"),
        "<a:p><a:r><a:t>plain</a:t></a:r></a:p>".to_owned(),
        marked(0, NUMBER, "restart"),
    ]
    .concat();
    let dotted = marked(0, DOT, "a") + &marked(0, DOT, "b");
    let table = table_frame(2, &[vec![numbered.as_str(), dotted.as_str()]]);
    let deck = extract(&builder().slide(slide(&table)).package(), false).unwrap();
    assert_eq!(
        to_markdown(&deck, true, true, true),
        "## Slide 1\n\n| 1. First<br>1. inner<br> <br>2. inner two<br>2. Second<br>1. inner again<br>plain<br>1. restart | - a<br>- b |\n| --- | --- |\n"
    );
}
