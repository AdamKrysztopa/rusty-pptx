//! The Python entry of the chart element layer: members that `oxml/overrides.rs` falls through to.
//! Typed callers use the functions of the `oxml_*` files instead; `PyVal` appears only here.

use super::lexical::{Lexical, Num as LexNum};
use super::oxml_axis as axis;
use super::oxml_chart as chart;
use super::oxml_datalabel as datalabel;
use super::oxml_marker as marker;
use super::oxml_series as series;
use super::oxml_title as title;
use crate::error::{Error, Result};
use crate::oxml::CLASSES;
use crate::oxml::engine::{self, Arg, Ret};
use crate::oxml::pyval::{PyVal, percent_d, percent1};
use crate::oxml::schema_generated::{BASEOXMLELEMENT, ct_marker};
use crate::py::PyInt;
use crate::xml::{Document, NodeId};

fn name_of(class: usize) -> &'static str {
    CLASSES[class].name
}

fn unexpected(what: &str, v: &PyVal) -> Error {
    match v.repr() {
        Ok(shown) => Error::Type(format!("expected {what}, got {shown}")),
        Err(error) => error,
    }
}

/// The value of attribute `member` of `el`, through the engine as `getattr` runs it.
fn attr(doc: &Document, el: NodeId, member: &str) -> Result<PyVal> {
    engine::get_attr(doc, el, BASEOXMLELEMENT, member)
}

pub(crate) fn attr_int(doc: &Document, el: NodeId, member: &str) -> Result<PyInt> {
    match attr(doc, el, member)? {
        PyVal::Int(i) => Ok(i),
        other => Err(unexpected("an int", &other)),
    }
}

pub(crate) fn attr_f64(doc: &Document, el: NodeId, member: &str) -> Result<f64> {
    match attr(doc, el, member)? {
        PyVal::Float(f) => Ok(f),
        PyVal::Int(i) => Ok(i.to_f64().unwrap_or(f64::INFINITY)),
        other => Err(unexpected("a float", &other)),
    }
}

pub(crate) fn attr_bool(doc: &Document, el: NodeId, member: &str) -> Result<bool> {
    match attr(doc, el, member)? {
        PyVal::Bool(b) => Ok(b),
        other => Err(unexpected("a bool", &other)),
    }
}

pub(crate) fn attr_str(doc: &Document, el: NodeId, member: &str) -> Result<String> {
    match attr(doc, el, member)? {
        PyVal::Str(s) => Ok(s),
        other => Err(unexpected("a str", &other)),
    }
}

/// The enumerated member an attribute holds.
pub(crate) fn attr_enum(
    doc: &Document,
    el: NodeId,
    member: &str,
) -> Result<&'static crate::oxml::EnumMember> {
    match attr(doc, el, member)? {
        PyVal::Enum { member, .. } => Ok(member),
        other => Err(unexpected("an enum member", &other)),
    }
}

/// `el._add_x(val=float)` for a generated adder.
pub(crate) fn add_with_f64(doc: &mut Document, el: NodeId, member: &str, v: f64) -> Result<NodeId> {
    engine::add(
        doc,
        el,
        BASEOXMLELEMENT,
        member,
        &[("val", PyVal::Float(v))],
    )
}

/// `attr is None`: an optional attribute without a default that is absent.
pub(crate) fn attr_is_none(doc: &Document, el: NodeId, member: &str) -> Result<bool> {
    Ok(matches!(attr(doc, el, member)?, PyVal::None))
}

pub(crate) fn set_u32(doc: &mut Document, el: NodeId, member: &str, v: u32) -> Result<()> {
    engine::set_attr(doc, el, BASEOXMLELEMENT, member, &PyVal::int(v.into()))
}

pub(crate) fn set_f64(doc: &mut Document, el: NodeId, member: &str, v: f64) -> Result<()> {
    engine::set_attr(doc, el, BASEOXMLELEMENT, member, &PyVal::Float(v))
}

pub(crate) fn set_str(doc: &mut Document, el: NodeId, member: &str, v: &str) -> Result<()> {
    engine::set_attr(doc, el, BASEOXMLELEMENT, member, &PyVal::Str(v.to_owned()))
}

/// `el._add_x(name=bool)` for a generated adder.
pub(crate) fn add_with_bool(
    doc: &mut Document,
    el: NodeId,
    member: &str,
    prop: &str,
    v: bool,
) -> Result<NodeId> {
    engine::add(doc, el, BASEOXMLELEMENT, member, &[(prop, PyVal::Bool(v))])
}

/// `bool(v)` where this crate can decide it; `None` for an object whose truth is CPython's.
pub(crate) fn truthy(v: &PyVal) -> Option<bool> {
    Some(match v {
        PyVal::None => false,
        PyVal::Bool(b) => *b,
        PyVal::Int(i) | PyVal::Length { emu: i, .. } | PyVal::IntSub { value: i, .. } => {
            *i != PyInt::Small(0)
        }
        PyVal::Float(f) => *f != 0.0,
        PyVal::Str(s) => !s.is_empty(),
        PyVal::Tuple(t) => !t.is_empty(),
        PyVal::Enum { member, .. } => member.value != 0,
        PyVal::Other { .. } => return None,
    })
}

fn val(r: Result<PyVal>) -> Option<Result<Ret>> {
    Some(r.map(Ret::Val))
}

fn nodes(r: Result<Vec<NodeId>>) -> Option<Result<Ret>> {
    Some(r.map(Ret::Nodes))
}

fn maybe(r: Result<Option<NodeId>>) -> Option<Result<Ret>> {
    Some(r.map(Ret::MaybeNode))
}

fn node(r: Result<NodeId>) -> Option<Result<Ret>> {
    Some(r.map(Ret::Node))
}

fn int(r: Result<PyInt>) -> Option<Result<Ret>> {
    val(r.map(PyVal::Int))
}

fn boolean(r: Result<bool>) -> Option<Result<Ret>> {
    val(r.map(PyVal::Bool))
}

fn float(r: Result<f64>) -> Option<Result<Ret>> {
    val(r.map(PyVal::Float))
}

fn opt_float(r: Result<Option<f64>>) -> Option<Result<Ret>> {
    val(r.map(|f| f.map_or(PyVal::None, PyVal::Float)))
}

/// `float(text)` or `int(text)` of a number kept as text.
fn number(r: Result<Lexical>) -> Option<Result<Ret>> {
    val(r.and_then(|l| l.to_num()).map(|n| match n {
        LexNum::Int(i) => PyVal::Int(i),
        LexNum::Float(f) => PyVal::Float(f),
    }))
}

fn string(r: Result<String>) -> Option<Result<Ret>> {
    val(r.map(PyVal::Str))
}

/// A member that takes no argument and changes nothing.
pub fn call_ref(doc: &Document, el: NodeId, class: usize, member: &str) -> Option<Result<Ret>> {
    match (name_of(class), member) {
        ("CT_PlotArea", "sers") => nodes(chart::plot_area_sers(doc, el)),
        ("CT_PlotArea", "xCharts") => nodes(chart::plot_area_x_charts(doc, el)),
        ("CT_PlotArea", "last_ser") => maybe(chart::plot_area_last_ser(doc, el)),
        ("CT_PlotArea", "next_idx") => int(chart::plot_area_next_idx(doc, el)),
        ("CT_PlotArea", "next_order") => int(chart::plot_area_next_order(doc, el)),
        ("BaseChartElement", "sers") => nodes(chart::x_chart_sers(doc, el)),
        ("BaseChartElement", "cat") => maybe(chart::x_chart_cat(doc, el)),
        ("BaseChartElement", "cat_pt_count") => int(chart::x_chart_cat_pt_count(doc, el)),
        ("BaseChartElement", "grouping_val") => {
            string(chart::x_chart_grouping_val(doc, el, "standard"))
        }
        ("CT_BarChart", "grouping_val") => {
            string(chart::x_chart_grouping_val(doc, el, "clustered"))
        }
        ("CT_Boolean_Explicit", "val") => boolean(chart::bool_explicit_val(doc, el)),
        ("CT_Layout", "horz_offset") => float(chart::layout_horz_offset(doc, el)),
        ("CT_ManualLayout", "horz_offset") => float(chart::manual_layout_horz_offset(doc, el)),
        ("CT_Chart", "has_legend") => boolean(chart::chart_has_legend(doc, el)),
        ("CT_ChartSpace", "catAx_lst") => nodes(chart::space_cat_ax_lst(doc, el)),
        ("CT_ChartSpace", "valAx_lst") => nodes(chart::space_val_ax_lst(doc, el)),
        ("CT_ChartSpace", "dateAx_lst") => nodes(chart::space_date_ax_lst(doc, el)),
        ("CT_ChartSpace", "date_1904") => boolean(chart::space_date_1904(doc, el)),
        ("CT_ChartSpace", "plotArea") => node(chart::space_plot_area(doc, el)),
        ("CT_ChartSpace", "xlsx_part_rId") => {
            val(chart::space_xlsx_part_r_id(doc, el).map(|s| s.map_or(PyVal::None, PyVal::Str)))
        }
        ("CT_AxDataSource", "lvls") => nodes(series::ax_data_source_lvls(doc, el)),
        ("CT_NumDataSource", "ptCount_val") => int(series::num_data_source_pt_count_val(doc, el)),
        ("CT_SeriesComposite", "cat_ptCount_val") => {
            int(series::ser_pt_count_val(doc, el, series::PtCount::Cat))
        }
        ("CT_SeriesComposite", "xVal_ptCount_val") => {
            int(series::ser_pt_count_val(doc, el, series::PtCount::XVal))
        }
        ("CT_SeriesComposite", "yVal_ptCount_val") => {
            int(series::ser_pt_count_val(doc, el, series::PtCount::YVal))
        }
        ("CT_SeriesComposite", "bubbleSize_ptCount_val") => int(series::ser_pt_count_val(
            doc,
            el,
            series::PtCount::BubbleSize,
        )),
        ("CT_StrVal_NumVal_Composite", "value") => number(series::pt_value(doc, el)),
        ("CT_DLbl", "idx_val") => int(datalabel::d_lbl_idx_val(doc, el)),
        ("CT_Legend", "horz_offset") => float(datalabel::legend_horz_offset(doc, el)),
        ("CT_Marker", "size_val") => {
            val(marker::marker_size_val(doc, el).map(|s| s.map_or(PyVal::None, PyVal::Int)))
        }
        ("CT_Marker", "symbol_val") => val(match ct_marker::symbol(doc, el) {
            Ok(None) => Ok(PyVal::None),
            Ok(Some(s)) => attr(doc, s, "val"),
            Err(e) => Err(e),
        }),
        ("BaseAxisElement", "orientation") => string(axis::axis_orientation(doc, el)),
        ("CT_Scaling", "maximum") => opt_float(axis::scaling_maximum(doc, el)),
        ("CT_Scaling", "minimum") => opt_float(axis::scaling_minimum(doc, el)),
        _ => None,
    }
}

/// Any member: `Arg::None` is a call without arguments (or a read of a property), `Arg::Value`
/// a call with one argument.
pub fn call(
    doc: &mut Document,
    el: NodeId,
    class: usize,
    member: &str,
    arg: Arg<'_>,
) -> Option<Result<Ret>> {
    if let Arg::Value(_) = arg
        && matches!(
            (name_of(class), member),
            ("CT_Chart", "has_legend") | ("CT_Boolean_Explicit", "val")
        )
    {
        return Some(Err(Error::NotImplemented(format!(
            "{}.{}.{member} is written by hand upstream and is ported by T26: bool(value) of \
             this object is CPython's",
            CLASSES[class].module, CLASSES[class].name
        ))));
    }
    match (name_of(class), member) {
        ("CT_ChartSpace", "get_or_add_title") => node(chart::space_get_or_add_title(doc, el)),
        ("CT_ChartSpace", "_add_externalData") => node(chart::space_add_external_data(doc, el)),
        ("CT_ChartSpace", "_new_txPr") => node(chart::space_new_tx_pr(doc)),
        ("CT_Chart", "_new_title") => node(chart::chart_new_title(doc)),
        ("BaseChartElement", "_new_dLbls") => node(chart::x_chart_new_d_lbls(doc)),
        ("CT_Tx", "_new_rich") => node(chart::tx_new_rich(doc)),
        ("CT_Title", "get_or_add_tx_rich") => node(title::title_get_or_add_tx_rich(doc, el)),
        ("CT_NumDataSource", "pt_v") => {
            let Arg::Value(v) = arg else {
                return Some(Err(missing_idx("CT_NumDataSource.pt_v")));
            };
            let r = percent1(".//c:pt[@idx=%d]", v).and_then(|expr| {
                let text = expr[".//c:pt[@idx=".len()..expr.len() - 1].to_owned();
                series::num_data_source_pt_v_text(doc, el, &text)
            });
            match r {
                Ok(None) => val(Ok(PyVal::None)),
                other => number(other.map(|l| l.unwrap())),
            }
        }
        ("CT_SeriesComposite", "get_dLbl") => {
            let Arg::Value(v) = arg else {
                return Some(Err(missing_idx("CT_SeriesComposite.get_dLbl")));
            };
            maybe(series::ser_get_d_lbl_with(doc, el, || idx_text(v)))
        }
        ("CT_SeriesComposite", "get_or_add_dLbl") => {
            let Arg::Value(v) = arg else {
                return Some(Err(missing_idx("CT_SeriesComposite.get_or_add_dLbl")));
            };
            node(series::ser_get_or_add_d_lbl_with(
                doc,
                el,
                || idx_text(v),
                |doc, e| set_idx_value(doc, e, v),
            ))
        }
        ("CT_SeriesComposite", "get_or_add_dPt_for_point") => {
            let Arg::Value(v) = arg else {
                return Some(Err(missing_idx(
                    "CT_SeriesComposite.get_or_add_dPt_for_point",
                )));
            };
            node(series::ser_get_or_add_d_pt_for_point_with(
                doc,
                el,
                || idx_text(v),
                |doc, e| set_idx_value(doc, e, v).map(drop),
            ))
        }
        ("CT_SeriesComposite", "_new_dLbls") => node(series::ser_new_d_lbls(doc)),
        ("CT_SeriesComposite", "_new_dPt") => node(series::ser_new_d_pt(doc)),
        ("CT_DLbls", "get_dLbl_for_point") => {
            let Arg::Value(v) = arg else {
                return Some(Err(missing_idx("CT_DLbls.get_dLbl_for_point")));
            };
            maybe(idx_text(v).and_then(|t| datalabel::d_lbls_get_d_lbl_for_point_text(doc, el, &t)))
        }
        ("CT_DLbls", "get_or_add_dLbl_for_point") => {
            let Arg::Value(v) = arg else {
                return Some(Err(missing_idx("CT_DLbls.get_or_add_dLbl_for_point")));
            };
            node(idx_text(v).and_then(|t| {
                datalabel::d_lbls_get_or_add_d_lbl_for_point_with(doc, el, &t, |doc, e| {
                    set_idx_value(doc, e, v)
                })
            }))
        }
        ("CT_DLbls", "_insert_dLbl_in_sequence") => {
            let Arg::Value(v) = arg else {
                return Some(Err(missing_idx("CT_DLbls._insert_dLbl_in_sequence")));
            };
            node(datalabel::d_lbls_insert_d_lbl_in_sequence_with(
                doc,
                el,
                |doc, e| set_idx_value(doc, e, v),
            ))
        }
        ("CT_DLbls", "defRPr") => node(datalabel::d_lbls_def_r_pr(doc, el)),
        ("CT_DLbls", "_new_dLbl") => node(datalabel::d_lbls_new_d_lbl(doc)),
        ("CT_DLbls", "_new_txPr") => node(datalabel::d_lbls_new_tx_pr(doc)),
        (
            "CT_DLbls",
            m @ ("_new_showCatName" | "_new_showLegendKey" | "_new_showPercent"
            | "_new_showSerName" | "_new_showVal"),
        ) => node(datalabel::d_lbls_new_show(doc, &m["_new_".len()..])),
        ("CT_DLbl", "get_or_add_rich") => node(datalabel::d_lbl_get_or_add_rich(doc, el)),
        ("CT_DLbl", "get_or_add_tx_rich") => node(datalabel::d_lbl_get_or_add_tx_rich(doc, el)),
        ("CT_DLbl", "remove_tx_rich") => {
            Some(datalabel::d_lbl_remove_tx_rich(doc, el).map(|()| Ret::Unit))
        }
        ("CT_DLbl", "_new_txPr") => node(datalabel::d_lbl_new_tx_pr(doc)),
        ("CT_Legend", "defRPr") => node(datalabel::legend_def_r_pr(doc, el)),
        ("CT_Legend", "_new_txPr") => node(datalabel::legend_new_tx_pr(doc)),
        ("BaseAxisElement", "defRPr") => node(axis::axis_def_r_pr(doc, el)),
        ("BaseAxisElement", "_new_title") => node(axis::axis_new_title(doc)),
        ("BaseAxisElement", "_new_txPr") => node(axis::axis_new_tx_pr(doc)),
        ("CT_Title", "tx_rich") => maybe(title::title_tx_rich(doc, el)),
        _ => call_ref(doc, el, class, member),
    }
}

/// `CT_Scaling.maximum = value` as Python runs it: remove, return on `None`, add with `val=value`.
fn set_limit(doc: &mut Document, sc: NodeId, remove: &str, add: &str, v: &PyVal) -> Result<()> {
    engine::remove(doc, sc, BASEOXMLELEMENT, remove)?;
    if matches!(v, PyVal::None) {
        return Ok(());
    }
    engine::add(doc, sc, BASEOXMLELEMENT, add, &[("val", v.clone())]).map(drop)
}

/// `"%d" % idx`: the text of a point index in an xpath.
fn idx_text(v: &PyVal) -> Result<String> {
    percent_d(v)
}

/// `c:idx.val = idx`, answering the integer it holds for the comparison that follows.
fn set_idx_value(doc: &mut Document, e: NodeId, v: &PyVal) -> Result<PyInt> {
    engine::set_attr(doc, e, BASEOXMLELEMENT, "val", v)?;
    v.integral().ok_or_else(|| unexpected("an integer", v))
}

fn missing_idx(method: &str) -> Error {
    Error::Type(format!(
        "{method}() missing 1 required positional argument: 'idx'"
    ))
}

/// Assignment to a property.
pub fn set(
    doc: &mut Document,
    el: NodeId,
    class: usize,
    member: &str,
    v: &PyVal,
) -> Option<Result<Ret>> {
    set_with_orientation_match(doc, el, class, member, v, None)
}

/// Dispatch a setter with an optional externally evaluated orientation comparison.
/// This lets callers preserving a live language object's equality provide its result.
pub fn set_with_orientation_match(
    doc: &mut Document,
    el: NodeId,
    class: usize,
    member: &str,
    v: &PyVal,
    orientation_match: Option<bool>,
) -> Option<Result<Ret>> {
    let done = |r: Result<()>| Some(r.map(|()| Ret::Unit));
    let set_val =
        |doc: &mut Document, x: NodeId| engine::set_attr(doc, x, BASEOXMLELEMENT, "val", v);
    match (name_of(class), member) {
        ("CT_Chart", "has_legend") => done(chart::set_chart_has_legend(doc, el, truthy(v)?)),
        ("CT_Boolean_Explicit", "val") => done(chart::set_bool_explicit_val(doc, el, truthy(v)?)),
        ("CT_Layout", "horz_offset") => done(chart::set_layout_horz_offset_with(
            doc,
            el,
            v.py_eq(&PyVal::Float(0.0)),
            set_val,
        )),
        ("CT_ManualLayout", "horz_offset") => {
            done(chart::set_manual_layout_horz_offset_with(doc, el, set_val))
        }
        ("CT_Legend", "horz_offset") => done(datalabel::set_legend_horz_offset_with(
            doc,
            el,
            v.py_eq(&PyVal::Float(0.0)),
            set_val,
        )),
        ("BaseAxisElement", "orientation") => done(axis::set_axis_orientation_with(
            doc,
            el,
            orientation_match.unwrap_or_else(|| v.py_eq(&PyVal::Str("maxMin".to_owned()))),
            set_val,
        )),
        ("CT_Scaling", "maximum") => done(set_limit(doc, el, "_remove_max", "_add_max", v)),
        ("CT_Scaling", "minimum") => done(set_limit(doc, el, "_remove_min", "_add_min", v)),
        _ => None,
    }
}

#[cfg(test)]
pub(crate) mod golden;
#[cfg(test)]
mod golden_static;
#[cfg(test)]
mod tests;
