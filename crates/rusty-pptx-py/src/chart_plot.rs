//! `pptx.chart.plot`: the plot classes, `PlotFactory` and `PlotTypeInspector`. Each member reads
//! the attributes upstream reads through Python and hands an element of its own class to core;
//! anything else runs upstream's statements on the object.

use crate::kit;
use pyo3::exceptions::{PyKeyError, PyNotImplementedError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyString, PyTuple, PyType};
use rusty_pptx_core::chart::plot::{self as core, DocFacts, Percent, Plot, PlotFacts, PlotKind};
use rusty_pptx_core::enums::XlChartType;
use rusty_pptx_core::error::{Error, Result};
use rusty_pptx_core::oxml::engine;
use rusty_pptx_core::xml::Document;

use crate::chart_part::{super_init, wrong_count};
use crate::dml::{ecall, eget, eset};
use crate::element::{Element, wrap};
use crate::kit::recursion::{Hops, per_interpreter};
use crate::shared::plain_name;
use crate::slide::{element_attr, ours, with_context};

fn plot_module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    py.import("rusty_pptx.chart.plot")
}

/// Whether `element` is one of the package's elements with no element class: python-pptx has a
/// plain lxml element there, and words a missing attribute from it.
fn is_plain(element: &Bound<'_, PyAny>) -> PyResult<bool> {
    let Some(el) = ours(element) else {
        return Ok(false);
    };
    el.get().read(element.py(), |doc, n| {
        Ok(engine::class_of(doc, n)?.is_none())
    })
}

/// `element.name`.
pub(crate) fn member<'py>(
    element: &Bound<'py, PyAny>,
    name: &'static str,
) -> PyResult<Bound<'py, PyAny>> {
    if is_plain(element)? {
        return element.getattr(name);
    }
    eget(element, name)
}

/// `element.name()`.
pub(crate) fn invoke<'py>(
    element: &Bound<'py, PyAny>,
    name: &'static str,
) -> PyResult<Bound<'py, PyAny>> {
    if is_plain(element)? {
        return element.call_method0(name);
    }
    ecall(element, name)
}

/// `read` on the plot over `element`, `None` when it is not an element of a plot class.
fn plot_read<R: crate::answer::Answer + Send>(
    element: &Bound<'_, PyAny>,
    read: impl FnOnce(&Document, Plot) -> Result<R> + Send,
) -> PyResult<Option<R>> {
    let Some(el) = ours(element) else {
        return Ok(None);
    };
    el.get().read(element.py(), move |doc, n| {
        Plot::of_element(doc, n)?
            .map(|plot| read(doc, plot))
            .transpose()
    })
}

/// [`plot_read`] for a write: the element written to, and what `write` answers.
fn plot_write<'py, R: crate::answer::Answer + Send>(
    element: &Bound<'py, PyAny>,
    write: impl FnOnce(&mut Document, Plot) -> Result<R> + Send,
) -> PyResult<Option<(Bound<'py, Element>, R)>> {
    let Some(el) = ours(element) else {
        return Ok(None);
    };
    let written = el.get().write(element.py(), move |doc, n| {
        Plot::of_element(doc, n)?
            .map(|plot| write(doc, plot))
            .transpose()
    })?;
    Ok(written.map(|value| (el, value)))
}

/// `child.val = value` of an integer attribute, up to the write: xmlchemy's comparison with the
/// default and `validate_int_in_range`, each made by the interpreter on the assigned object in
/// upstream's order. The answer is the text to write, `None` for a value equal to the default.
pub(crate) fn int_attr_text(
    value: &Bound<'_, PyAny>,
    default: Option<i128>,
    (min, max): (i128, i128),
) -> PyResult<Option<String>> {
    let py = value.py();
    let mut frames = Hops::begin();
    // `set_attr_value`.
    frames.hop(py)?;
    if let Some(default) = default
        && value.eq(default)?
    {
        return Ok(None);
    }
    // `to_xml`, `validate`, `validate_int_in_range`; before 3.12 upstream's builtin calls on the
    // way count too.
    for _ in 0..3 + per_interpreter(0, 1, 2) {
        frames.hop(py)?;
    }
    if !value.is_instance(&py.import("numbers")?.getattr("Integral")?)? {
        let class = crate::kit::typename::upstream_type_str(value)?;
        let message = PyString::new(py, core::NOT_INTEGRAL).rem(class)?;
        return Err(PyTypeError::new_err((message.unbind(),)));
    }
    // The comparison's own frames, below the ones above.
    frames.reach(py, frames.count() + 2)?;
    if value.lt(min)? || value.gt(max)? {
        let message = PyString::new(py, core::OUT_OF_RANGE).rem((min, max, value))?;
        return Err(PyValueError::new_err((message.unbind(),)));
    }
    Ok(Some(value.str()?.to_cow()?.into_owned()))
}

/// `child.val = value`. A child of the percentage's own element class takes the typed path; any
/// other object a foreign element hands back keeps its own `val` setter.
fn set_percent(child: &Bound<'_, PyAny>, which: Percent, value: &Bound<'_, PyAny>) -> PyResult<()> {
    let Some(el) = ours(child) else {
        return child.setattr("val", value);
    };
    if !el
        .get()
        .read(child.py(), move |doc, n| which.holds(doc, n))?
    {
        return eset(child, "val", value);
    }
    let text = int_attr_text(value, Some(which.default()), which.range())?;
    el.get().write(child.py(), move |doc, n| {
        core::write_val(doc, n, text.as_deref())
    })
}

/// The getter of an optional percentage: `default` without the child, else its `val`.
fn percent<'py>(slf: &Bound<'py, PyAny>, which: Percent) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    if let Some(value) = plot_read(&element, move |doc, plot| plot.percent(doc, which))? {
        return kit::text::int_to_py(py, value);
    }
    let child = member(&element, which.child())?;
    if child.is_none() {
        return Ok(which.default().into_pyobject(py)?.into_any());
    }
    member(&child, "val")
}

fn no_data_labels() -> PyErr {
    PyValueError::new_err(core::NO_DATA_LABELS)
}

/// A distinct plot that appears in the plot area of a chart.
#[kit::pyclass(
    name = "_BasePlot",
    module = "rusty_pptx.chart.plot",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct BasePlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot._BasePlot", gc)]
impl BasePlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        BasePlot
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [x_chart, chart] = kit::bind!("pptx.chart.plot._BasePlot.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let py = slf.py();
        super_init(slf.as_any(), &py.get_type::<BasePlot>(), PyTuple::empty(py))?;
        slf.setattr("_element", &x_chart)?;
        slf.setattr("_chart", chart)
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        crate::shared::proxy_state(slf.as_any())
    }

    /// The |Chart| object containing this plot.
    #[getter]
    fn chart<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_chart")
    }

    /// |DataLabels| instance providing properties and methods on the collection of data labels
    /// associated with this plot.
    #[getter]
    fn data_labels<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let node = plot_read(&element, |doc, plot| plot.data_labels(doc))?;
        let labels = match ours(&element).zip(node) {
            Some((el, node)) => wrap(py, &el.get().loc(), node)?,
            None => {
                let labels = member(&element, "dLbls")?;
                if labels.is_none() {
                    return Err(no_data_labels());
                }
                labels
            }
        };
        plot_module(py)?.getattr("DataLabels")?.call1((labels,))
    }

    /// Read/write boolean, |True| if the series has data labels. Assigning |True| causes data
    /// labels to be added to the plot. Assigning False removes any existing data labels.
    #[getter]
    fn has_data_labels(slf: &Bound<'_, Self>) -> PyResult<bool> {
        let element = element_attr(slf.as_any())?;
        match plot_read(&element, |doc, plot| plot.has_data_labels(doc))? {
            Some(has) => Ok(has),
            None => Ok(!member(&element, "dLbls")?.is_none()),
        }
    }

    #[setter(has_data_labels)]
    fn set_has_data_labels(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        if !value.is_truthy()? {
            let element = element_attr(slf.as_any())?;
            if plot_write(&element, |doc, plot| plot.remove_data_labels(doc))?.is_none() {
                invoke(&element, "_remove_dLbls")?;
            }
            return Ok(());
        }
        let element = element_attr(slf.as_any())?;
        let has = match plot_read(&element, |doc, plot| plot.has_data_labels(doc))? {
            Some(has) => has,
            None => !member(&element, "dLbls")?.is_none(),
        };
        if has {
            return Ok(());
        }
        let element = element_attr(slf.as_any())?;
        if plot_write(&element, |doc, plot| plot.add_data_labels(doc))?.is_none() {
            let labels = invoke(&element, "_add_dLbls")?;
            let show_val = member(&labels, "showVal")?;
            eset(&show_val, "val", PyBool::new(slf.py(), true).as_any())?;
        }
        Ok(())
    }

    /// Read/write boolean value specifying whether to use a different color for each of the
    /// points in this plot. Only effective when there is a single series; PowerPoint
    /// automatically varies color by series when more than one series is present.
    #[getter]
    fn vary_by_categories<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        if let Some(vary) = plot_read(&element, |doc, plot| plot.vary_by_categories(doc))? {
            return Ok(PyBool::new(py, vary).to_owned().into_any());
        }
        let vary = member(&element, "varyColors")?;
        if vary.is_none() {
            return Ok(PyBool::new(py, true).to_owned().into_any());
        }
        member(&vary, "val")
    }

    #[setter(vary_by_categories)]
    fn set_vary_by_categories(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let truthy = value.is_truthy()?;
        let element = element_attr(slf.as_any())?;
        let written = plot_write(&element, move |doc, plot| {
            plot.set_vary_by_categories(doc, truthy)
        })?;
        if written.is_none() {
            let vary = invoke(&element, "get_or_add_varyColors")?;
            eset(&vary, "val", PyBool::new(slf.py(), truthy).as_any())?;
        }
        Ok(())
    }
}

/// A |category.Categories| sequence object containing a |category.Category| object for each of
/// the category labels associated with this plot.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.plot._BasePlot.categories")]
#[pyo3(name = "categories")]
fn base_plot_categories<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let class = plot_module(slf.py())?.getattr("Categories")?;
    class.call1((element_attr(slf)?,))
}

/// A sequence of |Series| objects representing the series in this plot, in the order they appear
/// in the plot.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.plot._BasePlot.series")]
#[pyo3(name = "series")]
fn base_plot_series<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let class = plot_module(slf.py())?.getattr("SeriesCollection")?;
    class.call1((element_attr(slf)?,))
}

/// An area plot.
#[kit::pyclass(
    name = "AreaPlot",
    module = "rusty_pptx.chart.plot",
    extends = BasePlot,
    subclass,
    frozen,
    weakref
)]
pub struct AreaPlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.AreaPlot", gc)]
impl AreaPlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BasePlot).add_subclass(AreaPlot)
    }
}

/// A 3-dimensional area plot.
#[kit::pyclass(
    name = "Area3DPlot",
    module = "rusty_pptx.chart.plot",
    extends = BasePlot,
    subclass,
    frozen,
    weakref
)]
pub struct Area3DPlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.Area3DPlot", gc)]
impl Area3DPlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BasePlot).add_subclass(Area3DPlot)
    }
}

/// A bar chart plot.
#[kit::pyclass(
    name = "BarPlot",
    module = "rusty_pptx.chart.plot",
    extends = BasePlot,
    subclass,
    frozen,
    weakref
)]
pub struct BarPlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.BarPlot", gc)]
impl BarPlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BasePlot).add_subclass(BarPlot)
    }

    /// Width of gap between bar(s) of each category, as an integer percentage of the bar width.
    /// The default value for a new bar chart is 150.
    #[getter]
    fn gap_width<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        percent(slf.as_any(), Percent::GapWidth)
    }

    #[setter(gap_width)]
    fn set_gap_width(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let child = match plot_write(&element, |doc, plot| plot.begin_gap_width(doc))? {
            Some((el, node)) => wrap(py, &el.get().loc(), node)?,
            None => invoke(&element, "get_or_add_gapWidth")?,
        };
        set_percent(&child, Percent::GapWidth, value)
    }

    /// Read/write int value in range -100..100 specifying a percentage of the bar width by which
    /// to overlap adjacent bars in a multi-series bar chart. Default is 0.
    #[getter]
    fn overlap<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        percent(slf.as_any(), Percent::Overlap)
    }

    #[setter(overlap)]
    fn set_overlap(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        if value.eq(core::OVERLAP_DEFAULT)? {
            let element = element_attr(slf.as_any())?;
            if plot_write(&element, |doc, plot| plot.remove_overlap(doc))?.is_none() {
                invoke(&element, "_remove_overlap")?;
            }
            return Ok(());
        }
        let element = element_attr(slf.as_any())?;
        let child = match plot_write(&element, |doc, plot| plot.begin_overlap(doc))? {
            Some((el, node)) => wrap(py, &el.get().loc(), node)?,
            None => invoke(&element, "get_or_add_overlap")?,
        };
        set_percent(&child, Percent::Overlap, value)
    }
}

/// A bubble chart plot.
#[kit::pyclass(
    name = "BubblePlot",
    module = "rusty_pptx.chart.plot",
    extends = BasePlot,
    subclass,
    frozen,
    weakref
)]
pub struct BubblePlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.BubblePlot", gc)]
impl BubblePlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BasePlot).add_subclass(BubblePlot)
    }

    /// An integer between 0 and 300 inclusive indicating the percentage of the default size at
    /// which bubbles should be displayed. Assigning |None| produces the same behavior as
    /// assigning `100`.
    #[getter]
    fn bubble_scale<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        percent(slf.as_any(), Percent::BubbleScale)
    }

    #[setter(bubble_scale)]
    fn set_bubble_scale(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let add = !value.is_none();
        let child = match plot_write(&element, move |doc, plot| plot.begin_bubble_scale(doc, add))?
        {
            Some((el, node)) => node
                .map(|node| wrap(py, &el.get().loc(), node))
                .transpose()?,
            None => {
                invoke(&element, "_remove_bubbleScale")?;
                if add {
                    Some(invoke(&element, "_add_bubbleScale")?)
                } else {
                    None
                }
            }
        };
        match child {
            Some(child) => set_percent(&child, Percent::BubbleScale, value),
            None => Ok(()),
        }
    }
}

/// A doughnut plot.
#[kit::pyclass(
    name = "DoughnutPlot",
    module = "rusty_pptx.chart.plot",
    extends = BasePlot,
    subclass,
    frozen,
    weakref
)]
pub struct DoughnutPlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.DoughnutPlot", gc)]
impl DoughnutPlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BasePlot).add_subclass(DoughnutPlot)
    }
}

/// A line chart plot.
#[kit::pyclass(
    name = "LinePlot",
    module = "rusty_pptx.chart.plot",
    extends = BasePlot,
    subclass,
    frozen,
    weakref
)]
pub struct LinePlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.LinePlot", gc)]
impl LinePlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BasePlot).add_subclass(LinePlot)
    }
}

/// A pie chart plot.
#[kit::pyclass(
    name = "PiePlot",
    module = "rusty_pptx.chart.plot",
    extends = BasePlot,
    subclass,
    frozen,
    weakref
)]
pub struct PiePlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.PiePlot", gc)]
impl PiePlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BasePlot).add_subclass(PiePlot)
    }
}

/// A radar-style plot.
#[kit::pyclass(
    name = "RadarPlot",
    module = "rusty_pptx.chart.plot",
    extends = BasePlot,
    subclass,
    frozen,
    weakref
)]
pub struct RadarPlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.RadarPlot", gc)]
impl RadarPlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BasePlot).add_subclass(RadarPlot)
    }
}

/// An XY (scatter) plot.
#[kit::pyclass(
    name = "XyPlot",
    module = "rusty_pptx.chart.plot",
    extends = BasePlot,
    subclass,
    frozen,
    weakref
)]
pub struct XyPlot;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.XyPlot", gc)]
impl XyPlot {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BasePlot).add_subclass(XyPlot)
    }
}

/// "One-shot" service object that knows how to identify the type of a plot as a member of the XL_CHART_TYPE enumeration.
#[kit::pyclass(
    name = "PlotTypeInspector",
    module = "rusty_pptx.chart.plot",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct PlotTypeInspector;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.plot.PlotTypeInspector", gc)]
impl PlotTypeInspector {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        PlotTypeInspector
    }

    /// Return the member of :ref:`XlChartType` that corresponds to the chart type of *plot*.
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn chart_type<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [plot] = kit::bind!("pptx.chart.plot.PlotTypeInspector.chart_type", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let py = cls.py();
        match inspector_method(cls, &plot) {
            Ok(method) => {
                // The frame the method takes below this one, which the interpreter does not see.
                Hops::begin().reach(py, 2)?;
                method.call1((plot,))
            }
            Err(error) if error.is_instance_of::<PyKeyError>(py) => {
                let name = plot.getattr("__class__")?.getattr("__name__")?;
                let message = PyString::new(py, core::NOT_INSPECTED).rem(name)?;
                let new = PyNotImplementedError::new_err((message.unbind(),));
                Err(with_context(py, new, error))
            }
            Err(error) => Err(error),
        }
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _differentiate_area_3d_chart_type<'py>(
        _cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let [plot] = kit::bind!(
            "pptx.chart.plot.PlotTypeInspector._differentiate_area_3d_chart_type",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        differentiate(plot, PlotKind::Area3D)
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _differentiate_area_chart_type<'py>(
        _cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let [plot] = kit::bind!(
            "pptx.chart.plot.PlotTypeInspector._differentiate_area_chart_type",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        differentiate(plot, PlotKind::Area)
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _differentiate_bar_chart_type<'py>(
        _cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let [plot] = kit::bind!(
            "pptx.chart.plot.PlotTypeInspector._differentiate_bar_chart_type",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        differentiate(plot, PlotKind::Bar)
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _differentiate_bubble_chart_type<'py>(
        _cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let [plot] = kit::bind!(
            "pptx.chart.plot.PlotTypeInspector._differentiate_bubble_chart_type",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        differentiate(plot, PlotKind::Bubble)
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _differentiate_doughnut_chart_type<'py>(
        _cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let [plot] = kit::bind!(
            "pptx.chart.plot.PlotTypeInspector._differentiate_doughnut_chart_type",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        differentiate(plot, PlotKind::Doughnut)
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _differentiate_line_chart_type<'py>(
        _cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let [plot] = kit::bind!(
            "pptx.chart.plot.PlotTypeInspector._differentiate_line_chart_type",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        differentiate(plot, PlotKind::Line)
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _differentiate_pie_chart_type<'py>(
        _cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let [plot] = kit::bind!(
            "pptx.chart.plot.PlotTypeInspector._differentiate_pie_chart_type",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        differentiate(plot, PlotKind::Pie)
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _differentiate_radar_chart_type<'py>(
        _cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let [plot] = kit::bind!(
            "pptx.chart.plot.PlotTypeInspector._differentiate_radar_chart_type",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        differentiate(plot, PlotKind::Radar)
    }

    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _differentiate_xy_chart_type<'py>(
        _cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let [plot] = kit::bind!(
            "pptx.chart.plot.PlotTypeInspector._differentiate_xy_chart_type",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        differentiate(plot, PlotKind::Xy)
    }
}

/// `{"AreaPlot": cls._differentiate_area_chart_type, ..}[plot.__class__.__name__]`: the whole
/// dictionary is built before the name is read.
fn inspector_method<'py>(
    cls: &Bound<'py, PyType>,
    plot: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let table = PyDict::new(cls.py());
    for (name, stem) in PlotKind::INSPECTED
        .into_iter()
        .filter_map(|kind| kind.class_name().zip(kind.method_stem()))
    {
        let method = cls.getattr(format!("_differentiate_{stem}_chart_type").as_str())?;
        table.set_item(name, method)?;
    }
    let name = plot.getattr("__class__")?.getattr("__name__")?;
    table.as_any().get_item(name)
}

/// What a `_differentiate_*` method reads from `plot._element`: each read is core's over an
/// element of the method's own kind, and upstream's statement over anything else.
struct Facts<'py> {
    plot: Bound<'py, PyAny>,
    element: Bound<'py, PyAny>,
    kind: PlotKind,
}

fn external(error: PyErr) -> Error {
    Error::External(Box::new(error))
}

impl<'py> Facts<'py> {
    fn read<R: crate::answer::Answer + Send>(
        &self,
        read: impl FnOnce(&mut DocFacts<'_>) -> Result<R> + Send,
    ) -> Result<std::result::Result<R, ()>> {
        let Some(el) = ours(&self.element) else {
            return Ok(Err(()));
        };
        let kind = self.kind;
        let found = el
            .get()
            .read(self.element.py(), move |doc, n| {
                if PlotKind::of(doc, n)? != kind {
                    return Ok(None);
                }
                read(&mut DocFacts { doc, x_chart: n }).map(Some)
            })
            .map_err(external)?;
        Ok(found.ok_or(()))
    }

    fn xpath(&self, expr: &str) -> PyResult<Bound<'py, PyAny>> {
        self.element.call_method1("xpath", (expr,))
    }

    fn grouping_of(&self, table: &[(&'static str, XlChartType)]) -> PyResult<XlChartType> {
        let py = self.element.py();
        let members = PyDict::new(py);
        for (at, (key, _)) in table.iter().enumerate() {
            members.set_item(key, at)?;
        }
        let value = member(&self.element, "grouping_val")?;
        let at: usize = members.as_any().get_item(value)?.extract()?;
        Ok(table[at].1)
    }

    fn first_none(&self, expr: &str) -> PyResult<bool> {
        let found = self.xpath(expr)?;
        if !found.is_truthy()? {
            return Ok(false);
        }
        found.get_item(0)?.call_method1("get", ("val",))?.eq("none")
    }

    fn first_val(&self, expr: &str) -> PyResult<Option<bool>> {
        let found = self.xpath(expr)?;
        if !found.is_truthy()? {
            return Ok(None);
        }
        let first = found.get_item(0)?;
        if first.is_none() {
            return Ok(None);
        }
        member(&first, "val")?.is_truthy().map(Some)
    }
}

impl<'py> PlotFacts for Facts<'py> {
    type Style = Bound<'py, PyAny>;

    fn grouping(&mut self, table: &[(&'static str, XlChartType)]) -> Result<XlChartType> {
        match self.read(|facts| facts.grouping(table))? {
            Ok(found) => Ok(found),
            Err(()) => self.grouping_of(table).map_err(external),
        }
    }

    fn element_again(&mut self) -> Result<()> {
        self.element = element_attr(&self.plot).map_err(external)?;
        Ok(())
    }

    fn bar_dir_is(&mut self, dir: &'static str) -> Result<bool> {
        match self.read(|facts| facts.bar_dir_is(dir))? {
            Ok(found) => Ok(found),
            Err(()) => {
                (|| member(&member(&self.element, "barDir")?, "val")?.eq(dir))().map_err(external)
            }
        }
    }

    fn bad_bar_dir(&mut self) -> Result<Error> {
        match self.read(|facts| facts.bad_bar_dir())? {
            Ok(found) => Ok(found),
            Err(()) => (|| {
                let py = self.element.py();
                let value = member(&member(&self.element, "barDir")?, "val")?;
                let message = PyString::new(py, core::BAD_BAR_DIR).rem(value)?;
                Ok(external(PyValueError::new_err((message.unbind(),))))
            })()
            .map_err(external),
        }
    }

    fn any(&mut self, xpath: &'static str) -> Result<bool> {
        match self.read(|facts| facts.any(xpath))? {
            Ok(found) => Ok(found),
            Err(()) => (|| self.xpath(xpath)?.is_truthy())().map_err(external),
        }
    }

    fn first_is_none(&mut self, xpath: &'static str) -> Result<bool> {
        match self.read(|facts| facts.first_is_none(xpath))? {
            Ok(found) => Ok(found),
            Err(()) => self.first_none(xpath).map_err(external),
        }
    }

    fn first_bool_val(&mut self, xpath: &'static str) -> Result<Option<bool>> {
        match self.read(|facts| facts.first_bool_val(xpath))? {
            Ok(found) => Ok(found),
            Err(()) => self.first_val(xpath).map_err(external),
        }
    }

    fn style(&mut self, xpath: &'static str) -> Result<Bound<'py, PyAny>> {
        match self.read(|facts| facts.style(xpath))? {
            Ok(found) => found
                .into_pyobject(self.element.py())
                .map(Bound::into_any)
                .map_err(|never| match never {}),
            Err(()) => (|| {
                self.xpath(xpath)?
                    .get_item(0)?
                    .call_method1("get", ("val",))
            })()
            .map_err(external),
        }
    }

    fn style_is(&mut self, style: &Bound<'py, PyAny>, value: Option<&'static str>) -> Result<bool> {
        match value {
            None => Ok(style.is_none()),
            Some(value) => style.eq(value).map_err(external),
        }
    }
}

fn differentiate(plot: Bound<'_, PyAny>, kind: PlotKind) -> PyResult<Py<PyAny>> {
    let py = plot.py();
    // The frame of an element's property below this method.
    Hops::begin().reach(py, 1)?;
    let element = element_attr(&plot)?;
    let mut facts = Facts {
        plot,
        element,
        kind,
    };
    let found =
        core::chart_type(kind, &mut facts).map_err(|error| crate::errors::to_py_err(py, error))?;
    crate::values::enum_member(py, found)
}

/// Return an instance of the appropriate subclass of _BasePlot based on the tagname of
/// *xChart*.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.plot.PlotFactory")]
#[pyo3(name = "PlotFactory", signature = (*args, **kwargs))]
fn plot_factory<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [x_chart, chart] = kit::bind!("pptx.chart.plot.PlotFactory", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    let py = args.py();
    let class = match plot_class(&x_chart) {
        Ok(class) => class,
        Err(error) if error.is_instance_of::<PyKeyError>(py) => {
            let tag = x_chart.getattr("tag")?;
            let message = PyString::new(py, core::UNSUPPORTED_PLOT).rem(tag)?;
            let new = PyValueError::new_err((message.unbind(),));
            return Err(with_context(py, new, error));
        }
        Err(error) => return Err(error),
    };
    class.call1((x_chart, chart))
}

/// `{qn("c:areaChart"): AreaPlot, ..}[xChart.tag]`, the classes being the module's globals.
fn plot_class<'py>(x_chart: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = x_chart.py();
    let module = plot_module(py)?;
    let classes = PyDict::new(py);
    for (tag, kind) in PlotKind::factory_entries() {
        if let Some(name) = kind.class_name() {
            classes.set_item(tag, module.getattr(name)?)?;
        }
    }
    classes.as_any().get_item(x_chart.getattr("tag")?)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    macro_rules! classes {
        ($($c:ident),* $(,)?) => {$(
            kit::register::<$c>(m)?;
            plain_name(&py.get_type::<$c>())?;
        )*};
    }
    classes!(
        BasePlot,
        AreaPlot,
        Area3DPlot,
        BarPlot,
        BubblePlot,
        DoughnutPlot,
        LinePlot,
        PiePlot,
        RadarPlot,
        XyPlot,
        PlotTypeInspector
    );
    kit::register_function(m, plot_factory_kit)?;
    kit::register_function_as(m, "_base_plot_categories", base_plot_categories_kit)?;
    kit::register_function_as(m, "_base_plot_series", base_plot_series_kit)
}
