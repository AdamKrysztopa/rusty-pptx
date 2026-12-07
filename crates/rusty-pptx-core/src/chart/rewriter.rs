//! Chart XML rewriting for `replace_data` (`_BaseSeriesXmlRewriter` and its three subclasses,
//! `SeriesXmlRewriterFactory`, xmlwriter.py:56-76, 207-285, 1778-1840).
//!
//! The steps are upstream's, one function each, so a caller that must interleave them with its
//! own work (the binding runs user code between them) can; `replace_series_data` is the whole
//! of `replace_series_data(chartSpace)` for a Rust caller. A fragment is always parsed and
//! inserted, never spliced as text: that is what drops the redundant `xmlns:c` lxml drops.

use super::data::{ChartSource, Obj};
use super::oxml_chart::{
    plot_area_last_ser, plot_area_next_idx, plot_area_next_order, plot_area_sers,
    plot_area_x_charts, space_date_1904, space_plot_area, x_chart_sers,
};
use super::xmlwriter::series::{self, Flavor};
use crate::enums::{IntEnum, XlChartType};
use crate::error::{Error, Result};
use crate::oxml::engine;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{BASEOXMLELEMENT, ct_series_composite};
use crate::xml::{Document, NodeId, QName};

pub const CHART_NS: &str = "http://schemas.openxmlformats.org/drawingml/2006/chart";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RewriteKind {
    Category,
    Xy,
    Bubble,
}

impl RewriteKind {
    pub fn class_name(self) -> &'static str {
        match self {
            RewriteKind::Category => "_CategorySeriesXmlRewriter",
            RewriteKind::Xy => "_XySeriesXmlRewriter",
            RewriteKind::Bubble => "_BubbleSeriesXmlRewriter",
        }
    }

    /// The module-level series writer class `_rewrite_ser_data` constructs.
    pub fn writer_class_name(self) -> &'static str {
        match self {
            RewriteKind::Category => "_CategorySeriesXmlWriter",
            RewriteKind::Xy => "_XySeriesXmlWriter",
            RewriteKind::Bubble => "_BubbleSeriesXmlWriter",
        }
    }

    /// Whether the writer is given `date_1904`: only the category one is.
    pub fn writer_takes_date_1904(self) -> bool {
        self == RewriteKind::Category
    }
}

/// The dict of `SeriesXmlRewriterFactory` (xmlwriter.py:62-74) in its order: the chart types
/// that do not rewrite as category charts.
pub const REWRITER_MEMBERS: [(XlChartType, RewriteKind); 7] = [
    (XlChartType::Bubble, RewriteKind::Bubble),
    (XlChartType::BubbleThreeDEffect, RewriteKind::Bubble),
    (XlChartType::XyScatter, RewriteKind::Xy),
    (XlChartType::XyScatterLines, RewriteKind::Xy),
    (XlChartType::XyScatterLinesNoMarkers, RewriteKind::Xy),
    (XlChartType::XyScatterSmooth, RewriteKind::Xy),
    (XlChartType::XyScatterSmoothNoMarkers, RewriteKind::Xy),
];

pub fn rewrite_kind(chart_type_value: i64) -> RewriteKind {
    let member = XlChartType::from_value(chart_type_value);
    REWRITER_MEMBERS
        .iter()
        .find(|(listed, _)| Some(*listed) == member)
        .map_or(RewriteKind::Category, |(_, kind)| *kind)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Fragment {
    Tx,
    Cat,
    Val,
    XVal,
    YVal,
    BubbleSize,
}

impl Fragment {
    /// The `c:ser` method that removes this child.
    pub fn remove_method(self) -> &'static str {
        match self {
            Fragment::Tx => "_remove_tx",
            Fragment::Cat => "_remove_cat",
            Fragment::Val => "_remove_val",
            Fragment::XVal => "_remove_xVal",
            Fragment::YVal => "_remove_yVal",
            Fragment::BubbleSize => "_remove_bubbleSize",
        }
    }

    /// The series writer property that has this child's element.
    pub fn property(self) -> &'static str {
        match self {
            Fragment::Tx => "tx",
            Fragment::Cat => "cat",
            Fragment::Val => "val",
            Fragment::XVal => "xVal",
            Fragment::YVal => "yVal",
            Fragment::BubbleSize => "bubbleSize",
        }
    }

    /// The series writer property that has this child's XML text.
    pub fn xml_property(self) -> &'static str {
        match self {
            Fragment::Tx => "tx_xml",
            Fragment::Cat => "cat_xml",
            Fragment::Val => "val_xml",
            Fragment::XVal => "xVal_xml",
            Fragment::YVal => "yVal_xml",
            Fragment::BubbleSize => "bubbleSize_xml",
        }
    }

    /// The `c:ser` method that inserts this child.
    pub fn insert_method(self) -> &'static str {
        match self {
            Fragment::Tx => "_insert_tx",
            Fragment::Cat => "_insert_cat",
            Fragment::Val => "_insert_val",
            Fragment::XVal => "_insert_xVal",
            Fragment::YVal => "_insert_yVal",
            Fragment::BubbleSize => "_insert_bubbleSize",
        }
    }
}

/// The fragments `_rewrite_ser_data` removes, then renders and inserts, in order.
pub fn fragments(kind: RewriteKind) -> &'static [Fragment] {
    use Fragment as F;
    match kind {
        RewriteKind::Category => &[F::Tx, F::Cat, F::Val],
        RewriteKind::Xy => &[F::Tx, F::XVal, F::YVal],
        RewriteKind::Bubble => &[F::Tx, F::XVal, F::YVal, F::BubbleSize],
    }
}

fn plot_area(doc: &Document, chart_space: NodeId) -> Result<NodeId> {
    space_plot_area(doc, chart_space)
}

/// `plotArea.sers`, a snapshot.
pub fn sers(doc: &Document, chart_space: NodeId) -> Result<Vec<NodeId>> {
    plot_area_sers(doc, plot_area(doc, chart_space)?)
}

/// `_add_cloned_sers`: `count` copies of the last series of the last xChart, each after the one
/// before it, with the next free `c:idx` and `c:order`.
fn add_cloned_sers(doc: &mut Document, pa: NodeId, count: usize) -> Result<()> {
    let mut last = plot_area_last_ser(doc, pa)?;
    for _ in 0..count {
        let next = plot_area_next_idx(doc, pa)?;
        let Some(ser) = last else {
            return Err(Error::Attribute(
                "'NoneType' object has no attribute 'idx'".into(),
            ));
        };
        let new = doc.deep_copy(ser)?;
        let idx = ct_series_composite::idx(doc, new)?;
        engine::set_attr(doc, idx, BASEOXMLELEMENT, "val", &PyVal::Int(next))?;
        let next = plot_area_next_order(doc, pa)?;
        let order = ct_series_composite::order(doc, new)?;
        engine::set_attr(doc, order, BASEOXMLELEMENT, "val", &PyVal::Int(next))?;
        doc.add_next(ser, new)?;
        last = Some(new);
    }
    Ok(())
}

/// `_trim_ser_count_by`: the last `count` series go, then every xChart left without one.
fn trim_ser_count_by(doc: &mut Document, pa: NodeId, count: usize) -> Result<()> {
    let all = plot_area_sers(doc, pa)?;
    for ser in &all[all.len() - count..] {
        doc.remove(*ser)?;
    }
    let mut empty = Vec::new();
    for x in plot_area_x_charts(doc, pa)? {
        if x_chart_sers(doc, x)?.is_empty() {
            empty.push(x);
        }
    }
    for x in empty {
        doc.remove(x)?;
    }
    Ok(())
}

/// `_adjust_ser_count`: grow or shrink the plot area's series to `n`.
pub fn adjust_ser_count(doc: &mut Document, chart_space: NodeId, n: usize) -> Result<()> {
    let pa = plot_area(doc, chart_space)?;
    let have = plot_area_sers(doc, pa)?.len();
    if n > have {
        add_cloned_sers(doc, pa, n - have)
    } else if n < have {
        trim_ser_count_by(doc, pa, have - n)
    } else {
        Ok(())
    }
}

/// The `_remove_*` calls of `_rewrite_ser_data`, in order.
pub fn remove_old(doc: &mut Document, ser: NodeId, kind: RewriteKind) -> Result<()> {
    ct_series_composite::_remove_tx(doc, ser)?;
    match kind {
        RewriteKind::Category => {
            ct_series_composite::_remove_cat(doc, ser)?;
            ct_series_composite::_remove_val(doc, ser)
        }
        RewriteKind::Xy | RewriteKind::Bubble => {
            ct_series_composite::_remove_xVal(doc, ser)?;
            ct_series_composite::_remove_yVal(doc, ser)?;
            if kind == RewriteKind::Bubble {
                ct_series_composite::_remove_bubbleSize(doc, ser)?;
            }
            Ok(())
        }
    }
}

/// The text of `xml_writer.<frag>` for `series`, which `parse_xml` then turns into an element.
pub fn render<S: ChartSource + ?Sized>(
    frag: Fragment,
    src: &mut S,
    series: Obj,
    date_1904: bool,
) -> Result<Vec<u8>> {
    let f = Flavor::Parse;
    match frag {
        Fragment::Tx => series::tx(src, series, f),
        Fragment::Cat => series::cat(src, series, date_1904, f),
        Fragment::Val => series::val(src, series, f),
        Fragment::XVal => series::x_val(src, series, f),
        Fragment::YVal => series::y_val(src, series, f),
        Fragment::BubbleSize => series::bubble_size(src, series, f),
    }
}

/// `parse_xml(text)` as a detached element of `doc`.
fn parse_detached(doc: &mut Document, xml: &[u8]) -> Result<NodeId> {
    let mut scratch = Document::parse(xml)?;
    let root = scratch.root();
    let placeholder = scratch.create(QName::from_parts(None, "_"));
    scratch.swap_root(placeholder)?;
    crate::xml::adopt(doc, &mut scratch, root, &mut |_, _| {})
}

/// `ser._insert_<frag>(parse_xml(xml))`.
pub fn insert(doc: &mut Document, ser: NodeId, frag: Fragment, xml: &[u8]) -> Result<()> {
    let node = parse_detached(doc, xml)?;
    match frag {
        Fragment::Tx => ct_series_composite::_insert_tx(doc, ser, node),
        Fragment::Cat => ct_series_composite::_insert_cat(doc, ser, node),
        Fragment::Val => ct_series_composite::_insert_val(doc, ser, node),
        Fragment::XVal => ct_series_composite::_insert_xVal(doc, ser, node),
        Fragment::YVal => ct_series_composite::_insert_yVal(doc, ser, node),
        Fragment::BubbleSize => ct_series_composite::_insert_bubbleSize(doc, ser, node),
    }
    .map(|_| ())
}

/// `_rewrite_ser_data(ser, series_data, date_1904)`.
pub fn rewrite_ser_data<S: ChartSource + ?Sized>(
    doc: &mut Document,
    kind: RewriteKind,
    ser: NodeId,
    src: &mut S,
    series: Obj,
    date_1904: bool,
) -> Result<()> {
    remove_old(doc, ser, kind)?;
    for &frag in fragments(kind) {
        let xml = render(frag, src, series, date_1904)?;
        insert(doc, ser, frag, &xml)?;
    }
    Ok(())
}

/// `replace_series_data(chartSpace)`.
pub fn replace_series_data<S: ChartSource + ?Sized>(
    doc: &mut Document,
    chart_space: NodeId,
    chart_type_value: i64,
    src: &mut S,
) -> Result<()> {
    let kind = rewrite_kind(chart_type_value);
    let pa = plot_area(doc, chart_space)?;
    let date_1904 = space_date_1904(doc, chart_space)?;
    let root = src.root();
    let n = src.len(root)?;
    adjust_ser_count(doc, chart_space, n)?;
    let all = plot_area_sers(doc, pa)?;
    let it = src.iter(root)?;
    for ser in all {
        let held = src.mark();
        let Some(series) = src.next(it)? else { break };
        rewrite_ser_data(doc, kind, ser, src, series, date_1904)?;
        src.release(held);
    }
    Ok(())
}

#[cfg(test)]
mod tests;
