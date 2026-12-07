//! The hand-written members of `CT_Title` (`pptx.oxml.chart.shared`).

use crate::kit;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};
use rusty_pptx_core::chart::oxml_templates_generated::NEW_TITLE;

use crate::element;
use crate::oxml_hand::Hand;

/// `CT_Title.new_title()`: a "loose" `c:title` element containing default children.
fn new_title<'py>(
    py: Python<'py>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.chart.shared.CT_Title.new_title", args, kwargs)?;
    element::parse_xml(py, PyString::new(py, NEW_TITLE).as_any())
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.chart.shared.CT_Title.new_title")]
#[pyo3(name = "new_title", signature = (*args, **kwargs))]
fn ct_title_new_title<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    new_title(args.py(), args, kwargs)
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("CT_Title", "get_or_add_tx_rich") => Hand::EngineMethod("CT_Title.get_or_add_tx_rich"),
        ("CT_Title", "tx_rich") => Hand::Engine { settable: false },
        ("CT_Title", "new_title") => {
            Hand::Method("CT_Title.new_title", |el, a, k| new_title(el.py(), a, k))
        }
        _ => return None,
    })
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function_as(m, "_ct_title_new_title", ct_title_new_title_kit)
}
