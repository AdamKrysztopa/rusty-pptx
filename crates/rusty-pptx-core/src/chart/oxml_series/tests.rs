//! Expected values are pasted from python-pptx 1.0.2 probes (plan T26c §2).

use super::*;
use crate::chart::oxml_dispatch::golden;

#[test]
fn golden() {
    golden::run("series");
}

fn parse(xml: &str) -> Document {
    let ns = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";
    Document::parse(xml.replace("NS", ns).as_bytes()).unwrap()
}

fn xml(doc: &Document, n: NodeId) -> String {
    crate::chart::oxml_dispatch::golden::tostring(doc, n)
        .replace(
            " xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"",
            "",
        )
        .replace(
            " xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"",
            "",
        )
}

#[test]
fn d_pt_is_added_once_per_index_and_in_schema_position() {
    let doc = parse(r#"<c:ser NS><c:idx val="0"/><c:order val="0"/><c:cat/><c:val/></c:ser>"#);
    let ser = doc.root();
    let mut doc = doc;
    let a = ser_get_or_add_d_pt_for_point(&mut doc, ser, 2).unwrap();
    let b = ser_get_or_add_d_pt_for_point(&mut doc, ser, 2).unwrap();
    assert_eq!(a, b);
    assert_eq!(
        xml(&doc, ser),
        r#"<c:ser><c:idx val="0"/><c:order val="0"/><c:dPt><c:idx val="2"/></c:dPt><c:cat/><c:val/></c:ser>"#
    );
}

#[test]
fn d_lbl_is_added_in_a_new_d_lbls_and_the_second_call_finds_it() {
    let mut doc = parse(r#"<c:ser NS><c:idx val="0"/><c:order val="0"/></c:ser>"#);
    let ser = doc.root();
    assert_eq!(ser_get_d_lbl(&doc, ser, 5).unwrap(), None);
    let a = ser_get_or_add_d_lbl(&mut doc, ser, 5).unwrap();
    assert_eq!(ser_get_d_lbl(&doc, ser, 5).unwrap(), Some(a));
    assert_eq!(ser_get_or_add_d_lbl(&mut doc, ser, 5).unwrap(), a);
}

#[test]
fn pt_v_answers_the_text_of_the_point_and_none_for_a_gap() {
    let doc = parse(
        r#"<c:val NS><c:numRef><c:numCache><c:ptCount val="3"/><c:pt idx="0"><c:v>4</c:v></c:pt><c:pt idx="2"><c:v>6</c:v></c:pt></c:numCache></c:numRef></c:val>"#,
    );
    let v = |i| num_data_source_pt_v(&doc, doc.root(), i).unwrap();
    assert_eq!(v(0).unwrap().text.as_deref(), Some("4"));
    assert_eq!(v(1), None);
    assert_eq!(
        num_data_source_pt_count_val(&doc, doc.root())
            .unwrap()
            .digits_unchecked(),
        "3"
    );
}

#[test]
fn new_d_pt_is_a_dpt_with_an_empty_idx() {
    let mut doc = parse("<c:x NS/>");
    let n = new_d_pt(&mut doc).unwrap();
    assert_eq!(xml(&doc, n), "<c:dPt><c:idx/></c:dPt>");
}

#[test]
fn a_pt_without_v_is_an_invalid_xml_error() {
    let doc = parse(r#"<c:pt NS idx="0"/>"#);
    let e = pt_value(&doc, doc.root()).unwrap_err();
    assert_eq!(
        e.to_string(),
        "required ``<c:v>`` child element not present"
    );
}
