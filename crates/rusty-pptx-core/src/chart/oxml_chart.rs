//! `pptx/oxml/chart/chart.py`, `plot.py` and the `shared.py` members of the chart root, plot
//! area, plots, layouts and booleans, as typed functions. Inner lookups go through the engine's
//! dynamic dispatch, as upstream's `getattr` does, so a failure half-way leaves the tree where
//! upstream leaves it. Python values stay in `oxml_dispatch`.

use std::cmp::Ordering;
use std::collections::BTreeMap;

use super::oxml_dispatch::{
    attr_bool, attr_f64, attr_int, attr_is_none, attr_str, set_f64, set_str,
};
use super::oxml_templates_generated as tmpl;
use crate::error::{Error, Result};
use crate::oxml::schema_generated::{
    ct_chart, ct_chart_space, ct_layout, ct_manual_layout, ct_plot_area, ct_series_composite,
};
use crate::py::{PyInt, int_error, parse_int};
use crate::shapes::{detached, registered};
use crate::xml::ns::NSMAP;
use crate::xml::xpath::{XItem, XValue};
use crate::xml::{Document, NodeId, NodeKind, NsMap, QName};

/// `iter_xCharts`' tuple (chart.py:196-213), in upstream's order.
pub const PLOT_TAGS: [&str; 16] = [
    "c:area3DChart",
    "c:areaChart",
    "c:bar3DChart",
    "c:barChart",
    "c:bubbleChart",
    "c:doughnutChart",
    "c:line3DChart",
    "c:lineChart",
    "c:ofPieChart",
    "c:pie3DChart",
    "c:pieChart",
    "c:radarChart",
    "c:scatterChart",
    "c:stockChart",
    "c:surface3DChart",
    "c:surfaceChart",
];

fn q(tag: &str) -> Result<QName> {
    QName::from_prefixed(tag)
}

pub(crate) fn children_named(doc: &Document, el: NodeId, tag: &str) -> Result<Vec<NodeId>> {
    let want = q(tag)?;
    let mut out = Vec::new();
    for c in doc.children(el)? {
        if doc.kind(c)? == NodeKind::Element && doc.name(c)? == want {
            out.push(c);
        }
    }
    Ok(out)
}

thread_local! {
    static NSMAP_UPSTREAM: NsMap = NsMap::from_pairs(NSMAP.iter().map(|(p, u)| (Some(*p), *u)));
}

/// `el.xpath(expr)` with upstream's prefix map.
pub(crate) fn xpath(doc: &Document, el: NodeId, expr: &str) -> Result<XValue> {
    NSMAP_UPSTREAM.with(|ns| crate::xml::xpath::xpath(doc, el, expr, ns))
}

/// The elements an `el.xpath(expr)` finds, in document order.
pub(crate) fn xpath_nodes(doc: &Document, el: NodeId, expr: &str) -> Result<Vec<NodeId>> {
    match xpath(doc, el, expr)? {
        XValue::Items(items) => Ok(items
            .into_iter()
            .filter_map(|i| match i {
                XItem::Node(n) => Some(n),
                XItem::Str { .. } | XItem::Namespace { .. } => None,
            })
            .collect()),
        _ => Ok(Vec::new()),
    }
}

/// The attribute values an `el.xpath("...@name")` finds, in document order.
pub(crate) fn xpath_strings(doc: &Document, el: NodeId, expr: &str) -> Result<Vec<String>> {
    match xpath(doc, el, expr)? {
        XValue::Items(items) => Ok(items
            .into_iter()
            .filter_map(|i| match i {
                XItem::Str { value, .. } => Some(value),
                XItem::Node(_) | XItem::Namespace { .. } => None,
            })
            .collect()),
        _ => Ok(Vec::new()),
    }
}

/// `int(text)` as Python evaluates it.
pub(crate) fn int_text(text: &str) -> Result<PyInt> {
    parse_int(text).ok_or_else(|| Error::Value(int_error(text)))
}

pub(crate) fn py_cmp(a: &PyInt, b: &PyInt) -> Ordering {
    if let (PyInt::Small(x), PyInt::Small(y)) = (a, b) {
        return x.cmp(y);
    }
    let d = a.minus(b);
    if d == PyInt::Small(0) {
        Ordering::Equal
    } else if d.is_neg() {
        Ordering::Less
    } else {
        Ordering::Greater
    }
}

fn py_max(vals: Vec<PyInt>) -> Option<PyInt> {
    vals.into_iter().reduce(|m, v| {
        if py_cmp(&v, &m) == Ordering::Greater {
            v
        } else {
            m
        }
    })
}

// ---------------------------------------------------------------------------------- CT_PlotArea

/// `CT_PlotArea.iter_xCharts`, collected: the xChart children in document order.
pub fn plot_area_x_charts(doc: &Document, pa: NodeId) -> Result<Vec<NodeId>> {
    let tags = PLOT_TAGS.iter().map(|t| q(t)).collect::<Result<Vec<_>>>()?;
    let mut out = Vec::new();
    for c in doc.children(pa)? {
        if doc.kind(c)? == NodeKind::Element && tags.contains(&doc.name(c)?) {
            out.push(c);
        }
    }
    Ok(out)
}

/// `BaseChartElement.iter_sers`, collected: the `c:ser` children sorted by `c:order/@val`; the
/// sort is stable, and a series without `c:order` raises where upstream's key function does.
pub fn x_chart_sers(doc: &Document, x: NodeId) -> Result<Vec<NodeId>> {
    let mut keyed = Vec::new();
    for ser in children_named(doc, x, "c:ser")? {
        let order = ct_series_composite::order(doc, ser)?;
        keyed.push((attr_int(doc, order, "val")?, ser));
    }
    keyed.sort_by(|a, b| py_cmp(&a.0, &b.0));
    Ok(keyed.into_iter().map(|(_, s)| s).collect())
}

/// `CT_PlotArea.sers`.
pub fn plot_area_sers(doc: &Document, pa: NodeId) -> Result<Vec<NodeId>> {
    let mut out = Vec::new();
    for x in plot_area_x_charts(doc, pa)? {
        registered(doc, x, "iter_sers")?;
        out.extend(x_chart_sers(doc, x)?);
    }
    Ok(out)
}

/// `CT_PlotArea.last_ser`: the last series of the last xChart, `None` when that has none.
pub fn plot_area_last_ser(doc: &Document, pa: NodeId) -> Result<Option<NodeId>> {
    let xs = plot_area_x_charts(doc, pa)?;
    let Some(&last) = xs.last() else {
        return Err(Error::Index("tuple index out of range".into()));
    };
    registered(doc, last, "sers")?;
    Ok(x_chart_sers(doc, last)?.last().copied())
}

/// `CT_PlotArea.next_idx`: `max(idx)` + 1 over `sers`, 0 without any.
pub fn plot_area_next_idx(doc: &Document, pa: NodeId) -> Result<PyInt> {
    let mut vals = Vec::new();
    for s in plot_area_sers(doc, pa)? {
        vals.push(attr_int(doc, ct_series_composite::idx(doc, s)?, "val")?);
    }
    Ok(py_max(vals).map_or(PyInt::Small(0), |m| m.plus(&PyInt::Small(1))))
}

/// `CT_PlotArea.next_order`.
pub fn plot_area_next_order(doc: &Document, pa: NodeId) -> Result<PyInt> {
    let mut vals = Vec::new();
    for s in plot_area_sers(doc, pa)? {
        vals.push(attr_int(doc, ct_series_composite::order(doc, s)?, "val")?);
    }
    Ok(py_max(vals).map_or(PyInt::Small(0), |m| m.plus(&PyInt::Small(1))))
}

// ----------------------------------------------------------------------- BaseChartElement, CT_BarChart

/// `BaseChartElement.cat`: the `c:cat` of the first `c:ser` child (document order).
pub fn x_chart_cat(doc: &Document, x: NodeId) -> Result<Option<NodeId>> {
    Ok(xpath_nodes(doc, x, "./c:ser[1]/c:cat")?.first().copied())
}

/// `BaseChartElement.cat_pt_count`: `val` of the first `c:ptCount` under a series' `c:cat` in
/// document order, 0 without one.
pub fn x_chart_cat_pt_count(doc: &Document, x: NodeId) -> Result<PyInt> {
    match xpath_nodes(doc, x, "./c:ser//c:cat//c:ptCount")?.first() {
        None => Ok(PyInt::Small(0)),
        Some(&n) => attr_int(doc, n, "val"),
    }
}

/// What `BaseChartElement.cat_pts` lists: `cat_pt_count` slots, `None` where no `c:pt` has the
/// slot's `idx`. It is held as that count and the points present, so a count the file only
/// declares costs nothing until a caller builds the list.
#[derive(Debug)]
pub struct CatPts {
    /// The argument of upstream's `range(cat_pt_count)`.
    pub count: PyInt,
    /// The points by slot; the later of two with one `idx` wins, and an `idx` outside the range
    /// is dropped.
    pub present: BTreeMap<usize, NodeId>,
}

impl CatPts {
    /// The number of slots, 0 for a negative count; `None` for a count no list can have.
    pub fn len(&self) -> Option<usize> {
        if self.count.is_neg() {
            return Some(0);
        }
        usize::try_from(self.count.saturated())
            .ok()
            .filter(|&n| n <= isize::MAX as usize)
    }

    pub fn is_empty(&self) -> bool {
        self.len() == Some(0)
    }
}

/// `BaseChartElement.cat_pts`: the `c:pt` elements of the first series' categories. Every `idx`
/// is read before the count, as upstream's dictionary is made first.
pub fn x_chart_cat_pts(doc: &Document, x: NodeId) -> Result<CatPts> {
    let mut pts = xpath_nodes(doc, x, "./c:ser[1]/c:cat//c:lvl[1]/c:pt")?;
    if pts.is_empty() {
        pts = xpath_nodes(doc, x, "./c:ser[1]/c:cat//c:pt")?;
    }
    let mut keyed = Vec::with_capacity(pts.len());
    for pt in pts {
        keyed.push((attr_int(doc, pt, "idx")?, pt));
    }
    let count = x_chart_cat_pt_count(doc, x)?;
    let present = keyed
        .into_iter()
        .filter(|(idx, _)| !idx.is_neg() && py_cmp(idx, &count) == Ordering::Less)
        .filter_map(|(idx, pt)| Some((usize::try_from(idx.saturated()).ok()?, pt)))
        .collect();
    Ok(CatPts { count, present })
}

/// `BaseChartElement.grouping_val`: `c:grouping/@val`, else `standard`; a `c:barChart` says
/// `clustered`. The value is the attribute text, not checked against the enumeration.
pub fn x_chart_grouping_val(doc: &Document, x: NodeId, default: &'static str) -> Result<String> {
    let grouping = crate::oxml::engine::get_child(
        doc,
        x,
        crate::oxml::schema_generated::BASEOXMLELEMENT,
        "grouping",
    )?;
    let Some(g) = grouping else {
        return Ok(default.to_owned());
    };
    if attr_is_none(doc, g, "val")? {
        return Ok(default.to_owned());
    }
    attr_str(doc, g, "val")
}

/// `BaseChartElement._new_dLbls`.
pub fn x_chart_new_d_lbls(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::NEW_DLBLS)
}

// ------------------------------------------------------------------------------------- shared.py

/// `CT_Boolean_Explicit.val`: the attribute, true when absent.
pub fn bool_explicit_val(doc: &Document, el: NodeId) -> Result<bool> {
    attr_bool(doc, el, "_val")
}

/// `CT_Boolean_Explicit.val = value`: `1` or `0`, whatever `bool(value)` is.
pub fn set_bool_explicit_val(doc: &mut Document, el: NodeId, value: bool) -> Result<()> {
    doc.set_attr(
        el,
        QName::from_parts(None, "val"),
        if value { "1" } else { "0" },
    )
}

/// `CT_ManualLayout.horz_offset`: `c:x/@val` when `c:xMode` is `factor`, else 0.0.
pub fn manual_layout_horz_offset(doc: &Document, ml: NodeId) -> Result<f64> {
    let x = ct_manual_layout::x(doc, ml)?;
    let x_mode = ct_manual_layout::xMode(doc, ml)?;
    let (Some(x), Some(x_mode)) = (x, x_mode) else {
        return Ok(0.0);
    };
    if attr_str(doc, x_mode, "val")? != "factor" {
        return Ok(0.0);
    }
    attr_f64(doc, x, "val")
}

/// `CT_ManualLayout.horz_offset = offset` for a number: `c:xMode` set to `factor`, then `c:x/@val`.
pub fn set_manual_layout_horz_offset(doc: &mut Document, ml: NodeId, offset: f64) -> Result<()> {
    set_manual_layout_horz_offset_with(doc, ml, |d, x| set_f64(d, x, "val", offset))
}

/// The statement order of the setter with the write of `c:x/@val` left to `set_x`: `c:xMode/@val`
/// is set to `factor` and `c:x` is created first, so a value upstream rejects fails after both
/// exist. The Python entry passes the value as it came.
pub(crate) fn set_manual_layout_horz_offset_with(
    doc: &mut Document,
    ml: NodeId,
    set_x: impl FnOnce(&mut Document, NodeId) -> Result<()>,
) -> Result<()> {
    let x_mode = ct_manual_layout::get_or_add_xMode(doc, ml)?;
    set_str(doc, x_mode, "val", "factor")?;
    let x = ct_manual_layout::get_or_add_x(doc, ml)?;
    set_x(doc, x)
}

/// `CT_Layout.horz_offset`: 0.0 without a `c:manualLayout`.
pub fn layout_horz_offset(doc: &Document, layout: NodeId) -> Result<f64> {
    match ct_layout::manualLayout(doc, layout)? {
        None => Ok(0.0),
        Some(ml) => manual_layout_horz_offset(doc, ml),
    }
}

/// `CT_Layout.horz_offset = offset` for a number: `offset == 0.0` removes the `c:manualLayout`,
/// anything else adds it if absent and sets the offset.
pub fn set_layout_horz_offset(doc: &mut Document, layout: NodeId, offset: f64) -> Result<()> {
    set_layout_horz_offset_with(doc, layout, offset == 0.0, |d, x| {
        set_f64(d, x, "val", offset)
    })
}

/// [`set_layout_horz_offset`] with the zero test and the write of `c:x/@val` left to the caller.
pub(crate) fn set_layout_horz_offset_with(
    doc: &mut Document,
    layout: NodeId,
    is_zero: bool,
    set_x: impl FnOnce(&mut Document, NodeId) -> Result<()>,
) -> Result<()> {
    if is_zero {
        return ct_layout::_remove_manualLayout(doc, layout);
    }
    let ml = ct_layout::get_or_add_manualLayout(doc, layout)?;
    set_manual_layout_horz_offset_with(doc, ml, set_x)
}

/// `CT_Tx._new_rich`.
pub fn tx_new_rich(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::TX_NEW_RICH)
}

// ------------------------------------------------------------------- CT_Chart, CT_ChartSpace

/// `CT_Chart.has_legend`.
pub fn chart_has_legend(doc: &Document, chart: NodeId) -> Result<bool> {
    Ok(ct_chart::legend(doc, chart)?.is_some())
}

/// `CT_Chart.has_legend = value`: false removes `c:legend`, true adds one when there is none.
pub fn set_chart_has_legend(doc: &mut Document, chart: NodeId, on: bool) -> Result<()> {
    if !on {
        return ct_chart::_remove_legend(doc, chart);
    }
    if ct_chart::legend(doc, chart)?.is_none() {
        ct_chart::_add_legend(doc, chart, &[])?;
    }
    Ok(())
}

/// `CT_Chart.new_chart(rId)`'s XML text; the caller parses it, as `parse_xml` does, so a text
/// that is not well-formed fails there.
pub fn new_chart_xml(r_id_text: &str) -> String {
    format!(
        "{}{r_id_text}{}",
        tmpl::NEW_CHART_HEAD,
        tmpl::NEW_CHART_TAIL
    )
}

/// `CT_Chart._new_title`.
pub fn chart_new_title(doc: &mut Document) -> Result<NodeId> {
    super::oxml_title::new_title(doc)
}

/// `CT_ChartSpace.plotArea`: `c:chart/c:plotArea`, both required.
pub fn space_plot_area(doc: &Document, space: NodeId) -> Result<NodeId> {
    ct_chart::plotArea(doc, ct_chart_space::chart(doc, space)?)
}

/// `CT_ChartSpace.catAx_lst`.
pub fn space_cat_ax_lst(doc: &Document, space: NodeId) -> Result<Vec<NodeId>> {
    ct_plot_area::catAx_lst(doc, space_plot_area(doc, space)?)
}

/// `CT_ChartSpace.valAx_lst`.
pub fn space_val_ax_lst(doc: &Document, space: NodeId) -> Result<Vec<NodeId>> {
    ct_plot_area::valAx_lst(doc, space_plot_area(doc, space)?)
}

/// `CT_ChartSpace.dateAx_lst`: an xpath, so empty without a `c:chart` or `c:plotArea`.
pub fn space_date_ax_lst(doc: &Document, space: NodeId) -> Result<Vec<NodeId>> {
    xpath_nodes(doc, space, "c:chart/c:plotArea/c:dateAx")
}

/// `CT_ChartSpace.date_1904`.
pub fn space_date_1904(doc: &Document, space: NodeId) -> Result<bool> {
    match ct_chart_space::date1904(doc, space)? {
        None => Ok(false),
        Some(d) => attr_bool(doc, d, "val"),
    }
}

/// `CT_ChartSpace.get_or_add_title`: `self.chart.get_or_add_title()`.
pub fn space_get_or_add_title(doc: &mut Document, space: NodeId) -> Result<NodeId> {
    let chart = ct_chart_space::chart(doc, space)?;
    ct_chart::get_or_add_title(doc, chart)
}

/// `CT_ChartSpace.xlsx_part_rId`.
pub fn space_xlsx_part_r_id(doc: &Document, space: NodeId) -> Result<Option<String>> {
    match ct_chart_space::externalData(doc, space)? {
        None => Ok(None),
        Some(e) => attr_str(doc, e, "rId").map(Some),
    }
}

/// `CT_ChartSpace._add_externalData`: a new `c:externalData` holding `c:autoUpdate val="0"`.
pub fn space_add_external_data(doc: &mut Document, space: NodeId) -> Result<NodeId> {
    let ext = ct_chart_space::_new_externalData(doc, space)?;
    super::oxml_dispatch::add_with_bool(doc, ext, "_add_autoUpdate", "val", false)?;
    ct_chart_space::_insert_externalData(doc, space, ext)?;
    Ok(ext)
}

/// `CT_ChartSpace._new_txPr` (`CT_TextBody.new_txPr`).
pub fn space_new_tx_pr(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::NEW_TX_PR)
}

#[cfg(test)]
mod tests;
