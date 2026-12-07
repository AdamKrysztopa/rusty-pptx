use super::*;
use crate::error::Error;
use crate::xml::Document;

// Expected values are pasted from python-pptx 1.0.2 probes (2026-11-22, elements parsed with
// `parse_xml` and driven through the members under test).
const A: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";

fn parse(xml: &str) -> Document {
    Document::parse(xml.as_bytes()).unwrap()
}

fn xml(doc: &Document, n: NodeId) -> String {
    let mut out = Vec::new();
    doc.serialize_node(n, &mut out).unwrap();
    String::from_utf8(out).unwrap()
}

fn run(doc: &mut Document, el: NodeId, member: &str, arg: Arg<'_>) -> Result<engine::Ret> {
    call(doc, el, member, arg)
}

#[test]
fn add_lum_adds_the_child_and_sets_its_val_in_percent_thousandths() {
    let mut doc = parse(&format!("<a:srgbClr {A} val=\"FF0000\"/>"));
    let root = doc.root();
    let lum = run(&mut doc, root, "add_lumMod", Arg::Value(&PyVal::Float(0.5)));
    let lum = engine::node(lum.unwrap()).unwrap();
    assert_eq!(xml(&doc, lum), format!("<a:lumMod {A} val=\"50000\"/>"));
    assert_eq!(
        xml(&doc, root),
        format!("<a:srgbClr {A} val=\"FF0000\"><a:lumMod val=\"50000\"/></a:srgbClr>")
    );
}

#[test]
fn add_lum_accepts_ints_bools_and_values_outside_zero_to_one() {
    for (value, expected) in [
        (PyVal::Float(1.5), "150000"),
        (PyVal::int(-3), "-300000"),
        (PyVal::Bool(true), "100000"),
    ] {
        let mut doc = parse(&format!("<a:srgbClr {A} val=\"FF0000\"/>"));
        let root = doc.root();
        run(&mut doc, root, "add_lumOff", Arg::Value(&value)).unwrap();
        assert_eq!(
            xml(&doc, root),
            format!("<a:srgbClr {A} val=\"FF0000\"><a:lumOff val=\"{expected}\"/></a:srgbClr>")
        );
    }
}

#[test]
fn add_lum_with_a_rejected_value_leaves_the_empty_child_behind() {
    let mut doc = parse(&format!("<a:srgbClr {A} val=\"FF0000\"/>"));
    let root = doc.root();
    let Err(Error::Type(msg)) = run(
        &mut doc,
        root,
        "add_lumOff",
        Arg::Value(&PyVal::Str("x".into())),
    ) else {
        panic!("expected TypeError");
    };
    assert_eq!(msg, "value must be a number, got <class 'str'>");
    assert_eq!(
        xml(&doc, root),
        format!("<a:srgbClr {A} val=\"FF0000\"><a:lumOff/></a:srgbClr>")
    );
}

#[test]
fn clear_lum_removes_both_luminance_children_and_returns_the_element() {
    let mut doc = parse(&format!(
        "<a:srgbClr {A} val=\"FF0000\"><a:lumMod val=\"1\"/><a:lumOff val=\"2\"/><a:alpha val=\"5\"/></a:srgbClr>"
    ));
    let root = doc.root();
    let got = engine::node(run(&mut doc, root, "clear_lum", Arg::None).unwrap()).unwrap();
    assert_eq!(got, root);
    assert_eq!(
        xml(&doc, root),
        format!("<a:srgbClr {A} val=\"FF0000\"><a:alpha val=\"5\"/></a:srgbClr>")
    );
}

const STOPS: &str = "<a:gs pos=\"0\"><a:schemeClr val=\"accent1\"><a:tint val=\"100000\"/><a:shade val=\"100000\"/><a:satMod val=\"130000\"/></a:schemeClr></a:gs><a:gs pos=\"100000\"><a:schemeClr val=\"accent1\"><a:tint val=\"50000\"/><a:shade val=\"100000\"/><a:satMod val=\"350000\"/></a:schemeClr></a:gs>";

#[test]
fn a_new_stop_list_holds_the_two_default_stops() {
    let mut doc = parse(&format!("<a:gradFill {A}/>"));
    let root = doc.root();
    let lst = engine::node(run(&mut doc, root, "get_or_add_gsLst", Arg::None).unwrap()).unwrap();
    assert_eq!(xml(&doc, lst), format!("<a:gsLst {A}>{STOPS}</a:gsLst>"));
    assert_eq!(
        xml(&doc, root),
        format!("<a:gradFill {A}><a:gsLst>{STOPS}</a:gsLst></a:gradFill>")
    );
}

#[test]
fn the_default_gradient_has_two_stops_and_a_linear_path() {
    let mut doc = parse(&format!("<p:bgPr {NSDECLS_AP}/>"));
    let root = doc.root();
    let fill =
        engine::node(run(&mut doc, root, "get_or_change_to_gradFill", Arg::None).unwrap()).unwrap();
    assert_eq!(
        xml(&doc, fill),
        format!(
            "<a:gradFill {NSDECLS_AP} rotWithShape=\"1\"><a:gsLst>{STOPS}</a:gsLst><a:lin scaled=\"0\"/></a:gradFill>"
        )
    );
}

#[test]
fn a_new_pattern_colour_holds_black_or_white() {
    let mut doc = parse(&format!("<a:pattFill {A}/>"));
    let root = doc.root();
    let bg = engine::node(run(&mut doc, root, "get_or_add_bgClr", Arg::None).unwrap()).unwrap();
    let fg = engine::node(run(&mut doc, root, "get_or_add_fgClr", Arg::None).unwrap()).unwrap();
    assert_eq!(
        xml(&doc, bg),
        format!("<a:bgClr {A}><a:srgbClr val=\"FFFFFF\"/></a:bgClr>")
    );
    assert_eq!(
        xml(&doc, fg),
        format!("<a:fgClr {A}><a:srgbClr val=\"000000\"/></a:fgClr>")
    );
    assert_eq!(
        xml(&doc, root),
        format!(
            "<a:pattFill {A}><a:fgClr><a:srgbClr val=\"000000\"/></a:fgClr><a:bgClr><a:srgbClr val=\"FFFFFF\"/></a:bgClr></a:pattFill>"
        )
    );
}

#[test]
fn add_no_fill_bg_pr_inserts_a_no_fill_background_properties() {
    let mut doc = parse(&format!("<p:bg {NSDECLS_AP}/>"));
    let root = doc.root();
    let bg_pr = engine::node(run(&mut doc, root, "add_noFill_bgPr", Arg::None).unwrap()).unwrap();
    assert_eq!(doc.name(bg_pr).unwrap().local().as_str(), "bgPr");
    let kids: Vec<_> = doc
        .children(bg_pr)
        .unwrap()
        .map(|c| doc.name(c).unwrap().local().as_str().to_owned())
        .collect();
    assert_eq!(kids, ["noFill", "effectLst"]);
    assert_eq!(doc.children(root).unwrap().count(), 1);
}
