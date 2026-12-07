//! Chart export and effective values (FP7).

use super::{
    Builder, builder, chart_deck, chart_frame, nested_groups, num_cache, ser, slide, sp, str_cache,
};
use crate::fast::budget::{MAX_CHART_POINTS, MAX_GROUP_DEPTH};
use crate::fast::{ChartDataModel, FastError, extract, extract_charts};

fn export(b: &Builder) -> Vec<ChartDataModel> {
    extract_charts(&b.package()).unwrap()
}

fn export_err(b: &Builder) -> FastError {
    extract_charts(&b.package()).unwrap_err()
}

fn val(cache: &str) -> String {
    format!("<c:val>{cache}</c:val>")
}

fn coded(code: Option<&str>, pts: &[(u32, &str)]) -> String {
    let code = code.map_or(String::new(), |c| {
        format!("<c:formatCode>{c}</c:formatCode>")
    });
    let pts: String = pts
        .iter()
        .map(|(i, v)| format!("<c:pt idx=\"{i}\"><c:v>{v}</c:v></c:pt>"))
        .collect();
    format!(
        "<c:numRef><c:f>S!A1</c:f><c:numCache>{code}<c:ptCount val=\"{}\"/>{pts}</c:numCache></c:numRef>",
        pts.matches("<c:pt ").count()
    )
}

#[test]
fn a_deck_without_charts_exports_nothing() {
    assert!(export(&builder().slide(slide(&sp(2, "", "")))).is_empty());
    assert!(export(&builder()).is_empty());
}

#[test]
fn chart_frames_are_addressed_by_every_shape_sibling_and_by_group() {
    let group = format!(
        "<p:grpSp><p:nvGrpSpPr><p:cNvPr id=\"50\" name=\"g\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{}{}{}</p:grpSp>",
        sp(51, "", ""),
        chart_frame(52, "rIdC"),
        chart_frame(53, "rIdC"),
    );
    let shapes = format!("{}{}{group}", sp(2, "", ""), chart_frame(3, "rIdC"));
    let space = "<c:chartSpace xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"><c:chart><c:plotArea/></c:chart></c:chartSpace>";
    let b = builder()
        .slide(slide(&sp(1, "", "")))
        .slide(slide(&shapes).rel("rIdC", "chart", "../charts/chart1.xml"))
        .part(
            "ppt/charts/chart1.xml",
            crate::opc::constants::ct::DML_CHART,
            space,
        );
    let found = export(&b);
    let at: Vec<_> = found
        .iter()
        .map(|c| (c.slide_index, c.slide_id, c.path.clone()))
        .collect();
    assert_eq!(
        at,
        [
            (1, 257, vec![1]),
            (1, 257, vec![2, 1]),
            (1, 257, vec![2, 2])
        ]
    );
    assert!(
        found
            .iter()
            .all(|c| c.chart.partname == "/ppt/charts/chart1.xml")
    );
}

#[test]
fn a_chart_inside_the_group_limit_is_found_and_one_past_it_is_a_budget_error() {
    let inside = nested_groups(MAX_GROUP_DEPTH);
    assert!(export(&builder().slide(slide(&inside))).is_empty());
    match export_err(&builder().slide(slide(&nested_groups(MAX_GROUP_DEPTH + 1)))) {
        FastError::Budget(message) => assert!(message.contains("nested groups")),
        other => panic!("{other}"),
    }
}

#[test]
fn every_format_source_is_reported_in_plot_then_series_order_with_its_address() {
    let cat = format!("<c:cat>{}</c:cat>", coded(Some("yyyy"), &[(0, "1")]));
    let bar = ser(
        3,
        1,
        "B",
        &format!("{cat}{}", val(&coded(Some("0.00"), &[(0, "1")]))),
    );
    let bar2 = ser(
        4,
        0,
        "C",
        &val("<c:numLit><c:formatCode></c:formatCode><c:ptCount val=\"1\"/></c:numLit>"),
    );
    let bubble = ser(
        0,
        0,
        "Z",
        &format!(
            "<c:xVal>{}</c:xVal><c:yVal>{}</c:yVal><c:bubbleSize>{}</c:bubbleSize>",
            coded(Some("X"), &[(0, "1")]),
            coded(None, &[(0, "1")]),
            coded(Some("S"), &[(0, "1")]),
        ),
    );
    let b = chart_deck(&format!(
        "<c:barChart>{bar}{bar2}</c:barChart><c:bubbleChart>{bubble}</c:bubbleChart><c:lineChart>{}</c:lineChart>",
        ser(
            0,
            0,
            "Strings",
            &format!("<c:cat>{}</c:cat>", str_cache(&["a"]))
        )
    ));
    let found = export(&b);
    let formats: Vec<_> = found[0]
        .number_formats
        .iter()
        .map(|f| (f.path.clone(), f.source, f.code.as_str()))
        .collect();
    assert_eq!(
        formats,
        [
            (vec![0, 0], "cat", "yyyy"),
            (vec![0, 0, 0], "val", ""),
            (vec![0, 0, 1], "val", "0.00"),
            (vec![0, 1, 0], "xVal", "X"),
            (vec![0, 1, 0], "bubbleSize", "S"),
        ]
    );
}

fn scatter(x: &str, y: &str) -> Builder {
    let s = ser(
        0,
        0,
        "P",
        &format!("<c:xVal>{x}</c:xVal><c:yVal>{y}</c:yVal>"),
    );
    chart_deck(&format!("<c:scatterChart>{s}</c:scatterChart>"))
}

#[test]
fn numeric_string_x_points_are_exported_and_rejected_ones_are_none_with_the_series_address() {
    let cache = "<c:strRef><c:f>S!A1</c:f><c:strCache><c:ptCount val=\"6\"/><c:pt idx=\"0\"><c:v>1.25</c:v></c:pt><c:pt idx=\"1\"><c:v>-2.5e1</c:v></c:pt><c:pt idx=\"3\"><c:v>word</c:v></c:pt><c:pt idx=\"4\"><c:v>1,25</c:v></c:pt><c:pt idx=\"5\"><c:v> 7 </c:v></c:pt></c:strCache></c:strRef>";
    let b = scatter(cache, &num_cache("1", &[(0, "1")]));
    let found = export(&b);
    let series = &found[0].chart.plots[0].series[0];
    assert_eq!(
        series.x_values,
        Some(vec![Some(1.25), Some(-25.0), None, None, None, Some(7.0)])
    );
    let diagnostics: Vec<_> = found[0]
        .diagnostics
        .iter()
        .map(|d| (d.code, d.path.clone()))
        .collect();
    assert_eq!(diagnostics, [("chart-x-not-numeric", Some(vec![0, 0, 0]))]);
    assert_eq!(
        found[0].diagnostics[0].partname.as_deref(),
        Some("/ppt/charts/chart1.xml")
    );
    let plain = b.parse();
    let chart = plain.slides[0].shapes[0].chart.as_ref().unwrap();
    assert_eq!(chart.plots[0].series[0].x_values, None);
    assert!(matches!(
        b.parse_err(true),
        FastError::Strict(d) if d.code == "chart-x-not-numeric"
    ));
}

#[test]
fn string_x_obeys_the_point_limit_and_so_does_a_numeric_cache() {
    let cap = MAX_CHART_POINTS + 1;
    let over_string = format!(
        "<c:strRef><c:f>S!A1</c:f><c:strCache><c:ptCount val=\"{cap}\"/></c:strCache></c:strRef>"
    );
    assert!(matches!(
        export_err(&scatter(&over_string, &num_cache("1", &[(0, "1")]))),
        FastError::Budget(_)
    ));
    let over_number = num_cache(&cap.to_string(), &[(0, "1")]);
    assert!(matches!(
        export_err(&scatter(&num_cache("1", &[(0, "1")]), &over_number)),
        FastError::Budget(_)
    ));
}

#[test]
fn a_chart_that_cannot_be_read_is_an_error_and_not_an_empty_export() {
    let missing = builder().slide(slide(&chart_frame(2, "rIdGone")));
    assert!(matches!(export_err(&missing), FastError::Core(_)));
    let external = builder().slide(slide(&chart_frame(2, "rIdX")).external(
        "rIdX",
        "chart",
        "https://example.com/c.xml",
    ));
    assert!(matches!(export_err(&external), FastError::Core(_)));
    let no_id = builder().slide(slide(&chart_frame(2, "rIdC").replace(" r:id=\"rIdC\"", "")));
    assert!(matches!(export_err(&no_id), FastError::Core(_)));
    let not_a_chart = builder()
        .slide(slide(&chart_frame(2, "rIdC")).rel("rIdC", "chart", "../charts/chart1.xml"))
        .part(
            "ppt/charts/chart1.xml",
            crate::opc::constants::ct::DML_CHART,
            "<c:other xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"/>",
        );
    assert!(matches!(export_err(&not_a_chart), FastError::Core(_)));
    let mut dangling_slide = builder().slide(slide(""));
    dangling_slide.extra_sld_ids = "<p:sldId id=\"300\" r:id=\"rIdNope\"/>".to_owned();
    assert!(matches!(export_err(&dangling_slide), FastError::Core(_)));
    assert!(extract(&dangling_slide.package(), false).is_ok());
}

#[test]
fn diagnostics_belong_to_the_chart_they_were_found_in() {
    let good = ser(0, 0, "A", &val(&num_cache("2", &[(0, "1"), (1, "x")])));
    let space = format!(
        "<c:chartSpace {}><c:chart><c:plotArea><c:lineChart>{good}</c:lineChart></c:plotArea></c:chart></c:chartSpace>",
        super::NS
    );
    let clean = space.replace("<c:v>x</c:v>", "<c:v>2</c:v>");
    let shapes = format!(
        "{}{}",
        chart_frame(2, "rIdA").replace("id=\"2\"", "id=\"zz\""),
        chart_frame(3, "rIdB")
    );
    let b = builder()
        .slide(
            slide(&shapes)
                .rel("rIdA", "chart", "../charts/chart1.xml")
                .rel("rIdB", "chart", "../charts/chart2.xml"),
        )
        .part(
            "ppt/charts/chart1.xml",
            crate::opc::constants::ct::DML_CHART,
            &space,
        )
        .part(
            "ppt/charts/chart2.xml",
            crate::opc::constants::ct::DML_CHART,
            &clean,
        );
    let found = export(&b);
    assert_eq!(found.len(), 2);
    let codes: Vec<_> = found[0].diagnostics.iter().map(|d| d.code).collect();
    assert_eq!(codes, ["chart-bad-number"]);
    assert!(found[1].diagnostics.is_empty());
}

mod effective {
    use super::super::{builder, slide};
    use crate::fast::model::DeckModel;
    use crate::fast::{ExtractOptions, FastError, extract_with_options};

    fn parse(b: &super::Builder, strict: bool, effective: bool) -> Result<DeckModel, FastError> {
        extract_with_options(&b.package(), ExtractOptions { strict, effective })
    }

    fn paragraph(p_pr: &str, runs: &str) -> String {
        format!("<a:p>{p_pr}{runs}</a:p>")
    }

    fn text_shape(paragraphs: &str) -> String {
        format!(
            "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"t\"/><p:cNvSpPr txBox=\"1\"/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>"
        )
    }

    const DEFAULTS: &str =
        "<a:pPr><a:defRPr sz=\"2300\"><a:latin typeface=\"Example\"/></a:defRPr></a:pPr>";

    fn runs_of(deck: &DeckModel, paragraph: usize) -> Vec<(Option<i64>, Option<String>)> {
        deck.slides[0].shapes[0]
            .text_frame
            .as_ref()
            .unwrap()
            .paragraphs[paragraph]
            .runs
            .iter()
            .map(|r| (r.size, r.font_name.clone()))
            .collect()
    }

    #[test]
    fn size_and_typeface_fall_back_to_the_paragraph_defaults_one_property_at_a_time() {
        let runs = [
            "<a:r><a:t>none</a:t></a:r>",
            "<a:r><a:rPr sz=\"1000\"/><a:t>size</a:t></a:r>",
            "<a:r><a:rPr><a:latin typeface=\"Own\"/></a:rPr><a:t>face</a:t></a:r>",
            "<a:r><a:rPr sz=\"1000\"><a:latin typeface=\"Own\"/></a:rPr><a:t>both</a:t></a:r>",
            "<a:r><a:rPr b=\"1\"/><a:t>other</a:t></a:r>",
            "<a:r><a:rPr><a:latin/></a:rPr><a:t>bare</a:t></a:r>",
        ]
        .concat();
        let no_defaults = paragraph("", "<a:r><a:t>x</a:t></a:r>");
        let only_size = paragraph(
            "<a:pPr><a:defRPr sz=\"900\"/></a:pPr>",
            "<a:r><a:rPr><a:latin typeface=\"Own\"/></a:rPr><a:t>x</a:t></a:r>",
        );
        let b = builder().slide(slide(&text_shape(&format!(
            "{}{no_defaults}{only_size}",
            paragraph(DEFAULTS, &runs)
        ))));
        let plain = parse(&b, false, false).unwrap();
        assert!(runs_of(&plain, 0).iter().skip(1).any(|r| r.0.is_some()));
        assert_eq!(runs_of(&plain, 0)[0], (None, None));
        let deck = parse(&b, false, true).unwrap();
        let own = Some("Own".to_owned());
        let inherited = Some("Example".to_owned());
        assert_eq!(
            runs_of(&deck, 0),
            [
                (Some(292_100), inherited.clone()),
                (Some(127_000), inherited.clone()),
                (Some(292_100), own.clone()),
                (Some(127_000), own.clone()),
                (Some(292_100), inherited),
                (Some(292_100), None),
            ]
        );
        assert_eq!(runs_of(&deck, 1), [(None, None)]);
        assert_eq!(runs_of(&deck, 2), [(Some(114_300), own)]);
        assert!(deck.diagnostics.is_empty(), "{:?}", deck.diagnostics);
    }

    #[test]
    fn a_malformed_default_is_one_diagnostic_per_paragraph_and_strict_stops() {
        let bad = "<a:pPr><a:defRPr sz=\"big\"/></a:pPr>";
        let runs = "<a:r><a:t>a</a:t></a:r><a:r><a:t>b</a:t></a:r><a:r><a:rPr sz=\"100\"><a:latin typeface=\"F\"/></a:rPr><a:t>c</a:t></a:r>";
        let b = builder().slide(slide(&text_shape(&paragraph(bad, runs))));
        let deck = parse(&b, false, true).unwrap();
        let codes: Vec<_> = deck
            .diagnostics
            .iter()
            .map(|d| (d.code, d.path.clone()))
            .collect();
        assert_eq!(codes, [("bad-int", Some(vec![0, 0]))]);
        assert!(matches!(parse(&b, true, true), Err(FastError::Strict(d)) if d.code == "bad-int"));
        assert!(parse(&b, true, false).is_ok());
        let explicit = paragraph(
            bad,
            "<a:r><a:rPr sz=\"100\"><a:latin typeface=\"F\"/></a:rPr><a:t>c</a:t></a:r>",
        );
        let b = builder().slide(slide(&text_shape(&explicit)));
        assert!(parse(&b, true, true).unwrap().diagnostics.is_empty());
    }

    #[test]
    fn a_malformed_run_size_keeps_the_diagnostic_and_does_not_take_the_default() {
        let runs = "<a:r><a:rPr sz=\"huge\"/><a:t>a</a:t></a:r>";
        let b = builder().slide(slide(&text_shape(&paragraph(DEFAULTS, runs))));
        let deck = parse(&b, false, true).unwrap();
        assert_eq!(runs_of(&deck, 0), [(None, Some("Example".to_owned()))]);
        assert_eq!(deck.diagnostics.len(), 1);
        assert_eq!(deck.diagnostics[0].code, "bad-int");
    }

    #[test]
    fn table_cells_and_notes_use_the_same_rule() {
        let cell = format!(
            "<a:tc><a:txBody><a:bodyPr/>{}</a:txBody></a:tc>",
            paragraph(DEFAULTS, "<a:r><a:t>c</a:t></a:r>")
        );
        let frame = format!(
            "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"2\" name=\"T\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/table\"><a:tbl><a:tblGrid><a:gridCol w=\"1\"/></a:tblGrid><a:tr h=\"1\">{cell}</a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>"
        );
        let b = builder().slide(slide(&frame));
        let at = |deck: &DeckModel| {
            let table = deck.slides[0].shapes[0].table.as_ref().unwrap();
            let run = &table.rows[0].cells[0]
                .text_frame
                .as_ref()
                .unwrap()
                .paragraphs[0]
                .runs[0];
            (run.size, run.font_name.clone())
        };
        assert_eq!(at(&parse(&b, false, false).unwrap()), (None, None));
        assert_eq!(
            at(&parse(&b, false, true).unwrap()),
            (Some(292_100), Some("Example".to_owned()))
        );
    }
}

mod through_the_lean_reader {
    use super::super::{builder, chart_frame, num_cache, ser, slide};
    use super::{Builder, val};
    use crate::fast::lean::{read_charts_with, read_options_with};
    use crate::fast::{ExtractOptions, FastError, extract_charts, extract_with_options};

    const DEFAULTS: &str =
        "<a:pPr><a:defRPr sz=\"2300\"><a:latin typeface=\"Example\"/></a:defRPr></a:pPr>";

    fn text(id: u32) -> String {
        format!(
            "<p:sp><p:nvSpPr><p:cNvPr id=\"{id}\" name=\"t\"/><p:cNvSpPr txBox=\"1\"/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:p>{DEFAULTS}<a:r><a:t>t{id}</a:t></a:r></a:p></p:txBody></p:sp>"
        )
    }

    fn deck(slides: usize, broken: &[usize]) -> Builder {
        let space = format!(
            "<c:chartSpace {}><c:chart><c:plotArea><c:barChart>{}</c:barChart></c:plotArea></c:chart></c:chartSpace>",
            super::super::NS,
            ser(0, 0, "S", &val(&num_cache("2", &[(0, "1"), (1, "2")])))
        );
        let mut b = builder().part(
            "ppt/charts/chart1.xml",
            crate::opc::constants::ct::DML_CHART,
            &space,
        );
        for at in 0..slides {
            let rid = if broken.contains(&at) {
                "rIdGone"
            } else {
                "rIdC"
            };
            let shapes = format!("{}{}", text(2), chart_frame(3, rid));
            b = b.slide(slide(&shapes).rel("rIdC", "chart", "../charts/chart1.xml"));
        }
        b
    }

    #[test]
    fn the_charts_of_the_lean_reader_equal_the_package_walk_on_any_worker_count() {
        let b = deck(12, &[]);
        let expected = extract_charts(&b.package()).unwrap();
        assert_eq!(expected.len(), 12);
        let bytes = b.bytes();
        for workers in [1, 2, 4, 8] {
            let (found, threads) = read_charts_with(&bytes, workers).unwrap();
            assert_eq!(found, expected, "{workers} workers");
            assert!(threads >= 1 && threads <= workers, "{threads} threads");
        }
    }

    #[test]
    fn several_workers_report_the_error_of_the_first_unreadable_slide() {
        let b = deck(12, &[3, 9]);
        let message = |e: FastError| e.to_string();
        let expected = message(extract_charts(&b.package()).unwrap_err());
        assert!(expected.contains("rIdGone"), "{expected}");
        let bytes = b.bytes();
        for workers in [1, 4, 8] {
            let found = read_charts_with(&bytes, workers).unwrap_err();
            assert_eq!(message(found), expected, "{workers} workers");
        }
    }

    #[test]
    fn a_slide_list_entry_without_a_part_is_an_error_for_the_lean_reader_too() {
        let mut b = deck(2, &[]);
        b.extra_sld_ids = "<p:sldId id=\"300\" r:id=\"rIdNope\"/>".to_owned();
        let expected = extract_charts(&b.package()).unwrap_err().to_string();
        let found = read_charts_with(&b.bytes(), 4).unwrap_err().to_string();
        assert_eq!(found, expected);
        assert!(expected.contains("rIdNope"), "{expected}");
    }

    #[test]
    fn effective_values_of_the_lean_reader_equal_the_package_walk_on_any_worker_count() {
        let b = deck(12, &[]);
        let bytes = b.bytes();
        for strict in [false, true] {
            let options = ExtractOptions {
                strict,
                effective: true,
            };
            let expected = extract_with_options(&b.package(), options).unwrap();
            let run = &expected.slides[5].shapes[0]
                .text_frame
                .as_ref()
                .unwrap()
                .paragraphs[0]
                .runs[0];
            assert_eq!(run.size, Some(292_100));
            for workers in [1, 4] {
                let found = read_options_with(&bytes, options, workers).unwrap();
                assert_eq!(found, expected, "strict {strict}, {workers} workers");
            }
            let plain = ExtractOptions {
                effective: false,
                ..options
            };
            let found = read_options_with(&bytes, plain, 4).unwrap();
            assert_ne!(found, expected);
        }
    }
}
