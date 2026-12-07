//! The hand-written members of `pptx.oxml.chart.series`: the point-count and value reads the
//! core answers, the three `idx` methods, and `CT_DPt.new_dPt`.

use crate::kit;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};

use crate::chart_part::wrong_count;
use crate::element::{BaseElement, Element};
use crate::oxml_hand::Hand;

/// `template % idx`, formatted by the interpreter with `idx` as the one operand.
fn percent<'py>(
    py: Python<'py>,
    template: &str,
    idx: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    PyString::new(py, template).into_any().rem(idx)
}

fn first_match<'py>(
    el: &Bound<'py, Element>,
    xpath: Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let matches = el.call_method1("xpath", (xpath,))?;
    if matches.is_truthy()? {
        matches.get_item(0).map(Some)
    } else {
        Ok(None)
    }
}

/// `CT_NumDataSource.pt_v(idx)`.
fn pt_v<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [idx] = kit::bind!("pptx.oxml.chart.series.CT_NumDataSource.pt_v", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    match first_match(el, percent(py, ".//c:pt[@idx=%d]", &idx)?)? {
        Some(pt) => pt.getattr("value"),
        None => Ok(py.None().into_bound(py)),
    }
}

/// `CT_SeriesComposite.get_dLbl(idx)`.
fn get_d_lbl<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [idx] = kit::bind!(
        "pptx.oxml.chart.series.CT_SeriesComposite.get_dLbl",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let d_lbls = el.getattr("dLbls")?;
    if d_lbls.is_none() {
        return Ok(py.None().into_bound(py));
    }
    d_lbls.call_method1("get_dLbl_for_point", (idx,))
}

/// `CT_SeriesComposite.get_or_add_dLbl(idx)`.
fn get_or_add_d_lbl<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [idx] = kit::bind!(
        "pptx.oxml.chart.series.CT_SeriesComposite.get_or_add_dLbl",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    el.call_method0("get_or_add_dLbls")?
        .call_method1("get_or_add_dLbl_for_point", (idx,))
}

/// `CT_SeriesComposite.get_or_add_dPt_for_point(idx)`.
fn get_or_add_d_pt_for_point<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [idx] = kit::bind!(
        "pptx.oxml.chart.series.CT_SeriesComposite.get_or_add_dPt_for_point",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    if let Some(d_pt) = first_match(el, percent(py, "c:dPt[c:idx[@val=\"%d\"]]", &idx)?)? {
        return Ok(d_pt);
    }
    let d_pt = el.call_method0("_add_dPt")?;
    d_pt.getattr("idx")?.setattr("val", idx)?;
    Ok(d_pt)
}

/// `CT_DPt.new_dPt()`: a "loose" `c:dPt` element containing its default subtree.
fn new_d_pt<'py>(
    py: Python<'py>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.chart.series.CT_DPt.new_dPt", args, kwargs)?;
    new_d_pt_element(py)
}

fn new_d_pt_element(py: Python<'_>) -> PyResult<Bound<'_, PyAny>> {
    let factory = py
        .import("rusty_pptx.oxml.xmlchemy")?
        .getattr("OxmlElement")?;
    let d_pt = factory.call1(("c:dPt",))?;
    d_pt.call_method1("append", (factory.call1(("c:idx",))?,))?;
    Ok(d_pt)
}

/// `CT_DPt`, the class python-pptx's `new_dPt` classmethod belongs to: built by the kit from the
/// ledger row, so `cls=` is a keyword and CPython words the argument errors.
pub struct CtDPt;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.oxml.chart.series.CT_DPt",
    bases = [BaseElement],
    export = "CT_DPt"
)]
impl CtDPt {
    /// Return a newly created "loose" `c:dPt` element containing its default subtree.
    #[classmethod]
    fn new_dPt<'py>(cls: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        new_d_pt_element(cls.py())
    }
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("CT_AxDataSource", "lvls") | ("CT_NumDataSource", "ptCount_val") => {
            Hand::Engine { settable: false }
        }
        ("CT_NumDataSource", "pt_v") => Hand::Method("CT_NumDataSource.pt_v", pt_v),
        ("CT_DPt", "new_dPt") => Hand::Method("CT_DPt.new_dPt", |el, a, k| new_d_pt(el.py(), a, k)),
        ("CT_SeriesComposite", "_new_dLbls") => Hand::EngineMethod("CT_SeriesComposite._new_dLbls"),
        ("CT_SeriesComposite", "_new_dPt") => Hand::EngineMethod("CT_SeriesComposite._new_dPt"),
        (
            "CT_SeriesComposite",
            "bubbleSize_ptCount_val" | "cat_ptCount_val" | "xVal_ptCount_val" | "yVal_ptCount_val",
        ) => Hand::Engine { settable: false },
        ("CT_SeriesComposite", "get_dLbl") => {
            Hand::Method("CT_SeriesComposite.get_dLbl", get_d_lbl)
        }
        ("CT_SeriesComposite", "get_or_add_dLbl") => {
            Hand::Method("CT_SeriesComposite.get_or_add_dLbl", get_or_add_d_lbl)
        }
        ("CT_SeriesComposite", "get_or_add_dPt_for_point") => Hand::Method(
            "CT_SeriesComposite.get_or_add_dPt_for_point",
            get_or_add_d_pt_for_point,
        ),
        ("CT_StrVal_NumVal_Composite", "value") => Hand::Engine { settable: false },
        _ => return None,
    })
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_mixin::<CtDPt>(m)
}
