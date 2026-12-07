//! The hand-written members of `pptx.oxml.chart.datalabel` and `.legend`.

use crate::kit;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};
use rusty_pptx_core::chart::oxml_templates_generated::{NEW_DLBL, NEW_DLBLS};

use crate::chart_part::wrong_count;
use crate::element::{self, BaseElement, Element};
use crate::oxml_hand::Hand;

/// `template % idx`, formatted by the interpreter with `idx` as the one operand.
fn percent<'py>(
    py: Python<'py>,
    template: &str,
    idx: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    PyString::new(py, template).into_any().rem(idx)
}

/// The `c:dLbl` child whose `c:idx/@val` is `idx`, if there is one.
fn d_lbl_for_point<'py>(
    el: &Bound<'py, Element>,
    idx: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let xpath = percent(el.py(), "c:dLbl[c:idx[@val=\"%d\"]]", idx)?;
    let matches = el.call_method1("xpath", (xpath,))?;
    if matches.is_truthy()? {
        matches.get_item(0).map(Some)
    } else {
        Ok(None)
    }
}

/// `CT_DLbls._insert_dLbl_in_sequence(idx)`.
fn insert_d_lbl_in_sequence<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [idx] = kit::bind!(
        "pptx.oxml.chart.datalabel.CT_DLbls._insert_dLbl_in_sequence",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let new_d_lbl = el.call_method0("_new_dLbl")?;
    new_d_lbl.getattr("idx")?.setattr("val", &idx)?;
    let mut last = None;
    for d_lbl in el.getattr("dLbl_lst")?.try_iter()? {
        let d_lbl = d_lbl?;
        if d_lbl.getattr("idx_val")?.gt(&idx)? {
            d_lbl.call_method1("addprevious", (&new_d_lbl,))?;
            return Ok(new_d_lbl);
        }
        last = Some(d_lbl);
    }
    match last {
        Some(d_lbl) => d_lbl.call_method1("addnext", (&new_d_lbl,))?,
        None => el.call_method1("insert", (0, &new_d_lbl))?,
    };
    Ok(new_d_lbl)
}

/// `CT_DLbls.get_dLbl_for_point(idx)`.
fn get_d_lbl_for_point<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [idx] = kit::bind!(
        "pptx.oxml.chart.datalabel.CT_DLbls.get_dLbl_for_point",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    match d_lbl_for_point(el, &idx)? {
        Some(d_lbl) => Ok(d_lbl),
        None => Ok(el.py().None().into_bound(el.py())),
    }
}

/// `CT_DLbls.get_or_add_dLbl_for_point(idx)`.
fn get_or_add_d_lbl_for_point<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [idx] = kit::bind!(
        "pptx.oxml.chart.datalabel.CT_DLbls.get_or_add_dLbl_for_point",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    match d_lbl_for_point(el, &idx)? {
        Some(d_lbl) => Ok(d_lbl),
        None => el.call_method1("_insert_dLbl_in_sequence", (idx,)),
    }
}

fn parse_template<'py>(py: Python<'py>, template: &str) -> PyResult<Bound<'py, PyAny>> {
    element::parse_xml(py, PyString::new(py, template).as_any())
}

fn new_d_lbl<'py>(
    py: Python<'py>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.chart.datalabel.CT_DLbl.new_dLbl", args, kwargs)?;
    parse_template(py, NEW_DLBL)
}

fn new_d_lbls<'py>(
    py: Python<'py>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.chart.datalabel.CT_DLbls.new_dLbls", args, kwargs)?;
    parse_template(py, NEW_DLBLS)
}

/// `CT_DLbl` and `CT_DLbls`, the classes of the `new_dLbl` and `new_dLbls` classmethods: built by
/// the kit from the ledger rows, so `cls=` is a keyword and CPython words the argument errors.
pub struct CtDLbl;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.oxml.chart.datalabel.CT_DLbl",
    bases = [BaseElement],
    export = "CT_DLbl"
)]
impl CtDLbl {
    /// Return a newly created "loose" `c:dLbl` element.
    #[classmethod]
    fn new_dLbl<'py>(cls: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        parse_template(cls.py(), NEW_DLBL)
    }
}

pub struct CtDLbls;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.oxml.chart.datalabel.CT_DLbls",
    bases = [BaseElement],
    export = "CT_DLbls"
)]
impl CtDLbls {
    /// Return a newly created "loose" `c:dLbls` element.
    #[classmethod]
    fn new_dLbls<'py>(cls: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        parse_template(cls.py(), NEW_DLBLS)
    }
}

fn legend_get<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    crate::oxml_shapes::engine_call(el, "horz_offset")
}

/// `CT_Legend.horz_offset = offset`: the layout is added first, which compares the offset.
fn legend_set(el: &Bound<'_, Element>, offset: &Bound<'_, PyAny>) -> PyResult<()> {
    el.call_method0("get_or_add_layout")?
        .setattr("horz_offset", offset)
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("CT_DLbl", "_new_txPr") => Hand::EngineMethod("CT_DLbl._new_txPr"),
        ("CT_DLbl", "get_or_add_rich") => Hand::EngineMethod("CT_DLbl.get_or_add_rich"),
        ("CT_DLbl", "get_or_add_tx_rich") => Hand::EngineMethod("CT_DLbl.get_or_add_tx_rich"),
        ("CT_DLbl", "remove_tx_rich") => Hand::EngineMethod("CT_DLbl.remove_tx_rich"),
        ("CT_DLbl", "idx_val") => Hand::Engine { settable: false },
        ("CT_DLbl", "new_dLbl") => {
            Hand::Method("CT_DLbl.new_dLbl", |el, a, k| new_d_lbl(el.py(), a, k))
        }
        ("CT_DLbls", "_insert_dLbl_in_sequence") => Hand::Method(
            "CT_DLbls._insert_dLbl_in_sequence",
            insert_d_lbl_in_sequence,
        ),
        ("CT_DLbls", "get_dLbl_for_point") => {
            Hand::Method("CT_DLbls.get_dLbl_for_point", get_d_lbl_for_point)
        }
        ("CT_DLbls", "get_or_add_dLbl_for_point") => Hand::Method(
            "CT_DLbls.get_or_add_dLbl_for_point",
            get_or_add_d_lbl_for_point,
        ),
        ("CT_DLbls", "_new_dLbl") => Hand::EngineMethod("CT_DLbls._new_dLbl"),
        ("CT_DLbls", "_new_showCatName") => Hand::EngineMethod("CT_DLbls._new_showCatName"),
        ("CT_DLbls", "_new_showLegendKey") => Hand::EngineMethod("CT_DLbls._new_showLegendKey"),
        ("CT_DLbls", "_new_showPercent") => Hand::EngineMethod("CT_DLbls._new_showPercent"),
        ("CT_DLbls", "_new_showSerName") => Hand::EngineMethod("CT_DLbls._new_showSerName"),
        ("CT_DLbls", "_new_showVal") => Hand::EngineMethod("CT_DLbls._new_showVal"),
        ("CT_DLbls", "_new_txPr") => Hand::EngineMethod("CT_DLbls._new_txPr"),
        ("CT_DLbls", "defRPr") => Hand::Engine { settable: false },
        ("CT_DLbls", "new_dLbls") => {
            Hand::Method("CT_DLbls.new_dLbls", |el, a, k| new_d_lbls(el.py(), a, k))
        }
        ("CT_Legend", "_new_txPr") => Hand::EngineMethod("CT_Legend._new_txPr"),
        ("CT_Legend", "defRPr") => Hand::Engine { settable: false },
        ("CT_Legend", "horz_offset") => Hand::Settable(legend_get, legend_set),
        _ => return None,
    })
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_mixin::<CtDLbl>(m)?;
    kit::register_mixin::<CtDLbls>(m)
}
