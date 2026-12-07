//! `pptx/oxml/chart/series.py`. A data point's index reaches the lookups as the text Python's
//! `"%d" % idx` makes of it and, where it is written, through a closure that sets `c:idx/@val`:
//! the Python entry passes the value as it came, the typed functions a `u32`.

use super::lexical::{Lexical, NumKind};
use super::oxml_chart::{int_text, xpath_nodes, xpath_strings};
use super::oxml_datalabel as dl;
use super::oxml_dispatch::set_u32;
use crate::error::Result;
use crate::oxml::schema_generated::{ct_dpt, ct_series_composite, ct_str_val_num_val_composite};
use crate::py::PyInt;
use crate::xml::{Document, NodeId, QName};

/// `CT_AxDataSource.lvls`: the `c:lvl` descendants in document order.
pub fn ax_data_source_lvls(doc: &Document, cat: NodeId) -> Result<Vec<NodeId>> {
    xpath_nodes(doc, cat, ".//c:lvl")
}

/// `CT_DPt.new_dPt()`: a loose `c:dPt` holding an empty `c:idx`.
pub fn new_d_pt(doc: &mut Document) -> Result<NodeId> {
    let d_pt = doc.create(QName::from_prefixed("c:dPt")?);
    let idx = doc.create(QName::from_prefixed("c:idx")?);
    doc.append(d_pt, idx)?;
    Ok(d_pt)
}

/// `CT_NumDataSource.ptCount_val`: the first `c:ptCount/@val` below, 0 without one.
pub fn num_data_source_pt_count_val(doc: &Document, src: NodeId) -> Result<PyInt> {
    first_count(doc, src, ".//c:ptCount/@val")
}

fn first_count(doc: &Document, el: NodeId, expr: &str) -> Result<PyInt> {
    match xpath_strings(doc, el, expr)?.first() {
        None => Ok(PyInt::Small(0)),
        Some(text) => int_text(text),
    }
}

/// `CT_NumDataSource.pt_v(idx)`: the number text of the `c:pt` whose `idx` equals the number
/// `idx_text` (`"%d" % idx`) denotes, `None` without one.
pub fn num_data_source_pt_v_text(
    doc: &Document,
    src: NodeId,
    idx_text: &str,
) -> Result<Option<Lexical>> {
    match xpath_nodes(doc, src, &format!(".//c:pt[@idx={idx_text}]"))?.first() {
        None => Ok(None),
        Some(&pt) => pt_value(doc, pt).map(Some),
    }
}

/// `CT_NumDataSource.pt_v(idx)`.
pub fn num_data_source_pt_v(doc: &Document, src: NodeId, idx: u32) -> Result<Option<Lexical>> {
    num_data_source_pt_v_text(doc, src, &idx.to_string())
}

/// `CT_StrVal_NumVal_Composite.value`: the text of the required `c:v`, for `float()`.
pub fn pt_value(doc: &Document, pt: NodeId) -> Result<Lexical> {
    let v = ct_str_val_num_val_composite::v(doc, pt)?;
    Ok(Lexical::new(doc.text(v)?, NumKind::Float))
}

/// Which of a series' value sources `ser_pt_count_val` reads.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PtCount {
    Cat,
    XVal,
    YVal,
    BubbleSize,
}

/// `CT_SeriesComposite.cat_ptCount_val` and its three siblings: the first `c:ptCount/@val` under
/// the source, 0 without one.
pub fn ser_pt_count_val(doc: &Document, ser: NodeId, which: PtCount) -> Result<PyInt> {
    let expr = match which {
        PtCount::Cat => "./c:cat//c:ptCount/@val",
        PtCount::XVal => "./c:xVal//c:ptCount/@val",
        PtCount::YVal => "./c:yVal//c:ptCount/@val",
        PtCount::BubbleSize => "./c:bubbleSize//c:ptCount/@val",
    };
    first_count(doc, ser, expr)
}

/// `CT_SeriesComposite.get_dLbl`; `idx_text` is `"%d" % idx` and is only formed when there is a
/// `c:dLbls`.
pub fn ser_get_d_lbl_with(
    doc: &Document,
    ser: NodeId,
    idx_text: impl FnOnce() -> Result<String>,
) -> Result<Option<NodeId>> {
    match ct_series_composite::dLbls(doc, ser)? {
        None => Ok(None),
        Some(d) => dl::d_lbls_get_d_lbl_for_point_text(doc, d, &idx_text()?),
    }
}

/// `CT_SeriesComposite.get_dLbl(idx)`.
pub fn ser_get_d_lbl(doc: &Document, ser: NodeId, idx: u32) -> Result<Option<NodeId>> {
    ser_get_d_lbl_with(doc, ser, || Ok(idx.to_string()))
}

/// `CT_SeriesComposite.get_or_add_dLbl`: `c:dLbls` is added first, then the label.
pub fn ser_get_or_add_d_lbl_with(
    doc: &mut Document,
    ser: NodeId,
    idx_text: impl FnOnce() -> Result<String>,
    set_idx: impl FnOnce(&mut Document, NodeId) -> Result<PyInt>,
) -> Result<NodeId> {
    let d_lbls = ct_series_composite::get_or_add_dLbls(doc, ser)?;
    dl::d_lbls_get_or_add_d_lbl_for_point_with(doc, d_lbls, &idx_text()?, set_idx)
}

/// `CT_SeriesComposite.get_or_add_dLbl(idx)`.
pub fn ser_get_or_add_d_lbl(doc: &mut Document, ser: NodeId, idx: u32) -> Result<NodeId> {
    ser_get_or_add_d_lbl_with(
        doc,
        ser,
        || Ok(idx.to_string()),
        |doc, e| {
            set_u32(doc, e, "val", idx)?;
            Ok(PyInt::Small(idx.into()))
        },
    )
}

/// `CT_SeriesComposite.get_or_add_dPt_for_point`: the `c:dPt` whose `c:idx/@val` is the text
/// `idx_text`; else one is added and `set_idx` writes its index, so a value upstream rejects
/// leaves the new `<c:dPt><c:idx/></c:dPt>` behind.
pub fn ser_get_or_add_d_pt_for_point_with(
    doc: &mut Document,
    ser: NodeId,
    idx_text: impl FnOnce() -> Result<String>,
    set_idx: impl FnOnce(&mut Document, NodeId) -> Result<()>,
) -> Result<NodeId> {
    let text = idx_text()?;
    let found = xpath_nodes(doc, ser, &format!("c:dPt[c:idx[@val=\"{text}\"]]"))?;
    if let Some(&d) = found.first() {
        return Ok(d);
    }
    let d_pt = ct_series_composite::_add_dPt(doc, ser, &[])?;
    let idx = ct_dpt::idx(doc, d_pt)?;
    set_idx(doc, idx)?;
    Ok(d_pt)
}

/// `CT_SeriesComposite.get_or_add_dPt_for_point(idx)`.
pub fn ser_get_or_add_d_pt_for_point(doc: &mut Document, ser: NodeId, idx: u32) -> Result<NodeId> {
    ser_get_or_add_d_pt_for_point_with(
        doc,
        ser,
        || Ok(idx.to_string()),
        |doc, e| set_u32(doc, e, "val", idx),
    )
}

/// `CT_SeriesComposite._new_dLbls`.
pub fn ser_new_d_lbls(doc: &mut Document) -> Result<NodeId> {
    dl::new_d_lbls(doc)
}

/// `CT_SeriesComposite._new_dPt`.
pub fn ser_new_d_pt(doc: &mut Document) -> Result<NodeId> {
    new_d_pt(doc)
}

#[cfg(test)]
mod tests;
