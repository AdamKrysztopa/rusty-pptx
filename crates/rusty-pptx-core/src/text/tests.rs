use super::*;
use crate::oxml::engine;
use crate::xml::Document;

// Expected values come from python-pptx 1.0.2 probes (2026-11-22, elements parsed with `parse_xml`
// and driven through the members under test); the scenarios in tests/oracle/scenarios/test_oxml_text.py
// compare the same members with python-pptx over many more inputs.
const NS: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\"";

fn parse(xml: &str) -> Document {
    Document::parse(xml.as_bytes()).unwrap()
}

fn xml(doc: &Document, n: NodeId) -> String {
    let mut out = Vec::new();
    doc.serialize_node(n, &mut out).unwrap();
    String::from_utf8(out).unwrap()
}

fn paragraph(inner: &str) -> (Document, NodeId) {
    let doc = parse(&format!("<a:p {NS}>{inner}</a:p>"));
    let root = doc.root();
    (doc, root)
}

fn body(inner: &str) -> (Document, NodeId) {
    let doc = parse(&format!("<p:txBody {NS}><a:bodyPr/>{inner}</p:txBody>"));
    let root = doc.root();
    (doc, root)
}

fn s(text: &str) -> PyVal {
    PyVal::Str(text.to_owned())
}

#[test]
fn escape_ctrl_chars_escapes_every_control_character_but_tab_and_line_feed() {
    assert_eq!(escape_ctrl_chars("a\x07b"), "a_x0007_b");
    assert_eq!(escape_ctrl_chars("\x0b\x0c\x1f"), "_x000B__x000C__x001F_");
    assert_eq!(escape_ctrl_chars("\x00\x08"), "_x0000__x0008_");
    assert_eq!(escape_ctrl_chars("tab\tand\nline"), "tab\tand\nline");
    assert_eq!(
        escape_ctrl_chars("\x7f _x0041_ \u{1F600}"),
        "\x7f _x0041_ \u{1F600}"
    );
}

#[test]
fn escape_value_takes_only_a_str() {
    assert_eq!(escape_value(&s("\x07")).unwrap(), "_x0007_");
    let Err(Error::Type(msg)) = escape_value(&PyVal::int(5)) else {
        panic!("an int is no text");
    };
    assert_eq!(msg, "expected string or bytes-like object, got 'int'");
    let Err(Error::Type(msg)) = escape_value(&PyVal::None) else {
        panic!("None is no text");
    };
    assert_eq!(msg, "expected string or bytes-like object, got 'NoneType'");
}

#[test]
fn run_text_is_the_text_of_the_required_t_child_or_empty() {
    let doc = parse(&format!("<a:r {NS}><a:t>x</a:t></a:r>"));
    assert_eq!(run_text(&doc, doc.root()).unwrap(), "x");
    let doc = parse(&format!("<a:r {NS}><a:t/></a:r>"));
    assert_eq!(run_text(&doc, doc.root()).unwrap(), "");
    let doc = parse(&format!("<a:r {NS}><a:t> </a:t></a:r>"));
    assert_eq!(run_text(&doc, doc.root()).unwrap(), " ");
    let doc = parse(&format!("<a:r {NS}/>"));
    let Err(Error::InvalidXml(msg)) = run_text(&doc, doc.root()) else {
        panic!("a run without a:t is invalid");
    };
    assert_eq!(msg, "required ``<a:t>`` child element not present");
}

#[test]
fn set_run_text_escapes_and_keeps_the_t_child() {
    let mut doc = parse(&format!("<a:r {NS}><a:rPr/><a:t>old</a:t></a:r>"));
    let r = doc.root();
    set_run_text(&mut doc, r, &s("a\x07\x0bb\n")).unwrap();
    assert_eq!(run_text(&doc, r).unwrap(), "a_x0007__x000B_b\n");
    set_run_text(&mut doc, r, &s("")).unwrap();
    assert_eq!(run_text(&doc, r).unwrap(), "");
}

#[test]
fn set_run_text_rejects_a_value_before_it_looks_for_the_t_child() {
    let mut doc = parse(&format!("<a:r {NS}/>"));
    let r = doc.root();
    let Err(Error::Type(_)) = set_run_text(&mut doc, r, &PyVal::None) else {
        panic!("None is no text");
    };
    let Err(Error::InvalidXml(_)) = set_run_text(&mut doc, r, &s("x")) else {
        panic!("a run without a:t has nowhere to put text");
    };
}

#[test]
fn set_run_text_drops_the_old_text_when_the_new_value_is_not_xml() {
    let mut doc = parse(&format!("<a:r {NS}><a:t>old</a:t></a:r>"));
    let r = doc.root();
    assert!(set_run_text(&mut doc, r, &s("\u{fffe}")).is_err());
    assert_eq!(run_text(&doc, r).unwrap(), "");
}

#[test]
fn paragraph_text_joins_runs_line_breaks_and_fields() {
    let (doc, p) = paragraph(
        "<a:pPr/><a:r><a:t>a</a:t></a:r><a:br/><a:fld><a:t>7</a:t></a:fld><a:r><a:t/></a:r><a:endParaRPr/>",
    );
    assert_eq!(paragraph_text(&doc, p).unwrap(), "a\u{b}7");
    assert_eq!(content_children(&doc, p).unwrap().len(), 4);
}

#[test]
fn paragraph_text_of_a_field_without_t_is_empty_and_of_a_run_without_t_is_an_error() {
    let (doc, p) = paragraph("<a:fld/>");
    assert_eq!(paragraph_text(&doc, p).unwrap(), "");
    let (doc, p) = paragraph("<a:r/>");
    assert!(matches!(paragraph_text(&doc, p), Err(Error::InvalidXml(_))));
}

#[test]
fn content_children_skips_comments_and_unknown_elements() {
    let (doc, p) = paragraph("<!--c--><a:r><a:t>a</a:t></a:r><a:unknown/><a:endParaRPr/>");
    assert_eq!(content_children(&doc, p).unwrap().len(), 1);
}

#[test]
fn append_text_makes_a_run_per_piece_and_a_break_between_pieces() {
    let (mut doc, p) = paragraph("");
    append_text(&mut doc, p, "a\nb\u{b}c").unwrap();
    assert_eq!(
        xml(&doc, p),
        format!(
            "<a:p {NS}><a:r><a:t>a</a:t></a:r><a:br/><a:r><a:t>b</a:t></a:r><a:br/><a:r><a:t>c</a:t></a:r></a:p>"
        )
    );
}

#[test]
fn append_text_adds_no_run_for_an_empty_piece() {
    let (mut doc, p) = paragraph("");
    append_text(&mut doc, p, "\n\n").unwrap();
    assert_eq!(xml(&doc, p), format!("<a:p {NS}><a:br/><a:br/></a:p>"));
    let (mut doc, p) = paragraph("");
    append_text(&mut doc, p, "").unwrap();
    assert_eq!(xml(&doc, p), format!("<a:p {NS}/>"));
}

#[test]
fn append_text_escapes_control_characters_in_each_run() {
    let (mut doc, p) = paragraph("");
    append_text(&mut doc, p, "a\x07").unwrap();
    assert_eq!(
        xml(&doc, p),
        format!("<a:p {NS}><a:r><a:t>a_x0007_</a:t></a:r></a:p>")
    );
}

#[test]
fn append_text_leaves_the_empty_run_behind_when_a_piece_is_not_xml() {
    let (mut doc, p) = paragraph("");
    assert!(append_text(&mut doc, p, "a\u{fffe}").is_err());
    assert_eq!(xml(&doc, p), format!("<a:p {NS}><a:r><a:t/></a:r></a:p>"));
}

#[test]
fn set_frame_text_replaces_the_paragraphs_and_keeps_the_rest() {
    let (mut doc, b) = body("<a:lstStyle/><a:p><a:r><a:t>old</a:t></a:r></a:p><a:p/>");
    set_frame_text(&mut doc, b, "a\nb\u{b}c").unwrap();
    assert_eq!(frame_text(&doc, b).unwrap(), "a\nb\u{b}c");
    assert!(xml(&doc, b).contains("<a:lstStyle/>"));
    assert_eq!(nodes(&doc, b, "p_lst").unwrap().len(), 2);
}

#[test]
fn clear_content_removes_only_the_paragraphs_and_unclear_adds_one_back() {
    let (mut doc, b) = body("<a:lstStyle/><a:p/><a:p/>");
    clear_content(&mut doc, b).unwrap();
    assert_eq!(
        xml(&doc, b),
        format!("<p:txBody {NS}><a:bodyPr/><a:lstStyle/></p:txBody>")
    );
    unclear_content(&mut doc, b).unwrap();
    unclear_content(&mut doc, b).unwrap();
    assert_eq!(nodes(&doc, b, "p_lst").unwrap().len(), 1);
}

#[test]
fn def_rpr_adds_the_p_pr_and_the_def_rpr_of_the_first_paragraph() {
    let (mut doc, b) = body("<a:p/><a:p/>");
    let d = def_rpr(&mut doc, b).unwrap();
    assert_eq!(xml(&doc, d), format!("<a:defRPr {NS}/>"));
    assert!(xml(&doc, b).contains("<a:p><a:pPr><a:defRPr/></a:pPr></a:p><a:p/>"));
    let again = def_rpr(&mut doc, b).unwrap();
    assert_eq!(again, d);
}

#[test]
fn def_rpr_of_a_body_without_paragraphs_is_an_index_error() {
    let (mut doc, b) = body("");
    let Err(Error::Index(msg)) = def_rpr(&mut doc, b) else {
        panic!("no first paragraph");
    };
    assert_eq!(msg, "list index out of range");
}

#[test]
fn is_empty_is_true_for_one_paragraph_without_text() {
    let (doc, b) = body("<a:p/>");
    assert!(is_empty(&doc, b).unwrap());
    let (doc, b) = body("<a:p><a:r><a:t>x</a:t></a:r></a:p>");
    assert!(!is_empty(&doc, b).unwrap());
    let (doc, b) = body("<a:p/><a:p/>");
    assert!(!is_empty(&doc, b).unwrap());
    let (doc, b) = body("<a:p><a:br/></a:p>");
    assert!(!is_empty(&doc, b).unwrap());
}

#[test]
fn is_empty_of_a_body_without_paragraphs_is_invalid_xml() {
    let (doc, b) = body("");
    let Err(Error::InvalidXml(msg)) = is_empty(&doc, b) else {
        panic!("a body needs a paragraph");
    };
    assert_eq!(msg, "p:txBody must have at least one a:p");
}

#[test]
fn line_spacing_reads_points_first_then_lines() {
    let doc = parse(&format!(
        "<a:pPr {NS}><a:lnSpc><a:spcPct val=\"150000\"/></a:lnSpc></a:pPr>"
    ));
    assert!(matches!(line_spacing(&doc, doc.root()).unwrap(), PyVal::Float(f) if f == 1.5));
    let doc = parse(&format!(
        "<a:pPr {NS}><a:lnSpc><a:spcPct val=\"100000\"/><a:spcPts val=\"900\"/></a:lnSpc></a:pPr>"
    ));
    assert!(matches!(
        line_spacing(&doc, doc.root()).unwrap(),
        PyVal::Length { .. }
    ));
    let doc = parse(&format!("<a:pPr {NS}/>"));
    assert!(matches!(
        line_spacing(&doc, doc.root()).unwrap(),
        PyVal::None
    ));
}

#[test]
fn line_spacing_without_either_child_is_an_attribute_error_on_none() {
    let doc = parse(&format!("<a:pPr {NS}><a:lnSpc/></a:pPr>"));
    let Err(Error::Attribute(msg)) = line_spacing(&doc, doc.root()) else {
        panic!("a:lnSpc without a child");
    };
    assert_eq!(msg, "'NoneType' object has no attribute 'val'");
}

#[test]
fn space_before_and_after_read_only_the_points_form() {
    let doc = parse(&format!(
        "<a:pPr {NS}><a:spcBef><a:spcPts val=\"600\"/></a:spcBef><a:spcAft><a:spcPct val=\"1000\"/></a:spcAft></a:pPr>"
    ));
    assert!(matches!(
        space(&doc, doc.root(), "space_before").unwrap(),
        PyVal::Length { .. }
    ));
    assert!(matches!(
        space(&doc, doc.root(), "space_after").unwrap(),
        PyVal::None
    ));
}

#[test]
fn set_space_replaces_the_spacing_element_in_sequence() {
    let mut doc = parse(&format!("<a:pPr {NS}><a:buNone/></a:pPr>"));
    let pr = doc.root();
    set_space(&mut doc, pr, "space_after", &PyVal::int(76200)).unwrap();
    set_space(&mut doc, pr, "space_before", &PyVal::int(12700)).unwrap();
    assert_eq!(
        xml(&doc, pr),
        format!(
            "<a:pPr {NS}><a:spcBef><a:spcPts val=\"100\"/></a:spcBef><a:spcAft><a:spcPts val=\"600\"/></a:spcAft><a:buNone/></a:pPr>"
        )
    );
    set_space(&mut doc, pr, "space_after", &PyVal::None).unwrap();
    assert!(!xml(&doc, pr).contains("spcAft"));
}

#[test]
fn set_spc_pts_and_pct_drop_the_other_form() {
    let mut doc = parse(&format!(
        "<a:lnSpc {NS}><a:spcPct val=\"1000\"/><a:spcPts val=\"900\"/></a:lnSpc>"
    ));
    let spacing = doc.root();
    set_spc_pct(&mut doc, spacing, &PyVal::Float(1.5)).unwrap();
    assert_eq!(
        xml(&doc, spacing),
        format!("<a:lnSpc {NS}><a:spcPct val=\"150000\"/></a:lnSpc>")
    );
    set_spc_pts(&mut doc, spacing, &PyVal::int(152400)).unwrap();
    assert_eq!(
        xml(&doc, spacing),
        format!("<a:lnSpc {NS}><a:spcPts val=\"1200\"/></a:lnSpc>")
    );
}

#[test]
fn set_spc_pts_with_a_rejected_value_leaves_the_empty_child_behind() {
    let mut doc = parse(&format!("<a:lnSpc {NS}><a:spcPct val=\"1000\"/></a:lnSpc>"));
    let spacing = doc.root();
    assert!(set_spc_pts(&mut doc, spacing, &s("x")).is_err());
    assert_eq!(
        xml(&doc, spacing),
        format!("<a:lnSpc {NS}><a:spcPts/></a:lnSpc>")
    );
}

// Probed on python-pptx 1.0.2: `CT_TextBody._a_txBody_tmpl()` and `parse_xml("<a:r %s><a:t/></a:r>" % nsdecls("a"))`
// serialized with `etree.tostring`; the same strings are compared in scn_oxml_text_body_members.
#[test]
fn the_templates_match_upstream_text() {
    assert_eq!(
        A_TXBODY_TMPL,
        "<a:txBody xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\">\n  <a:bodyPr/>\n  <a:p/>\n</a:txBody>\n"
    );
    assert!(tx_pr_xml().starts_with("<c:txPr xmlns:c="));
    let mut doc = parse(&format!("<a:p {NS}/>"));
    let r = new_r(&mut doc).unwrap();
    assert_eq!(
        xml(&doc, r),
        "<a:r xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"><a:t/></a:r>"
    );
    let _ = engine::class_of(&doc, r).unwrap();
}
