use super::*;
use crate::chart::data::{Attr, Escape, Text};
use crate::chart::xmlwriter::tests::{FIXTURES, Holding, NativeData, fixture_json};
use crate::enums::PptxEnum;
use serde_json::Value;

/// Raises at the nth read of one attribute, as the oracle's failing proxy does.
struct FailAt<S> {
    inner: S,
    attr: &'static str,
    nth: usize,
    seen: usize,
}

impl<S: ChartSource> ChartSource for FailAt<S> {
    fn root(&self) -> Obj {
        self.inner.root()
    }

    fn attr(&mut self, owner: Obj, attr: Attr) -> Result<Obj> {
        if attr.expr() == self.attr {
            self.seen += 1;
            if self.seen == self.nth {
                return Err(Error::External(Box::new(std::io::Error::other("boom"))));
            }
        }
        self.inner.attr(owner, attr)
    }

    fn item0(&mut self, seq: Obj) -> Result<Obj> {
        self.inner.item0(seq)
    }

    fn iter(&mut self, obj: Obj) -> Result<Obj> {
        self.inner.iter(obj)
    }

    fn next(&mut self, it: Obj) -> Result<Option<Obj>> {
        self.inner.next(it)
    }

    fn len(&mut self, obj: Obj) -> Result<usize> {
        self.inner.len(obj)
    }

    fn truth(&mut self, obj: Obj) -> Result<bool> {
        self.inner.truth(obj)
    }

    fn eq_int(&mut self, obj: Obj, n: i64) -> Result<bool> {
        self.inner.eq_int(obj, n)
    }

    fn is_none(&mut self, obj: Obj) -> Result<bool> {
        self.inner.is_none(obj)
    }

    fn format(&mut self, obj: Obj) -> Result<Text> {
        self.inner.format(obj)
    }

    fn escape(&mut self, obj: Obj, how: Escape) -> Result<Obj> {
        self.inner.escape(obj, how)
    }

    fn numeric_str_val(&mut self, category: Obj, date_1904: bool) -> Result<Obj> {
        self.inner.numeric_str_val(category, date_1904)
    }

    fn level_pt(&mut self, pair: Obj) -> Result<(Text, Text)> {
        self.inner.level_pt(pair)
    }
}

fn names() -> Vec<String> {
    let mut v: Vec<String> = std::fs::read_dir(format!("{FIXTURES}/rewrite"))
        .unwrap()
        .map(|e| {
            e.unwrap()
                .path()
                .file_stem()
                .unwrap()
                .to_str()
                .unwrap()
                .to_owned()
        })
        .collect();
    v.sort();
    v
}

fn serialized(doc: &Document) -> String {
    let mut out = Vec::new();
    doc.serialize_node(doc.root(), &mut out).unwrap();
    String::from_utf8(out).unwrap()
}

fn run_case(name: &str) -> String {
    let case = fixture_json(&format!("rewrite/{name}.json"));
    let mut doc = Document::parse(case["before"].as_str().unwrap().as_bytes()).unwrap();
    let space = doc.root();
    let chart_type = case["chart_type"].as_i64().unwrap();
    let data = NativeData::new(case["input"].clone());
    let result = match case.get("error_at") {
        None => {
            let mut data = data;
            replace_series_data(&mut doc, space, chart_type, &mut data)
        }
        Some(at) => {
            let attr = Attr::ALL
                .iter()
                .find(|a| a.expr() == at["attr"].as_str().unwrap())
                .unwrap();
            let mut data = FailAt {
                inner: data,
                attr: attr.expr(),
                nth: at["nth"].as_u64().unwrap() as usize,
                seen: 0,
            };
            replace_series_data(&mut doc, space, chart_type, &mut data)
        }
    };
    match (case.get("error_at"), result) {
        (None, Ok(())) => {}
        (Some(_), Err(Error::External(error))) => assert_eq!(error.to_string(), "boom"),
        (_, other) => panic!("{name}: {other:?}"),
    }
    let after = serialized(&doc);
    assert_eq!(after, case["after"].as_str().unwrap(), "{name}: tree after");
    after
}

// Probe: scripts/dump_chart_writer_goldens.py runs python-pptx 1.0.2's replace_series_data on each case (rewrite/*.json).
#[test]
fn every_rewrite_case_ends_in_the_oracles_tree() {
    let all = names();
    assert!(all.len() >= 25);
    for n in &all {
        run_case(n);
    }
}

#[test]
fn every_pass_of_the_rewriters_loops_lets_go_of_what_it_read() {
    let mut longest = 0;
    for name in names() {
        let case = fixture_json(&format!("rewrite/{name}.json"));
        let mut doc = Document::parse(case["before"].as_str().unwrap().as_bytes()).unwrap();
        let space = doc.root();
        let chart_type = case["chart_type"].as_i64().unwrap();
        let mut data = Holding::new(NativeData::new(case["input"].clone()));
        let _ = replace_series_data(&mut doc, space, chart_type, &mut data);
        data.assert_each_pass_let_go(&name);
        longest = longest.max(data.longest_loop());
    }
    assert!(longest > 2, "{longest}");
}

// Probe: rewrite/fail_category_series_values_2.json, written by scripts/dump_chart_writer_goldens.py (series 2 fails in `values`).
#[test]
fn a_failure_midway_leaves_the_series_the_oracle_leaves() {
    let after = run_case("fail_category_series_values_2");
    let start = after.match_indices("<c:ser>").nth(1).unwrap().0;
    let len = after[start..].find("</c:ser>").unwrap();
    let ser = &after[start..start + len];
    assert!(ser.contains("<c:tx>") && ser.contains("<c:cat>") && !ser.contains("<c:val>"));
}

#[test]
fn seven_chart_types_rewrite_as_non_category() {
    let kinds: Vec<_> = XlChartType::MEMBERS
        .iter()
        .map(|m| rewrite_kind(m.value() as i64))
        .collect();
    assert_eq!(
        kinds.iter().filter(|k| **k == RewriteKind::Bubble).count(),
        2
    );
    assert_eq!(kinds.iter().filter(|k| **k == RewriteKind::Xy).count(), 5);
    assert_eq!(
        kinds
            .iter()
            .filter(|k| **k == RewriteKind::Category)
            .count(),
        66
    );
    assert_eq!(rewrite_kind(-12345), RewriteKind::Category);
}

// xmlwriter.py:1788-1840.
#[test]
fn fragments_follow_upstreams_rewriters() {
    use Fragment as F;
    assert_eq!(fragments(RewriteKind::Category), &[F::Tx, F::Cat, F::Val]);
    assert_eq!(fragments(RewriteKind::Xy), &[F::Tx, F::XVal, F::YVal]);
    assert_eq!(
        fragments(RewriteKind::Bubble),
        &[F::Tx, F::XVal, F::YVal, F::BubbleSize]
    );
}

// xmlwriter.py:62-74, the factory's dict display.
#[test]
fn the_factory_table_is_upstreams_in_order() {
    let names: Vec<_> = REWRITER_MEMBERS.iter().map(|(m, _)| m.name()).collect();
    assert_eq!(
        names,
        [
            "BUBBLE",
            "BUBBLE_THREE_D_EFFECT",
            "XY_SCATTER",
            "XY_SCATTER_LINES",
            "XY_SCATTER_LINES_NO_MARKERS",
            "XY_SCATTER_SMOOTH",
            "XY_SCATTER_SMOOTH_NO_MARKERS",
        ]
    );
    for member in XlChartType::MEMBERS {
        let listed = REWRITER_MEMBERS.iter().find(|(m, _)| m == member);
        let kind = listed.map_or(RewriteKind::Category, |(_, kind)| *kind);
        assert_eq!(rewrite_kind(i64::from(member.value())), kind, "{member:?}");
    }
}

// xmlwriter.py:1778-1822.
#[test]
fn each_kind_names_upstreams_class() {
    use RewriteKind as K;
    assert_eq!(
        [K::Category, K::Xy, K::Bubble].map(K::class_name),
        [
            "_CategorySeriesXmlRewriter",
            "_XySeriesXmlRewriter",
            "_BubbleSeriesXmlRewriter",
        ]
    );
}

// xmlwriter.py:1788-1840.
#[test]
fn each_fragment_names_the_series_methods_upstream_calls() {
    use Fragment as F;
    let all = [F::Tx, F::Cat, F::Val, F::XVal, F::YVal, F::BubbleSize];
    assert_eq!(
        all.map(F::remove_method),
        [
            "_remove_tx",
            "_remove_cat",
            "_remove_val",
            "_remove_xVal",
            "_remove_yVal",
            "_remove_bubbleSize",
        ]
    );
    assert_eq!(
        all.map(F::insert_method),
        [
            "_insert_tx",
            "_insert_cat",
            "_insert_val",
            "_insert_xVal",
            "_insert_yVal",
            "_insert_bubbleSize",
        ]
    );
}

// Probe 2026-11-24, oracle 1.0.2: a plot area whose last xChart has no series, asked for more.
#[test]
fn growing_a_last_plot_without_series_raises_like_upstream() {
    let case = fixture_json("rewrite/cat_3_to_3.json");
    let before = case["before"].as_str().unwrap();
    let mut doc = Document::parse(before.as_bytes()).unwrap();
    let space = doc.root();
    for s in sers(&doc, space).unwrap() {
        doc.remove(s).unwrap();
    }
    match adjust_ser_count(&mut doc, space, 2) {
        Err(Error::Attribute(m)) => assert_eq!(m, "'NoneType' object has no attribute 'idx'"),
        other => panic!("{other:?}"),
    }
}

// The same probe, with no xChart at all.
#[test]
fn growing_a_plot_area_without_plots_raises_index_error() {
    let case = fixture_json("rewrite/cat_3_to_3.json");
    let mut doc = Document::parse(case["before"].as_str().unwrap().as_bytes()).unwrap();
    let space = doc.root();
    let pa = space_plot_area(&doc, space).unwrap();
    for x in plot_area_x_charts(&doc, pa).unwrap() {
        doc.remove(x).unwrap();
    }
    match adjust_ser_count(&mut doc, space, 2) {
        Err(Error::Index(m)) => assert_eq!(m, "tuple index out of range"),
        other => panic!("{other:?}"),
    }
}

#[test]
fn the_fixtures_name_only_known_attributes() {
    for n in names() {
        let case = fixture_json(&format!("rewrite/{n}.json"));
        if let Some(at) = case.get("error_at") {
            let want = at["attr"].as_str().unwrap();
            assert!(Attr::ALL.iter().any(|a| a.expr() == want), "{n}: {want}");
        }
        let _: &Value = &case["input"];
    }
}

#[test]
fn t30b_191_add_cloned_sers_computes_next_idx_before_target_idx_lookup() {
    let xml = concat!(
        r#"<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">"#,
        r#"<c:chart><c:plotArea><c:barChart>"#,
        r#"<c:ser><c:idx val="x"/><c:order val="0"/></c:ser>"#,
        r#"<c:ser><c:order val="1"/></c:ser>"#,
        r#"</c:barChart></c:plotArea></c:chart></c:chartSpace>"#,
    );
    let mut doc = Document::parse(xml.as_bytes()).unwrap();
    let space = doc.root();
    match adjust_ser_count(&mut doc, space, 3) {
        Err(Error::Value(m)) => assert!(m.contains("invalid literal for int()"), "{m}"),
        other => panic!("expected ValueError from next_idx before InvalidXmlError, got {other:?}"),
    }
}
