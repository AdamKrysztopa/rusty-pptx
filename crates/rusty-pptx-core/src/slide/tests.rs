use super::*;
use crate::oxml::schema_generated::ct_slide_id;
use crate::py::PyInt;

const P: &str = "xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\"";

fn lst(ids: &[&str]) -> (Document, NodeId) {
    let body: String = ids
        .iter()
        .map(|i| format!("<p:sldId id=\"{i}\" r:id=\"rId1\"/>"))
        .collect();
    let doc = Document::parse(format!("<p:sldIdLst {P}>{body}</p:sldIdLst>").as_bytes()).unwrap();
    let root = doc.root();
    (doc, root)
}

// Probe 2026-11-21 (python-pptx 1.0.2, CT_SlideIdList._next_id over each id list below).
fn next(ids: &[&str]) -> Option<i128> {
    let (doc, root) = lst(ids);
    next_slide_id(&doc, root).unwrap()
}

#[test]
fn next_id_follows_the_maximum_and_starts_at_256() {
    assert_eq!(next(&[]), Some(256));
    assert_eq!(next(&["42"]), Some(256));
    assert_eq!(next(&["256"]), Some(257));
    assert_eq!(next(&["256", "712"]), Some(713));
    assert_eq!(next(&["280", "257"]), Some(281));
}

#[test]
fn next_id_searches_from_the_bottom_when_the_maximum_is_used() {
    assert_eq!(next(&["2147483646"]), Some(2147483647));
    assert_eq!(next(&["2147483647"]), Some(256));
    assert_eq!(next(&["2147483648"]), Some(256));
    assert_eq!(next(&["256", "2147483647"]), Some(257));
    assert_eq!(next(&["256", "2147483647", "257"]), Some(258));
    assert_eq!(next(&["245", "2147483647", "256"]), Some(257));
}

#[test]
fn next_id_is_exhausted_when_the_valid_ids_run_without_a_gap() {
    assert_eq!(next(&["256", "257", "2147483648"]), None);
}

#[test]
fn a_non_integer_id_is_the_value_error_int_raises() {
    let (doc, root) = lst(&["x"]);
    let Err(Error::Value(msg)) = next_slide_id(&doc, root) else {
        panic!("expected ValueError");
    };
    assert_eq!(msg, "invalid literal for int() with base 10: 'x'");
}

#[test]
fn add_sld_id_appends_a_child_with_the_next_id_and_the_given_rid() {
    let (mut doc, root) = lst(&["300"]);
    let n = add_sld_id(&mut doc, root, 301, "rId9").unwrap();
    assert_eq!(ct_slide_id::id(&doc, n).unwrap().str().unwrap(), "301");
    assert_eq!(ct_slide_id::rId(&doc, n).unwrap().str().unwrap(), "rId9");
    assert_eq!(ct_slide_id_list::sldId_lst(&doc, root).unwrap().len(), 2);
}

// Probe 2026-11-21: repr(CT_Slide._sld_xml()) on python-pptx 1.0.2, src/pptx/oxml/slide.py:234.
#[test]
fn the_new_slide_xml_has_the_three_namespaces_in_upstream_order() {
    let xml = sld_xml();
    assert!(xml.starts_with("<p:sld xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">\n  <p:cSld>"));
    assert!(xml.ends_with("</p:sld>"));
    assert!(Document::parse(xml.as_bytes()).is_ok());
}

fn slide() -> Document {
    Document::parse(sld_xml().as_bytes()).unwrap()
}

fn text(doc: &Document, n: NodeId) -> String {
    let mut out = Vec::new();
    doc.serialize_node(n, &mut out).unwrap();
    String::from_utf8(out).unwrap()
}

// Probe 2026-11-21: python-pptx 1.0.2, _next_shape_id for a shape id of 2**127 - 1 gave 2**127.
#[test]
fn a_successor_carries_past_the_i128_range() {
    let top = PyInt::Small(i128::MAX);
    assert_eq!(
        pyint_succ(&top),
        PyInt::Big("170141183460469231731687303715884105728".to_owned())
    );
    assert_eq!(
        pyint_succ(&PyInt::Big(
            "999999999999999999999999999999999999999".to_owned()
        )),
        PyInt::Big("1000000000000000000000000000000000000000".to_owned())
    );
    assert_eq!(pyint_succ(&PyInt::Small(-1)), PyInt::Small(0));
}

#[test]
fn big_integers_order_numerically() {
    use std::cmp::Ordering::{Equal, Greater, Less};
    let big = |s: &str| PyInt::Big(s.to_owned());
    let (a, b) = (
        big("200000000000000000000000000000000000000"),
        big("300000000000000000000000000000000000000"),
    );
    assert_eq!(pyint_cmp(&a, &b), Less);
    assert_eq!(pyint_cmp(&b, &a), Greater);
    assert_eq!(pyint_cmp(&a, &a), Equal);
    assert_eq!(pyint_cmp(&PyInt::Small(i128::MAX), &a), Less);
    assert_eq!(
        pyint_cmp(
            &big("-300000000000000000000000000000000000000"),
            &PyInt::Small(0)
        ),
        Less
    );
}

// Probe 2026-11-21: sld-slides.pptx slide 1 after get_or_add_childTnLst(): _next_cTn_id 2, and
// after two add_video calls 4; _childTnLst_timing_xml is src/pptx/oxml/slide.py:219.
#[test]
fn the_timing_tree_is_added_once_and_found_again() {
    let mut doc = slide();
    let root = doc.root();
    assert!(child_tn_lst(&doc, root).unwrap().is_none());
    let first = get_or_add_child_tn_lst(&mut doc, root).unwrap();
    assert_eq!(child_tn_lst(&doc, root).unwrap(), Some(first));
    assert_eq!(get_or_add_child_tn_lst(&mut doc, root).unwrap(), first);
    assert_eq!(next_c_tn_id(&doc).unwrap(), PyInt::Small(2));
    let replaced = add_child_tn_lst(&mut doc, root).unwrap();
    assert_ne!(replaced, first);
}

#[test]
fn a_slide_without_timing_has_no_time_node_ids() {
    let doc = slide();
    let Err(Error::Value(msg)) = next_c_tn_id(&doc) else {
        panic!("expected ValueError");
    };
    assert_eq!(msg, "max() iterable argument is empty");
}

// Probe 2026-11-21: p:cSld after get_or_add_bgPr() on a slide with no background starts
// <p:bg><p:bgPr><a:noFill/><a:effectLst/></p:bgPr></p:bg><p:spTree> (compact here).
#[test]
fn the_background_properties_are_added_before_the_shape_tree() {
    let mut doc = slide();
    let root = doc.root();
    let c_sld = c_sld(&doc, root).unwrap();
    assert!(slide_bg(&doc, root).unwrap().is_none());
    let pr = get_or_add_bg_pr(&mut doc, c_sld).unwrap();
    assert_eq!(get_or_add_bg_pr(&mut doc, c_sld).unwrap(), pr);
    let xml = text(&doc, c_sld);
    assert!(
        xml.contains("><p:bg><p:bgPr><a:noFill/><a:effectLst/></p:bgPr></p:bg><p:spTree>"),
        "{xml}"
    );
    assert!(slide_bg(&doc, root).unwrap().is_some());
}

// Probe 2026-11-22: lxml's iterchildren takes the next sibling when it returns a node, so a node
// removed after it was taken is still the next one and has no sibling of its own.
#[test]
fn a_placeholder_step_names_the_next_element_before_the_node_is_judged() {
    let doc = Document::parse(
        format!("<p:spTree {P}><p:sp><p:nvSpPr><p:nvPr><p:ph/></p:nvPr></p:nvSpPr></p:sp><p:sp/><p:pic/></p:spTree>").as_bytes(),
    )
    .unwrap();
    let root = doc.root();
    let first = first_element_child(&doc, root).unwrap().unwrap();
    let (member, next) = placeholder_step(&doc, first).unwrap();
    assert!(member);
    let second = next.unwrap();
    let (member, next) = placeholder_step(&doc, second).unwrap();
    assert!(!member);
    let third = next.unwrap();
    assert_eq!(placeholder_step(&doc, third).unwrap(), (false, None));
}
