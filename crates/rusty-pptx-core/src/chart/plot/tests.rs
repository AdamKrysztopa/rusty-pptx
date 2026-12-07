use super::*;

const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" \
                  xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";

fn parse(tag: &str, inner: &str) -> (Document, Plot) {
    let xml = format!("<c:{tag} {NS}>{inner}</c:{tag}>");
    let doc = Document::parse(xml.as_bytes()).unwrap();
    let node = doc.root();
    let kind = PlotKind::of(&doc, node).unwrap();
    (doc, Plot { node, kind })
}

fn body(doc: &Document) -> String {
    let mut out = Vec::new();
    doc.serialize(&mut out);
    let all = String::from_utf8(out).unwrap();
    let start = all.find("<c:").unwrap();
    let text = all[start..].trim_end();
    match text.split_once('>') {
        Some((head, _)) if head.ends_with('/') => String::new(),
        Some((_, rest)) => rest[..rest.rfind("</").unwrap()].to_owned(),
        None => String::new(),
    }
}

fn int(v: i128) -> PyVal {
    PyVal::Int(PyInt::Small(v))
}

fn kind_of(tag: &str) -> PlotKind {
    parse(tag, "").1.kind
}

#[test]
fn every_tag_of_the_factory_dictionary_maps() {
    // plot.py:237-245
    for (tag, kind) in [
        ("areaChart", PlotKind::Area),
        ("area3DChart", PlotKind::Area3D),
        ("barChart", PlotKind::Bar),
        ("bubbleChart", PlotKind::Bubble),
        ("doughnutChart", PlotKind::Doughnut),
        ("lineChart", PlotKind::Line),
        ("pieChart", PlotKind::Pie),
        ("radarChart", PlotKind::Radar),
        ("scatterChart", PlotKind::Xy),
    ] {
        assert_eq!(kind_of(tag), kind, "{tag}");
    }
}

#[test]
fn the_other_seven_plot_tags_and_foreign_elements_are_unknown() {
    for tag in [
        "bar3DChart",
        "line3DChart",
        "ofPieChart",
        "pie3DChart",
        "stockChart",
        "surface3DChart",
        "surfaceChart",
        "fooChart",
    ] {
        assert_eq!(kind_of(tag), PlotKind::Unknown, "{tag}");
    }
}

#[test]
fn factory_entries_are_the_dictionary() {
    let entries: Vec<_> = PlotKind::factory_entries().collect();
    assert_eq!(entries.len(), 9);
    assert_eq!(
        entries[0],
        (format!("{{{CHART_NS}}}areaChart"), PlotKind::Area)
    );
    for (clark, kind) in entries {
        let local = clark.rsplit('}').next().unwrap();
        assert_eq!(kind_of(local), kind, "{clark}");
    }
}

#[test]
fn kind_unknown_message() {
    let (doc, plot) = parse("surfaceChart", "");
    let err = PlotKind::supported(&doc, plot.node).unwrap_err();
    assert!(matches!(err, Error::Value(_)));
    assert_eq!(
        err.to_string(),
        "unsupported plot type {http://schemas.openxmlformats.org/drawingml/2006/chart}surfaceChart"
    );
}

#[test]
fn class_names_round_trip() {
    let names: Vec<_> = PlotKind::INSPECTED
        .iter()
        .map(|k| k.class_name().unwrap())
        .collect();
    assert_eq!(
        names,
        [
            "AreaPlot",
            "Area3DPlot",
            "BarPlot",
            "BubblePlot",
            "DoughnutPlot",
            "LinePlot",
            "PiePlot",
            "RadarPlot",
            "XyPlot"
        ]
    );
    for kind in PlotKind::INSPECTED {
        assert_eq!(
            PlotKind::from_class_name(kind.class_name().unwrap()),
            Some(kind)
        );
    }
    assert_eq!(PlotKind::from_class_name("MyBar"), None);
    assert_eq!(PlotKind::Unknown.class_name(), None);
    assert_eq!(PlotKind::Area3D.method_stem(), Some("area_3d"));
}

fn typed(tag: &str, inner: &str) -> Result<XlChartType> {
    let (doc, plot) = parse(tag, inner);
    chart_type(
        plot.kind,
        &mut DocFacts {
            doc: &doc,
            x_chart: plot.node,
        },
    )
}

fn ser(inner: &str) -> String {
    format!("<c:ser>{inner}</c:ser>")
}

#[test]
fn chart_type_matrix() {
    use XlChartType as T;
    let none = ser("<c:marker><c:symbol val=\"none\"/></c:marker>");
    let circle = ser("<c:marker><c:symbol val=\"circle\"/></c:marker>");
    let no_line = ser("<c:spPr><a:ln><a:noFill/></a:ln></c:spPr>");
    let mut rows: Vec<(&str, String, T)> = vec![
        ("areaChart", String::new(), T::Area),
        (
            "areaChart",
            "<c:grouping val=\"stacked\"/>".into(),
            T::AreaStacked,
        ),
        (
            "areaChart",
            "<c:grouping val=\"percentStacked\"/>".into(),
            T::AreaStacked100,
        ),
        ("area3DChart", "<c:grouping/>".into(), T::ThreeDArea),
        (
            "area3DChart",
            "<c:grouping val=\"stacked\"/>".into(),
            T::ThreeDAreaStacked,
        ),
        (
            "area3DChart",
            "<c:grouping val=\"percentStacked\"/>".into(),
            T::ThreeDAreaStacked100,
        ),
        ("barChart", "<c:barDir/>".into(), T::ColumnClustered),
        (
            "barChart",
            "<c:barDir/><c:grouping/>".into(),
            T::ColumnClustered,
        ),
        (
            "barChart",
            "<c:barDir val=\"bar\"/>".into(),
            T::BarClustered,
        ),
        (
            "barChart",
            "<c:barDir val=\"bar\"/><c:grouping val=\"stacked\"/>".into(),
            T::BarStacked,
        ),
        (
            "barChart",
            "<c:barDir val=\"bar\"/><c:grouping val=\"percentStacked\"/>".into(),
            T::BarStacked100,
        ),
        (
            "barChart",
            "<c:barDir val=\"col\"/><c:grouping val=\"stacked\"/>".into(),
            T::ColumnStacked,
        ),
        (
            "barChart",
            "<c:barDir val=\"col\"/><c:grouping val=\"percentStacked\"/>".into(),
            T::ColumnStacked100,
        ),
        ("bubbleChart", ser(""), T::Bubble),
        ("bubbleChart", ser("<c:bubble3D val=\"0\"/>"), T::Bubble),
        ("bubbleChart", ser("<c:bubble3D/>"), T::BubbleThreeDEffect),
        ("pieChart", ser(""), T::Pie),
        ("pieChart", ser("<c:explosion/>"), T::PieExploded),
        ("doughnutChart", ser(""), T::Doughnut),
        ("doughnutChart", ser("<c:explosion/>"), T::DoughnutExploded),
        ("lineChart", String::new(), T::LineMarkers),
        ("lineChart", circle.clone(), T::LineMarkers),
        ("lineChart", format!("{circle}{none}"), T::Line),
        (
            "lineChart",
            "<c:grouping val=\"stacked\"/>".into(),
            T::LineMarkersStacked,
        ),
        (
            "lineChart",
            format!("<c:grouping val=\"percentStacked\"/>{none}"),
            T::LineStacked100,
        ),
        (
            "lineChart",
            format!("<c:grouping val=\"stacked\"/>{none}"),
            T::LineStacked,
        ),
        (
            "lineChart",
            "<c:grouping val=\"percentStacked\"/>".into(),
            T::LineMarkersStacked100,
        ),
        ("radarChart", "<c:radarStyle/>".into(), T::Radar),
        (
            "radarChart",
            "<c:radarStyle val=\"filled\"/>".into(),
            T::RadarFilled,
        ),
        (
            "radarChart",
            "<c:radarStyle val=\"marker\"/>".into(),
            T::RadarMarkers,
        ),
        (
            "radarChart",
            format!("<c:radarStyle val=\"marker\"/>{none}{circle}"),
            T::Radar,
        ),
        (
            "radarChart",
            format!("<c:radarStyle val=\"marker\"/>{circle}{none}"),
            T::RadarMarkers,
        ),
        ("scatterChart", "<c:scatterStyle/>".into(), T::XyScatter),
        (
            "scatterChart",
            "<c:scatterStyle val=\"marker\"/>".into(),
            T::XyScatter,
        ),
        (
            "scatterChart",
            "<c:scatterStyle val=\"lineMarker\"/>".into(),
            T::XyScatterLines,
        ),
        (
            "scatterChart",
            format!("<c:scatterStyle val=\"lineMarker\"/>{none}"),
            T::XyScatterLinesNoMarkers,
        ),
        (
            "scatterChart",
            format!("<c:scatterStyle val=\"lineMarker\"/>{no_line}"),
            T::XyScatter,
        ),
        (
            "scatterChart",
            "<c:scatterStyle val=\"smoothMarker\"/>".into(),
            T::XyScatterSmooth,
        ),
        (
            "scatterChart",
            format!("<c:scatterStyle val=\"smoothMarker\"/>{none}"),
            T::XyScatterSmoothNoMarkers,
        ),
    ];
    for (tag, inner, want) in rows.drain(..) {
        match typed(tag, &inner) {
            Ok(got) => assert_eq!(got, want, "{tag} {inner}"),
            Err(e) => panic!("{tag} {inner}: {e}"),
        }
    }
}

#[test]
fn chart_type_key_error_bar_standard() {
    for value in ["standard", "zz"] {
        let err = typed(
            "barChart",
            &format!("<c:barDir val=\"bar\"/><c:grouping val=\"{value}\"/>"),
        )
        .unwrap_err();
        assert!(matches!(&err, Error::Key(k) if k == value), "{err:?}");
    }
    let err = typed("areaChart", "<c:grouping val=\"clustered\"/>").unwrap_err();
    assert!(matches!(&err, Error::Key(k) if k == "clustered"));
}

#[test]
fn chart_type_index_error_radar_and_scatter() {
    for tag in ["radarChart", "scatterChart"] {
        let err = typed(tag, "").unwrap_err();
        assert!(matches!(err, Error::Index(_)), "{tag}");
        assert_eq!(err.to_string(), "list index out of range");
    }
}

#[test]
fn chart_type_bad_bar_dir() {
    assert_eq!(
        typed("barChart", "").unwrap_err().to_string(),
        "required ``<c:barDir>`` child element not present"
    );
    assert_eq!(
        typed("barChart", "<c:barDir val=\"zz\"/>")
            .unwrap_err()
            .to_string(),
        "invalid barChart.barDir value 'zz'"
    );
}

/// Records each read the decision tables make.
struct Recording(Vec<String>);

impl PlotFacts for Recording {
    type Style = ();
    fn grouping(&mut self, table: &[(&'static str, XlChartType)]) -> Result<XlChartType> {
        let keys: Vec<_> = table.iter().map(|(k, _)| *k).collect();
        self.0.push(format!("grouping {}", keys.join(",")));
        Ok(table[0].1)
    }
    fn element_again(&mut self) -> Result<()> {
        self.0.push("element".into());
        Ok(())
    }
    fn bar_dir_is(&mut self, dir: &'static str) -> Result<bool> {
        self.0.push(format!("barDir == {dir}"));
        Ok(false)
    }
    fn bad_bar_dir(&mut self) -> Result<Error> {
        self.0.push("barDir message".into());
        Ok(Error::Value("bad".into()))
    }
    fn any(&mut self, xpath: &'static str) -> Result<bool> {
        self.0.push(format!("any {xpath}"));
        Ok(false)
    }
    fn first_is_none(&mut self, xpath: &'static str) -> Result<bool> {
        self.0.push(format!("first {xpath}"));
        Ok(false)
    }
    fn first_bool_val(&mut self, xpath: &'static str) -> Result<Option<bool>> {
        self.0.push(format!("bool {xpath}"));
        Ok(None)
    }
    fn style(&mut self, xpath: &'static str) -> Result<()> {
        self.0.push(format!("style {xpath}"));
        Ok(())
    }
    fn style_is(&mut self, _: &(), value: Option<&'static str>) -> Result<bool> {
        self.0.push(format!("is {value:?}"));
        Ok(false)
    }
}

// The order is read from plot.py:283-412.
#[test]
fn facts_called_in_upstream_order() {
    let calls = |kind| {
        let mut facts = Recording(Vec::new());
        let _ = chart_type(kind, &mut facts);
        facts.0
    };
    assert_eq!(
        calls(PlotKind::Bar),
        ["barDir == bar", "barDir == col", "barDir message"]
    );
    assert_eq!(
        calls(PlotKind::Line),
        [
            "any c:ser/c:marker/c:symbol[@val=\"none\"]",
            "element",
            "grouping standard,stacked,percentStacked"
        ]
    );
    assert_eq!(
        calls(PlotKind::Radar),
        [
            "style c:radarStyle",
            "is None",
            "is Some(\"filled\")",
            "first c:ser/c:marker/c:symbol"
        ]
    );
    assert_eq!(
        calls(PlotKind::Xy),
        [
            "style c:scatterStyle",
            "is Some(\"lineMarker\")",
            "is Some(\"smoothMarker\")"
        ]
    );
    assert_eq!(calls(PlotKind::Pie), ["any ./c:ser/c:explosion"]);
    assert_eq!(calls(PlotKind::Bubble), ["bool c:ser/c:bubble3D"]);
    assert_eq!(
        calls(PlotKind::Area),
        ["grouping standard,stacked,percentStacked"]
    );
}

const BAR: &str = "<c:barDir val=\"col\"/><c:ser/><c:axId val=\"1\"/>";

#[test]
fn vary_by_categories_default_and_writes() {
    let (mut doc, plot) = parse("barChart", BAR);
    assert!(plot.vary_by_categories(&doc).unwrap());
    plot.set_vary_by_categories(&mut doc, false).unwrap();
    assert_eq!(
        body(&doc),
        "<c:barDir val=\"col\"/><c:varyColors val=\"0\"/><c:ser/><c:axId val=\"1\"/>"
    );
    assert!(!plot.vary_by_categories(&doc).unwrap());
    plot.set_vary_by_categories(&mut doc, true).unwrap();
    assert!(body(&doc).contains("<c:varyColors/>"));
}

#[test]
fn set_gap_width_rejected_leaves_empty() {
    let (mut doc, plot) = parse("barChart", BAR);
    assert_eq!(plot.gap_width(&doc).unwrap(), PyInt::Small(150));
    let err = plot.set_gap_width(&mut doc, &int(501)).unwrap_err();
    assert_eq!(
        err.to_string(),
        "value must be in range 0 to 500 inclusive, got 501"
    );
    assert!(body(&doc).contains("<c:gapWidth/>"));
    plot.set_gap_width(&mut doc, &int(300)).unwrap();
    assert_eq!(plot.gap_width(&doc).unwrap(), PyInt::Small(300));
    plot.set_gap_width(&mut doc, &int(150)).unwrap();
    assert!(body(&doc).contains("<c:gapWidth/>"));
}

#[test]
fn set_overlap_zero_removes() {
    let (mut doc, plot) = parse("barChart", BAR);
    assert_eq!(plot.overlap(&doc).unwrap(), PyInt::Small(0));
    plot.set_overlap(&mut doc, &int(-40)).unwrap();
    assert_eq!(plot.overlap(&doc).unwrap(), PyInt::Small(-40));
    plot.set_overlap(&mut doc, &int(0)).unwrap();
    assert!(!body(&doc).contains("overlap"));
    let err = plot.set_overlap(&mut doc, &int(101)).unwrap_err();
    assert_eq!(
        err.to_string(),
        "value must be in range -100 to 100 inclusive, got 101"
    );
    assert!(body(&doc).contains("<c:overlap/>"));
}

#[test]
fn set_bubble_scale_rejected_leaves_empty() {
    let (mut doc, plot) = parse("bubbleChart", "<c:ser/><c:axId val=\"1\"/>");
    assert_eq!(plot.bubble_scale(&doc).unwrap(), PyInt::Small(100));
    plot.set_bubble_scale(&mut doc, Some(&int(70))).unwrap();
    assert_eq!(plot.bubble_scale(&doc).unwrap(), PyInt::Small(70));
    let err = plot
        .set_bubble_scale(&mut doc, Some(&int(301)))
        .unwrap_err();
    assert_eq!(
        err.to_string(),
        "value must be in range 0 to 300 inclusive, got 301"
    );
    assert_eq!(body(&doc), "<c:ser/><c:bubbleScale/><c:axId val=\"1\"/>");
    plot.set_bubble_scale(&mut doc, None).unwrap();
    assert_eq!(body(&doc), "<c:ser/><c:axId val=\"1\"/>");
}

#[test]
fn set_has_data_labels_default_xml() {
    let (mut doc, plot) = parse("barChart", BAR);
    assert!(!plot.has_data_labels(&doc).unwrap());
    assert_eq!(
        plot.data_labels(&doc).unwrap_err().to_string(),
        "plot has no data labels, set has_data_labels = True first"
    );
    plot.set_has_data_labels(&mut doc, true).unwrap();
    let xml = body(&doc);
    assert!(
        xml.contains(
            "<c:dLbls><c:showLegendKey val=\"0\"/><c:showVal val=\"1\"/>\
         <c:showCatName val=\"0\"/><c:showSerName val=\"0\"/><c:showPercent val=\"0\"/>\
         <c:showBubbleSize val=\"0\"/><c:showLeaderLines val=\"1\"/></c:dLbls>"
        ),
        "{xml}"
    );
    assert!(plot.has_data_labels(&doc).unwrap());
    plot.data_labels(&doc).unwrap();
    plot.set_has_data_labels(&mut doc, true).unwrap();
    assert_eq!(body(&doc), xml);
    plot.set_has_data_labels(&mut doc, false).unwrap();
    assert!(!body(&doc).contains("dLbls"));
}

#[test]
fn dlbls_position_line_chart() {
    let (mut doc, plot) = parse("lineChart", "<c:grouping/><c:ser/><c:marker/>");
    plot.set_has_data_labels(&mut doc, true).unwrap();
    let xml = body(&doc);
    let (before, after) = xml.split_once("</c:dLbls>").unwrap();
    assert!(
        before.starts_with("<c:grouping/><c:ser/><c:dLbls>"),
        "{xml}"
    );
    assert_eq!(after, "<c:marker/>");
}

#[test]
fn missing_member_area3d() {
    let (mut doc, plot) = parse("area3DChart", "");
    for (err, member) in [
        (plot.has_data_labels(&doc).unwrap_err(), "dLbls"),
        (plot.data_labels(&doc).unwrap_err(), "dLbls"),
        (plot.vary_by_categories(&doc).unwrap_err(), "varyColors"),
        (
            plot.set_has_data_labels(&mut doc, false).unwrap_err(),
            "_remove_dLbls",
        ),
        (
            plot.set_has_data_labels(&mut doc, true).unwrap_err(),
            "dLbls",
        ),
        (
            plot.set_vary_by_categories(&mut doc, true).unwrap_err(),
            "get_or_add_varyColors",
        ),
    ] {
        assert!(matches!(err, Error::Attribute(_)), "{err:?}");
        assert_eq!(
            err.to_string(),
            format!("'CT_Area3DChart' object has no attribute '{member}'")
        );
    }
}

#[test]
fn the_ranges_are_the_simple_types() {
    for which in [Percent::GapWidth, Percent::Overlap, Percent::BubbleScale] {
        let (min, max) = which.range();
        which.check(&int(min)).unwrap();
        which.check(&int(max)).unwrap();
        for out in [min - 1, max + 1] {
            let want = OUT_OF_RANGE
                .replacen("%d", &min.to_string(), 1)
                .replacen("%d", &max.to_string(), 1)
                .replacen("%d", &out.to_string(), 1);
            assert_eq!(which.check(&int(out)).unwrap_err().to_string(), want);
        }
        let err = which.check(&PyVal::Float(1.0)).unwrap_err().to_string();
        assert_eq!(err, NOT_INTEGRAL.replace("%s", "<class 'float'>"));
    }
}

#[test]
fn write_val_sets_the_text_or_removes_the_attribute() {
    let (mut doc, plot) = parse("barChart", BAR);
    let gap = plot.begin_gap_width(&mut doc).unwrap();
    write_val(&mut doc, gap, Some("loud")).unwrap();
    assert!(body(&doc).contains("<c:gapWidth val=\"loud\"/>"));
    write_val(&mut doc, gap, None).unwrap();
    assert!(body(&doc).contains("<c:gapWidth/>"));
    write_val(&mut doc, gap, None).unwrap();
    assert!(write_val(&mut doc, gap, Some("a\u{0}b")).is_err());
    assert!(body(&doc).contains("<c:gapWidth/>"));
}

#[test]
fn a_percentage_holds_only_its_own_child() {
    for (which, own) in [
        (Percent::GapWidth, "gapWidth"),
        (Percent::Overlap, "overlap"),
        (Percent::BubbleScale, "bubbleScale"),
    ] {
        for tag in ["gapWidth", "overlap", "bubbleScale", "style", "barChart"] {
            let (doc, plot) = parse(tag, "");
            assert_eq!(
                which.holds(&doc, plot.node).unwrap(),
                tag == own,
                "{own} {tag}"
            );
        }
    }
}
