//! Expected values are pasted from python-pptx 1.0.2 probes (plan T26c §2).

use super::*;
use crate::chart::oxml_dispatch::golden;

#[test]
fn golden_chart() {
    golden::run("chart");
}

#[test]
fn golden_plot() {
    golden::run("plot");
}

#[test]
fn golden_shared() {
    golden::run("shared");
}

#[test]
fn typed_only_members_match_the_goldens() {
    golden::run_typed("chart");
    golden::run_typed("plot");
}

fn parse(xml: &str) -> Document {
    let c = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"";
    Document::parse(xml.replace("NS", c).as_bytes()).unwrap()
}

fn cat_with_count(count: &str, pts: &str) -> Document {
    parse(&format!(
        r#"<c:barChart NS><c:ser><c:order val="0"/><c:cat><c:strRef><c:strCache><c:ptCount val="{count}"/>{pts}</c:strCache></c:strRef></c:cat></c:ser></c:barChart>"#
    ))
}

// cat_pts answers the count range(ptCount) walks and the points present, so a count a file only
// declares allocates nothing. The oracle is never run on these counts.
#[test]
fn a_declared_count_costs_only_the_points_present() {
    for (count, len) in [
        ("99999999999999999999999", None),
        ("9223372036854775808", None),
        ("4611686018427387904", Some(1_usize << 62)),
        ("1000000000000", Some(1_000_000_000_000)),
    ] {
        let doc = cat_with_count(count, r#"<c:pt idx="7"><c:v>z</c:v></c:pt>"#);
        let pts = x_chart_cat_pts(&doc, doc.root()).unwrap();
        assert_eq!(pts.count.digits_unchecked(), count);
        assert_eq!(pts.len(), len, "{count}");
        assert_eq!(pts.present.keys().copied().collect::<Vec<_>>(), [7]);
    }
}

#[test]
fn only_indices_below_the_count_are_present_and_the_later_duplicate_wins() {
    let pts = r#"<c:pt idx="0"><c:v>a</c:v></c:pt><c:pt idx="2"><c:v>x</c:v></c:pt><c:pt idx="2"><c:v>y</c:v></c:pt><c:pt idx="3"><c:v>past</c:v></c:pt><c:pt idx="-1"><c:v>below</c:v></c:pt><c:pt idx="99999999999999999999999"><c:v>far</c:v></c:pt>"#;
    let doc = cat_with_count("3", pts);
    let found = x_chart_cat_pts(&doc, doc.root()).unwrap();
    assert_eq!(found.len(), Some(3));
    let text: Vec<_> = found
        .present
        .iter()
        .map(|(&at, &pt)| {
            let v = doc.children(pt).unwrap().next().unwrap();
            (at, doc.text(v).unwrap().unwrap().to_owned())
        })
        .collect();
    assert_eq!(text, [(0, "a".to_owned()), (2, "y".to_owned())]);
    let doc = cat_with_count("-3", pts);
    let found = x_chart_cat_pts(&doc, doc.root()).unwrap();
    assert_eq!(found.len(), Some(0));
    assert!(found.present.is_empty());
}

#[test]
fn chart_arg_is_the_value_type_of_the_attribute_setters() {
    let v: crate::chart::Arg = crate::oxml::pyval::PyVal::Bool(true);
    assert_eq!(v.repr().unwrap(), "True");
}

fn xml(doc: &Document, n: NodeId) -> String {
    crate::chart::oxml_dispatch::golden::tostring(doc, n).replace(
        " xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"",
        "",
    )
}

#[test]
fn layout_offset_is_set_by_a_number_and_zero_removes_the_manual_layout() {
    let mut doc = parse("<c:layout NS/>");
    let l = doc.root();
    set_layout_horz_offset(&mut doc, l, 0.25).unwrap();
    assert_eq!(
        xml(&doc, l),
        r#"<c:layout><c:manualLayout><c:xMode/><c:x val="0.25"/></c:manualLayout></c:layout>"#
    );
    assert_eq!(layout_horz_offset(&doc, l).unwrap(), 0.25);
    set_layout_horz_offset(&mut doc, l, -0.0).unwrap();
    assert_eq!(xml(&doc, l), "<c:layout/>");
    set_layout_horz_offset(&mut doc, l, 0.0).unwrap();
    assert_eq!(xml(&doc, l), "<c:layout/>");
}

#[test]
fn manual_layout_offset_writes_mode_then_value() {
    let mut doc = parse("<c:manualLayout NS/>");
    let m = doc.root();
    set_manual_layout_horz_offset(&mut doc, m, 2.0).unwrap();
    assert_eq!(
        xml(&doc, m),
        r#"<c:manualLayout><c:xMode/><c:x val="2.0"/></c:manualLayout>"#
    );
    assert_eq!(manual_layout_horz_offset(&doc, m).unwrap(), 2.0);
}

// chart.py:196-213: the tuple of sixteen tags, alphabetical.
#[test]
fn the_sixteen_plot_tags_are_upstreams_and_sorted() {
    let mut sorted = PLOT_TAGS;
    sorted.sort();
    assert_eq!(sorted, PLOT_TAGS);
    assert_eq!(PLOT_TAGS.len(), 16);
}

#[test]
fn equal_orders_keep_document_order() {
    let doc = parse(
        r#"<c:barChart NS><c:ser><c:idx val="5"/><c:order val="2"/></c:ser><c:ser><c:idx val="6"/><c:order val="2"/></c:ser><c:ser><c:idx val="7"/><c:order val="1"/></c:ser></c:barChart>"#,
    );
    let idx: Vec<String> = x_chart_sers(&doc, doc.root())
        .unwrap()
        .into_iter()
        .map(|s| {
            let i = ct_series_composite::idx(&doc, s).unwrap();
            attr_int(&doc, i, "val").unwrap().digits_unchecked()
        })
        .collect();
    assert_eq!(idx, ["7", "5", "6"]);
}

#[test]
fn an_empty_plot_area_has_no_last_series_and_counts_from_zero() {
    let doc = parse("<c:plotArea NS><c:layout/></c:plotArea>");
    let pa = doc.root();
    assert_eq!(
        plot_area_next_idx(&doc, pa).unwrap().digits_unchecked(),
        "0"
    );
    assert_eq!(
        plot_area_next_order(&doc, pa).unwrap().digits_unchecked(),
        "0"
    );
    match plot_area_last_ser(&doc, pa) {
        Err(Error::Index(m)) => assert_eq!(m, "tuple index out of range"),
        other => panic!("{other:?}"),
    }
}

#[test]
fn new_chart_text_is_the_f_string_around_the_id() {
    let xml = new_chart_xml("rId1");
    assert!(xml.starts_with("<c:chart xmlns:c="));
    assert!(xml.ends_with(" r:id=\"rId1\"/>"));
    assert!(Document::parse(new_chart_xml("a\"b").as_bytes()).is_err());
}
