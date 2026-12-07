//! `pptx/oxml/chart/datalabel.py` and `legend.py`. A data point's index reaches the lookups as
//! the text Python's `"%d" % idx` makes of it and, where it is written, through a closure that
//! sets `c:idx/@val`: the Python entry passes the value as it came, the typed one a `u32`.

use super::oxml_chart::{layout_horz_offset, set_layout_horz_offset_with, xpath_nodes};
use super::oxml_dispatch::{set_f64, set_u32};
use super::oxml_templates_generated as tmpl;
use crate::error::Result;
use crate::oxml::schema_generated::{ct_dlbl, ct_dlbls, ct_legend, ct_tx};
use crate::py::PyInt;
use crate::shapes::detached;
use crate::xml::{Document, NodeId};

// ------------------------------------------------------------------------------------ CT_DLbl

/// `CT_DLbl.get_or_add_rich`: the `c:rich` of the label, its `c:tx` added and any `c:strRef` gone.
pub fn d_lbl_get_or_add_rich(doc: &mut Document, d_lbl: NodeId) -> Result<NodeId> {
    let tx = ct_dlbl::get_or_add_tx(doc, d_lbl)?;
    ct_tx::_remove_strRef(doc, tx)?;
    ct_tx::get_or_add_rich(doc, tx)
}

/// `CT_DLbl.get_or_add_tx_rich`: the `c:tx` holding the `c:rich`.
pub fn d_lbl_get_or_add_tx_rich(doc: &mut Document, d_lbl: NodeId) -> Result<NodeId> {
    let tx = ct_dlbl::get_or_add_tx(doc, d_lbl)?;
    ct_tx::_remove_strRef(doc, tx)?;
    ct_tx::get_or_add_rich(doc, tx)?;
    Ok(tx)
}

/// `CT_DLbl.idx_val`: the required `c:idx/@val`.
pub fn d_lbl_idx_val(doc: &Document, d_lbl: NodeId) -> Result<PyInt> {
    super::oxml_dispatch::attr_int(doc, ct_dlbl::idx(doc, d_lbl)?, "val")
}

/// `CT_DLbl.new_dLbl()`: the default subtree with `c:idx val="666"`.
pub fn new_d_lbl(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::NEW_DLBL)
}

/// `CT_DLbl.remove_tx_rich`: the `c:tx` that holds a `c:rich`, if any.
pub fn d_lbl_remove_tx_rich(doc: &mut Document, d_lbl: NodeId) -> Result<()> {
    if let Some(&tx) = xpath_nodes(doc, d_lbl, "c:tx[c:rich]")?.first() {
        doc.remove(tx)?;
    }
    Ok(())
}

/// `CT_DLbl._new_txPr`.
pub fn d_lbl_new_tx_pr(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::NEW_TX_PR)
}

// ----------------------------------------------------------------------------------- CT_DLbls

/// `CT_DLbls.defRPr`: `c:txPr/a:p/a:pPr/a:defRPr`, added with its ancestors.
pub fn d_lbls_def_r_pr(doc: &mut Document, d_lbls: NodeId) -> Result<NodeId> {
    let tx_pr = ct_dlbls::get_or_add_txPr(doc, d_lbls)?;
    crate::text::def_rpr(doc, tx_pr)
}

fn d_lbl_xpath(idx_text: &str) -> String {
    format!("c:dLbl[c:idx[@val=\"{idx_text}\"]]")
}

/// `CT_DLbls.get_dLbl_for_point`; `idx_text` is `"%d" % idx`.
pub fn d_lbls_get_d_lbl_for_point_text(
    doc: &Document,
    d_lbls: NodeId,
    idx_text: &str,
) -> Result<Option<NodeId>> {
    Ok(xpath_nodes(doc, d_lbls, &d_lbl_xpath(idx_text))?
        .first()
        .copied())
}

/// `CT_DLbls.get_dLbl_for_point(idx)`.
pub fn d_lbls_get_d_lbl_for_point(
    doc: &Document,
    d_lbls: NodeId,
    idx: u32,
) -> Result<Option<NodeId>> {
    d_lbls_get_d_lbl_for_point_text(doc, d_lbls, &idx.to_string())
}

/// `CT_DLbls._insert_dLbl_in_sequence(idx)`.
pub fn d_lbls_insert_d_lbl_in_sequence(
    doc: &mut Document,
    d_lbls: NodeId,
    idx: u32,
) -> Result<NodeId> {
    d_lbls_insert_d_lbl_in_sequence_with(doc, d_lbls, |doc, e| {
        set_u32(doc, e, "val", idx)?;
        Ok(PyInt::Small(idx.into()))
    })
}

/// `CT_DLbls._insert_dLbl_in_sequence`: a new `c:dLbl` whose `c:idx/@val` `set_idx` writes
/// (and answers as an int), put before the first `c:dLbl` with a larger index, else after the
/// last, else first in the element. What is already there is not sorted.
pub(crate) fn d_lbls_insert_d_lbl_in_sequence_with(
    doc: &mut Document,
    d_lbls: NodeId,
    set_idx: impl FnOnce(&mut Document, NodeId) -> Result<PyInt>,
) -> Result<NodeId> {
    let new = d_lbls_new_d_lbl(doc)?;
    let idx_el = ct_dlbl::idx(doc, new)?;
    let idx = set_idx(doc, idx_el)?;
    let mut last = None;
    for d in ct_dlbls::dLbl_lst(doc, d_lbls)? {
        last = Some(d);
        if super::oxml_chart::py_cmp(&d_lbl_idx_val(doc, d)?, &idx) == std::cmp::Ordering::Greater {
            doc.add_prev(d, new)?;
            return Ok(new);
        }
    }
    match last {
        Some(d) => doc.add_next(d, new)?,
        None => doc.insert(d_lbls, 0, new)?,
    }
    Ok(new)
}

/// `CT_DLbls.get_or_add_dLbl_for_point`: the match for `idx_text`, else a new one by `set_idx`.
pub fn d_lbls_get_or_add_d_lbl_for_point_with(
    doc: &mut Document,
    d_lbls: NodeId,
    idx_text: &str,
    set_idx: impl FnOnce(&mut Document, NodeId) -> Result<PyInt>,
) -> Result<NodeId> {
    if let Some(d) = d_lbls_get_d_lbl_for_point_text(doc, d_lbls, idx_text)? {
        return Ok(d);
    }
    d_lbls_insert_d_lbl_in_sequence_with(doc, d_lbls, set_idx)
}

/// `CT_DLbls.get_or_add_dLbl_for_point(idx)`.
pub fn d_lbls_get_or_add_d_lbl_for_point(
    doc: &mut Document,
    d_lbls: NodeId,
    idx: u32,
) -> Result<NodeId> {
    d_lbls_get_or_add_d_lbl_for_point_with(doc, d_lbls, &idx.to_string(), |doc, e| {
        set_u32(doc, e, "val", idx)?;
        Ok(PyInt::Small(idx.into()))
    })
}

/// `CT_DLbls.new_dLbls()`.
pub fn new_d_lbls(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::NEW_DLBLS)
}

/// `CT_DLbls._new_dLbl`.
pub fn d_lbls_new_d_lbl(doc: &mut Document) -> Result<NodeId> {
    new_d_lbl(doc)
}

/// The five `CT_DLbls._new_show*` members; `which` is the element's local name
/// (`showCatName`, `showLegendKey`, `showPercent`, `showSerName`, `showVal`).
pub fn d_lbls_new_show(doc: &mut Document, which: &str) -> Result<NodeId> {
    let text = match which {
        "showCatName" => tmpl::NEW_SHOW_CAT_NAME,
        "showLegendKey" => tmpl::NEW_SHOW_LEGEND_KEY,
        "showPercent" => tmpl::NEW_SHOW_PERCENT,
        "showSerName" => tmpl::NEW_SHOW_SER_NAME,
        "showVal" => tmpl::NEW_SHOW_VAL,
        other => {
            return Err(crate::error::Error::Attribute(format!(
                "'CT_DLbls' object has no attribute '_new_{other}'"
            )));
        }
    };
    detached(doc, text)
}

/// `CT_DLbls._new_txPr`.
pub fn d_lbls_new_tx_pr(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::NEW_TX_PR)
}

// ------------------------------------------------------------------------------------ CT_Legend

/// `CT_Legend.defRPr`.
pub fn legend_def_r_pr(doc: &mut Document, legend: NodeId) -> Result<NodeId> {
    let tx_pr = ct_legend::get_or_add_txPr(doc, legend)?;
    crate::text::def_rpr(doc, tx_pr)
}

/// `CT_Legend.horz_offset`: 0.0 without a `c:layout`.
pub fn legend_horz_offset(doc: &Document, legend: NodeId) -> Result<f64> {
    match ct_legend::layout(doc, legend)? {
        None => Ok(0.0),
        Some(l) => layout_horz_offset(doc, l),
    }
}

/// `CT_Legend.horz_offset = offset` for a number: the `c:layout` is added first, then it decides.
pub fn set_legend_horz_offset(doc: &mut Document, legend: NodeId, offset: f64) -> Result<()> {
    set_legend_horz_offset_with(doc, legend, offset == 0.0, |d, x| {
        set_f64(d, x, "val", offset)
    })
}

/// [`set_legend_horz_offset`] with the zero test and the write of `c:x/@val` left to the caller.
pub(crate) fn set_legend_horz_offset_with(
    doc: &mut Document,
    legend: NodeId,
    is_zero: bool,
    set_x: impl FnOnce(&mut Document, NodeId) -> Result<()>,
) -> Result<()> {
    let layout = ct_legend::get_or_add_layout(doc, legend)?;
    set_layout_horz_offset_with(doc, layout, is_zero, set_x)
}

/// `CT_Legend._new_txPr`.
pub fn legend_new_tx_pr(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::NEW_TX_PR)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::chart::oxml_dispatch::golden;
    use crate::xml::QName;

    #[test]
    fn golden_datalabel() {
        golden::run("datalabel");
    }

    #[test]
    fn golden_legend() {
        golden::run("legend");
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

    fn idx_order(doc: &Document, d_lbls: NodeId) -> Vec<String> {
        ct_dlbls::dLbl_lst(doc, d_lbls)
            .unwrap()
            .into_iter()
            .map(|d| d_lbl_idx_val(doc, d).unwrap().digits_unchecked())
            .collect()
    }

    #[test]
    fn insertion_puts_a_label_before_the_first_larger_index_and_does_not_sort_the_rest() {
        let mut doc = parse(
            r#"<c:dLbls NS><c:dLbl><c:idx val="4"/></c:dLbl><c:dLbl><c:idx val="1"/></c:dLbl><c:showVal val="1"/></c:dLbls>"#,
        );
        let root = doc.root();
        d_lbls_insert_d_lbl_in_sequence(&mut doc, root, 3).unwrap();
        assert_eq!(idx_order(&doc, root), ["3", "4", "1"]);
    }

    #[test]
    fn insertion_into_an_empty_element_goes_first_and_after_the_last_otherwise() {
        let mut doc = parse(r#"<c:dLbls NS><c:txPr/><c:showVal val="1"/></c:dLbls>"#);
        let root = doc.root();
        d_lbls_get_or_add_d_lbl_for_point(&mut doc, root, 7).unwrap();
        let d_lbl = doc
            .first_child_named(root, &QName::from_prefixed("c:dLbl").unwrap())
            .unwrap()
            .unwrap();
        assert!(xml(&doc, d_lbl).starts_with("<c:dLbl><c:idx val=\"7\"/>"));
        let first = doc.child_at(root, 0).unwrap().unwrap();
        assert_eq!(d_lbl_idx_val(&doc, first).unwrap().digits_unchecked(), "7");
        d_lbls_get_or_add_d_lbl_for_point(&mut doc, root, 9).unwrap();
        assert_eq!(idx_order(&doc, root), ["7", "9"]);
        let again = d_lbls_get_or_add_d_lbl_for_point(&mut doc, root, 7).unwrap();
        assert_eq!(again, first);
    }

    #[test]
    fn rich_text_replaces_a_string_reference_and_is_removed_whole() {
        let mut doc = parse(r#"<c:dLbl NS><c:idx val="3"/><c:tx><c:strRef/></c:tx></c:dLbl>"#);
        let root = doc.root();
        let tx = d_lbl_get_or_add_tx_rich(&mut doc, root).unwrap();
        assert!(xml(&doc, tx).starts_with("<c:tx><c:rich>"));
        assert!(!xml(&doc, tx).contains("strRef"));
        d_lbl_remove_tx_rich(&mut doc, root).unwrap();
        assert_eq!(xml(&doc, root), r#"<c:dLbl><c:idx val="3"/></c:dLbl>"#);
        d_lbl_remove_tx_rich(&mut doc, root).unwrap();
    }

    #[test]
    fn the_five_show_templates_say_val_zero() {
        let mut doc = parse("<c:x NS/>");
        for w in [
            "showCatName",
            "showLegendKey",
            "showPercent",
            "showSerName",
            "showVal",
        ] {
            let n = d_lbls_new_show(&mut doc, w).unwrap();
            assert_eq!(xml(&doc, n), format!("<c:{w} val=\"0\"/>"));
        }
    }

    #[test]
    fn legend_offset_adds_a_layout_and_zero_leaves_it_empty() {
        let mut doc = parse(r#"<c:legend NS><c:legendPos val="r"/></c:legend>"#);
        let root = doc.root();
        set_legend_horz_offset(&mut doc, root, 0.2).unwrap();
        assert_eq!(legend_horz_offset(&doc, root).unwrap(), 0.2);
        set_legend_horz_offset(&mut doc, root, 0.0).unwrap();
        assert_eq!(
            xml(&doc, root),
            r#"<c:legend><c:legendPos val="r"/><c:layout/></c:legend>"#
        );
    }
}
