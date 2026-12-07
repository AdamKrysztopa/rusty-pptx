//! `pptx.chart.chart.ChartTitle`. T28c adds its members inside the block.

use crate::kit;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyTuple};
use rusty_pptx_core::chart::title::ChartTitle as CoreTitle;

use crate::chart_chart::{made, module_super_init};
use crate::chart_datalabel::{below, of_class, untouched};
use crate::chart_part::wrong_count;
use crate::kit::recursion::Hops;
use crate::shared::{ElementProxy, plain_name};

fn chart_module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    py.import("rusty_pptx.chart.chart")
}

/// `title.get_or_add_tx_rich()`: upstream calls two methods of the `c:tx` it gets there, which
/// may carry its own.
fn get_or_add_tx_rich<'py>(title: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = title.py();
    let Some(el) = of_class(title, "CT_Title")? else {
        return title.call_method0("get_or_add_tx_rich");
    };
    let tx = made(&el, |doc, n| CoreTitle(n).tx_target(doc))?;
    if !untouched(&tx)? {
        // `CT_Title.get_or_add_tx_rich`.
        return below(py, 1, || {
            tx.call_method0("_remove_strRef")?;
            tx.call_method0("get_or_add_rich")
        });
    }
    Ok(made(&tx, CoreTitle::rich_target_in)?.into_any())
}

/// Provides properties for manipulating a chart title.
#[kit::pyclass(
    name = "ChartTitle",
    module = "rusty_pptx.chart.chart",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct ChartTitle;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.chart.ChartTitle", gc)]
impl ChartTitle {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank()).add_subclass(ChartTitle)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [title] = kit::bind!("pptx.chart.chart.ChartTitle.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let py = slf.py();
        // Upstream's `__init__` frame, under `super().__init__` and a `_title` setter.
        let mut frame = Hops::begin();
        frame.hop(py)?;
        module_super_init(slf.as_any(), "ChartTitle", PyTuple::new(py, [&title])?)?;
        slf.setattr("_title", title)
    }

    /// Read/write Boolean specifying whether this title has a text frame.
    ///
    /// Return |True| if this chart title has a text frame, and |False| otherwise. Assigning
    /// |True| causes a text frame to be added if not already present. Assigning |False| causes
    /// any existing text frame to be removed along with its text and formatting.
    #[getter]
    fn has_text_frame<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let title = slf.getattr("_title")?;
        let found = match of_class(&title, "CT_Title")? {
            Some(el) => el
                .get()
                .read(py, |doc, n| CoreTitle(n).has_text_frame(doc))?,
            None => !title.getattr("tx_rich")?.is_none(),
        };
        Ok(PyBool::new(py, found).to_owned().into_any())
    }

    #[setter(has_text_frame)]
    fn set_has_text_frame(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let on = value.is_truthy()?;
        let title = slf.getattr("_title")?;
        if on {
            return get_or_add_tx_rich(&title).map(drop);
        }
        match of_class(&title, "CT_Title")? {
            Some(el) => el.get().write(py, |doc, n| CoreTitle(n).remove_tx(doc)),
            None => title.call_method0("_remove_tx").map(drop),
        }
    }

    /// |TextFrame| instance for this chart title.
    ///
    /// Return a |TextFrame| instance allowing read/write access to the text of this chart title
    /// and its text formatting properties. Accessing this property is destructive in the sense it
    /// adds a text frame if one is not present. Use :attr:`has_text_frame` to test for the
    /// presence of a text frame non-destructively.
    #[getter]
    fn text_frame<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let rich = get_or_add_tx_rich(&slf.getattr("_title")?)?;
        chart_module(slf.py())?
            .getattr("TextFrame")?
            .call1((rich, slf))
    }
}

/// |ChartFormat| object providing access to line and fill formatting.
///
/// Return the |ChartFormat| object providing shape formatting properties for this chart title,
/// such as its line color and fill.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.chart.ChartTitle.format")]
#[pyo3(name = "format")]
fn chart_title_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    // The class is the callee of upstream's one statement, looked up before its argument.
    let class = chart_module(slf.py())?.getattr("ChartFormat")?;
    class.call1((slf.getattr("_title")?,))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<ChartTitle>(m)?;
    kit::register_function_as(m, "_chart_title_format", chart_title_format_kit)?;
    plain_name(&m.py().get_type::<ChartTitle>())
}
