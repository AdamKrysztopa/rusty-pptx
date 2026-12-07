use super::*;
use crate::oxml::engine::{self, Ret};
use crate::oxml::schema_generated::BASEOXMLELEMENT;
use crate::py::PyInt;
use crate::xml::Document;

// Expected values are pasted from python-pptx 1.0.2 probes (2026-11-22, CT_Table.new_tbl and
// _Cell.merge / split over a 3x3 table whose cell i holds the text "c<i>").
const NS: &str = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";

fn tc_xml(i: usize) -> String {
    format!(
        "<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>c{i}</a:t></a:r></a:p></a:txBody><a:tcPr/></a:tc>"
    )
}

fn grid(rows: usize, cols: usize) -> String {
    let mut out = String::from("<a:tblPr firstRow=\"1\" bandRow=\"1\"/><a:tblGrid>");
    out.push_str(&"<a:gridCol w=\"10\"/>".repeat(cols));
    out.push_str("</a:tblGrid>");
    for r in 0..rows {
        out.push_str("<a:tr h=\"10\">");
        for c in 0..cols {
            out.push_str(&tc_xml(r * cols + c));
        }
        out.push_str("</a:tr>");
    }
    out
}

fn doc_of(rows: usize, cols: usize) -> Document {
    let xml = format!("<a:tbl {NS}>{}</a:tbl>", grid(rows, cols));
    Document::parse(xml.as_bytes()).unwrap()
}

fn nodes(doc: &Document, el: NodeId, member: &str) -> Vec<NodeId> {
    match engine::call_ref(doc, el, BASEOXMLELEMENT, member).unwrap() {
        Ret::Nodes(v) => v,
        other => panic!("{other:?}"),
    }
}

fn tcs(doc: &Document) -> Vec<NodeId> {
    nodes(doc, doc.root(), "tr_lst")
        .into_iter()
        .flat_map(|tr| nodes(doc, tr, "tc_lst"))
        .collect()
}

fn int(v: PyVal) -> i128 {
    match v {
        PyVal::Int(PyInt::Small(i)) => i,
        PyVal::Length {
            emu: PyInt::Small(i),
            ..
        } => i,
        other => panic!("{other:?}"),
    }
}

fn state(doc: &Document) -> Vec<(i128, i128, bool, bool)> {
    tcs(doc)
        .into_iter()
        .map(|tc| {
            let get = |m: &str| match engine::call_ref(doc, tc, BASEOXMLELEMENT, m).unwrap() {
                Ret::Val(v) => v,
                other => panic!("{other:?}"),
            };
            let b = |v: PyVal| matches!(v, PyVal::Bool(true));
            (
                int(get("rowSpan")),
                int(get("gridSpan")),
                b(get("hMerge")),
                b(get("vMerge")),
            )
        })
        .collect()
}

fn texts(doc: &Document) -> Vec<String> {
    tcs(doc)
        .into_iter()
        .map(|tc| tc_text(doc, tc).unwrap())
        .collect()
}

fn message(e: Error) -> String {
    match e {
        Error::Value(m) | Error::Type(m) | Error::Index(m) | Error::Attribute(m) => m,
        other => panic!("{other:?}"),
    }
}

#[test]
fn boolean_property_defaults_to_false_without_tbl_pr_and_reads_flags() {
    let doc = doc_of(1, 1);
    assert!(matches!(
        tbl_boolean(&doc, doc.root(), "firstRow").unwrap(),
        PyVal::Bool(true)
    ));
    assert!(matches!(
        tbl_boolean(&doc, doc.root(), "lastRow").unwrap(),
        PyVal::Bool(false)
    ));
    let bare = Document::parse(format!("<a:tbl {NS}><a:tblGrid/></a:tbl>").as_bytes()).unwrap();
    assert!(matches!(
        tbl_boolean(&bare, bare.root(), "firstRow").unwrap(),
        PyVal::Bool(false)
    ));
}

#[test]
fn boolean_property_setter_takes_what_equals_true_or_false_and_names_the_rest() {
    let mut doc = doc_of(1, 1);
    let root = doc.root();
    set_tbl_boolean(&mut doc, root, "lastRow", &PyVal::int(1)).unwrap();
    assert!(matches!(
        tbl_boolean(&doc, root, "lastRow").unwrap(),
        PyVal::Bool(true)
    ));
    let bad = set_tbl_boolean(&mut doc, root, "lastRow", &PyVal::Str("x".into())).unwrap_err();
    assert_eq!(
        message(bad),
        "assigned value must be either True or False, got x"
    );
    let one = PyVal::Tuple(vec![PyVal::int(1)]);
    let e = set_tbl_boolean(&mut doc, root, "lastRow", &one).unwrap_err();
    assert_eq!(
        message(e),
        "assigned value must be either True or False, got 1"
    );
    let two = PyVal::Tuple(vec![PyVal::int(1), PyVal::int(2)]);
    let e = set_tbl_boolean(&mut doc, root, "lastRow", &two).unwrap_err();
    assert_eq!(
        message(e),
        "not all arguments converted during string formatting"
    );
}

#[test]
fn margins_default_then_hold_the_assigned_value_and_none_clears_it() {
    let mut doc = doc_of(1, 1);
    let tc = tcs(&doc)[0];
    assert_eq!(int(tc_margin(&doc, tc, "marT", 45720).unwrap()), 45720);
    assert_eq!(int(tc_margin(&doc, tc, "marL", 91440).unwrap()), 91440);
    set_tc_margin(&mut doc, tc, "marT", &PyVal::int(5)).unwrap();
    assert_eq!(int(tc_margin(&doc, tc, "marT", 45720).unwrap()), 5);
    set_tc_margin(&mut doc, tc, "marT", &PyVal::None).unwrap();
    assert_eq!(int(tc_margin(&doc, tc, "marT", 45720).unwrap()), 45720);
    let e = set_tc_margin(&mut doc, tc, "marT", &PyVal::Float(5.5)).unwrap_err();
    assert_eq!(
        message(e),
        "value must be an integral type, got <class 'float'>"
    );
}

// Probe (python-pptx 1.0.2, 2026-11-22): d = CT_TableCell.new(); d.col_idx, d.row_idx, d.tbl.
#[test]
fn a_cell_outside_a_table_reports_what_upstream_reports() {
    let doc = Document::parse(format!("<a:tc {NS}/>").as_bytes()).unwrap();
    let tc = doc.root();
    assert_eq!(
        message(tc_col_idx(&doc, tc).unwrap_err()),
        "'NoneType' object has no attribute 'index'"
    );
    assert_eq!(
        message(tc_row_idx(&doc, tc).unwrap_err()),
        "'NoneType' object has no attribute 'row_idx'"
    );
    assert_eq!(
        message(tc_tbl(&doc, tc).unwrap_err()),
        "list index out of range"
    );
}

#[test]
fn merge_moves_the_text_to_the_origin_and_spans_the_range() {
    let mut doc = doc_of(3, 3);
    let all = tcs(&doc);
    merge(&mut doc, all[0], all[4]).unwrap();
    let s = |r, g, h, v| (r, g, h, v);
    assert_eq!(
        state(&doc),
        vec![
            s(2, 2, false, false),
            s(2, 1, true, false),
            s(1, 1, false, false),
            s(1, 2, false, true),
            s(1, 1, true, true),
            s(1, 1, false, false),
            s(1, 1, false, false),
            s(1, 1, false, false),
            s(1, 1, false, false),
        ]
    );
    assert_eq!(
        texts(&doc),
        ["c0\nc1\nc3\nc4", "", "c2", "", "", "c5", "c6", "c7", "c8"]
    );
    assert!(tc_is_merge_origin(&doc, all[0]).unwrap());
    assert!(!tc_is_merge_origin(&doc, all[1]).unwrap());
    assert!(tc_is_spanned(&doc, all[1]).unwrap());
    assert!(!tc_is_spanned(&doc, all[0]).unwrap());
}

#[test]
fn merge_takes_either_diagonal_in_either_order() {
    let mut doc = doc_of(3, 3);
    let all = tcs(&doc);
    merge(&mut doc, all[8], all[4]).unwrap();
    let got = state(&doc);
    assert_eq!(got[4], (2, 2, false, false));
    assert_eq!(got[5], (2, 1, true, false));
    assert_eq!(got[7], (1, 2, false, true));
    assert_eq!(got[8], (1, 1, true, true));
}

#[test]
fn split_restores_every_spanned_cell_but_not_the_moved_text() {
    let mut doc = doc_of(3, 3);
    let all = tcs(&doc);
    merge(&mut doc, all[0], all[4]).unwrap();
    split(&mut doc, all[0]).unwrap();
    assert!(state(&doc).iter().all(|s| *s == (1, 1, false, false)));
    assert_eq!(
        texts(&doc),
        ["c0\nc1\nc3\nc4", "", "c2", "", "", "c5", "c6", "c7", "c8"]
    );
    let e = split(&mut doc, all[0]).unwrap_err();
    assert_eq!(
        message(e),
        "not a merge-origin cell; only a merge-origin cell can be split"
    );
}

#[test]
fn merge_refuses_a_range_with_a_merged_cell_and_cells_of_two_tables() {
    let mut doc = doc_of(3, 3);
    let all = tcs(&doc);
    merge(&mut doc, all[4], all[8]).unwrap();
    let e = merge(&mut doc, all[0], all[4]).unwrap_err();
    assert_eq!(message(e), "range contains one or more merged cells");
    let two = format!(
        "<a:root {NS}><a:tbl>{}</a:tbl><a:tbl>{}</a:tbl></a:root>",
        grid(1, 1),
        grid(1, 1)
    );
    let mut doc = Document::parse(two.as_bytes()).unwrap();
    let tbls: Vec<_> = doc.children(doc.root()).unwrap().collect();
    let a = nodes(&doc, tbls[0], "tr_lst")[0];
    let b = nodes(&doc, tbls[1], "tr_lst")[0];
    let (tc_a, tc_b) = (nodes(&doc, a, "tc_lst")[0], nodes(&doc, b, "tc_lst")[0]);
    let e = merge(&mut doc, tc_a, tc_b).unwrap_err();
    assert_eq!(message(e), "other_cell from different table");
}

#[test]
fn merging_a_cell_with_itself_changes_nothing() {
    let mut doc = doc_of(2, 2);
    let all = tcs(&doc);
    merge(&mut doc, all[0], all[0]).unwrap();
    assert!(state(&doc).iter().all(|s| *s == (1, 1, false, false)));
}
