//! `pptx.dml.chtfmt.ChartFormat`. T27c adds its members inside the block.

use crate::kit;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple};
use rusty_pptx_core::chart::format::ChartFormat as CoreFormat;

use crate::dml::ecall;
use crate::element::wrap;
use crate::shared::{ElementProxy, plain_name};
use crate::slide::{element_attr, ours};

/// The |ChartFormat| object provides access to visual properties for chart elements like axes, series, and data points.
#[kit::pyclass(
    name = "ChartFormat",
    module = "rusty_pptx.dml.chtfmt",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct ChartFormat;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.chtfmt.ChartFormat", gc)]
impl ChartFormat {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank()).add_subclass(ChartFormat)
    }
}

/// The `c:spPr` of the wrapped element, created when absent.
fn sp_pr<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    match ours(&element) {
        Some(el) => {
            let node = el
                .get()
                .write(py, |doc, n| CoreFormat(n).sp_pr_target(doc))?;
            wrap(py, &el.get().loc(), node)
        }
        None => ecall(&element, "get_or_add_spPr"),
    }
}

/// |FillFormat| instance for this chart element, providing access to its fill properties.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.chtfmt.ChartFormat.fill")]
#[pyo3(name = "fill")]
fn chart_format_fill<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let sp_pr = sp_pr(slf)?;
    slf.py()
        .import("rusty_pptx.dml.chtfmt")?
        .getattr("FillFormat")?
        .call_method1("from_fill_parent", (sp_pr,))
}

/// |LineFormat| instance for this chart element, providing access to its line properties.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.chtfmt.ChartFormat.line")]
#[pyo3(name = "line")]
fn chart_format_line<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let sp_pr = sp_pr(slf)?;
    slf.py()
        .import("rusty_pptx.dml.chtfmt")?
        .getattr("LineFormat")?
        .call1((sp_pr,))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<ChartFormat>(m)?;
    kit::register_function_as(m, "_chart_format_fill", chart_format_fill_kit)?;
    kit::register_function_as(m, "_chart_format_line", chart_format_line_kit)?;
    plain_name(&m.py().get_type::<ChartFormat>())
}
