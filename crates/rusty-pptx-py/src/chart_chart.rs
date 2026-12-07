//! `pptx.chart.chart`: `Chart` and `_Plots`. T27b and T28c add their members inside these blocks.

use crate::kit;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyList, PySlice, PyTuple};
use rusty_pptx_core::chart::axis::AxisKind;
use rusty_pptx_core::chart::chart::{
    CATEGORY_AXIS_ORDER, Chart as CoreChart, ChartElement, NO_CATEGORY_AXIS, NO_VALUE_AXIS,
    STYLE_RANGE,
};
use rusty_pptx_core::error::Result;
use rusty_pptx_core::xml::{Document, NodeId};

use crate::chart_datalabel::{below, of_class, untouched};
use crate::chart_part::wrong_count;
use crate::chart_plot::{int_attr_text, invoke, member};
use crate::element::{Element, wrap, wrap_opt};
use crate::kit::recursion::Hops;
use crate::shared::{ElementProxy, PartElementProxy, plain_name};
use crate::slide::ours;

fn chart_module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    py.import("rusty_pptx.chart.chart")
}

/// `write` on the chart over `space`, `None` when it is not a `c:chartSpace` element.
fn chart_write<'py, R: crate::answer::Answer + Send>(
    space: &Bound<'py, PyAny>,
    write: impl FnOnce(&mut Document, CoreChart) -> Result<R> + Send,
) -> PyResult<Option<(Bound<'py, Element>, R)>> {
    let Some(el) = ours(space) else {
        return Ok(None);
    };
    let written = el.get().write(space.py(), move |doc, n| {
        CoreChart::of_element(doc, n)?
            .map(|chart| write(doc, chart))
            .transpose()
    })?;
    Ok(written.map(|value| (el, value)))
}

/// [`chart_write`] for a read.
fn chart_read<'py, R: crate::answer::Answer + Send>(
    space: &Bound<'py, PyAny>,
    read: impl FnOnce(&Document, CoreChart) -> Result<R> + Send,
) -> PyResult<Option<(Bound<'py, Element>, R)>> {
    let Some(el) = ours(space) else {
        return Ok(None);
    };
    let found = el.get().read(space.py(), move |doc, n| {
        CoreChart::of_element(doc, n)?
            .map(|chart| read(doc, chart))
            .transpose()
    })?;
    Ok(found.map(|value| (el, value)))
}

/// The element `read` names in the chart over `space`, wrapped; `None` for a foreign element.
fn chart_child<'py>(
    space: &Bound<'py, PyAny>,
    read: impl FnOnce(&Document, CoreChart) -> Result<NodeId> + Send,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    chart_read(space, read)?
        .map(|(el, node)| wrap(space.py(), &el.get().loc(), node))
        .transpose()
}

/// `super(<name>, slf).__init__(*args)`, naming whatever `rusty_pptx.chart.chart` holds under
/// `name` when the call runs.
pub(crate) fn module_super_init(
    slf: &Bound<'_, PyAny>,
    name: &str,
    args: Bound<'_, PyTuple>,
) -> PyResult<()> {
    let py = slf.py();
    let class = chart_module(py)?.getattr(name)?;
    py.import("builtins")?
        .getattr("super")?
        .call1((class, slf))?
        .call_method1("__init__", args)
        .map(drop)
}

/// `_Plots.__init__`'s `super(_Plots, self).__init__()`. With `object` under that name the
/// lookup ends at `super`'s own `__init__`, which without arguments reads the class and `self`
/// of upstream's frame; there is no such frame here, so the same object is made directly.
fn plots_super_init(slf: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = slf.py();
    if !chart_module(py)?
        .getattr("_Plots")?
        .is(py.get_type::<PyAny>())
    {
        return module_super_init(slf, "_Plots", PyTuple::empty(py));
    }
    let own = crate::kit::mixin::registered::<Plots>(py)?;
    py.import("builtins")?
        .getattr("super")?
        .call1((own, slf))
        .map(drop)
}

/// The element `find` answers in `el`'s document, wrapped. It is pinned in the lock entry that
/// finds it, so it follows the node wherever Python code run afterwards moves it.
pub(crate) fn found<'py>(
    el: &Bound<'py, Element>,
    find: impl FnOnce(&Document, NodeId) -> Result<Option<NodeId>> + Send,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let py = el.py();
    let (loc, found) = el.get().read_at(py, find)?;
    wrap_opt(py, &loc, found)
}

/// [`found`] for an element `make` answers by writing.
pub(crate) fn made<'py>(
    el: &Bound<'py, Element>,
    make: impl FnOnce(&mut Document, NodeId) -> Result<NodeId> + Send,
) -> PyResult<Bound<'py, Element>> {
    let py = el.py();
    let node = el.get().write(py, make)?;
    let wrapped = wrap(py, &el.get().loc(), node)?;
    Ok(wrapped.cast_into::<Element>()?)
}

/// `space.chart`, the element the title and legend members work on.
fn c_chart<'py>(space: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let Some(el) = of_class(space, "CT_ChartSpace")? else {
        return space.getattr("chart");
    };
    found(&el, |doc, n| {
        CoreChart(n).chart_element(doc).map(|chart| Some(chart.0))
    })?
    .ok_or_else(wrong_count)
}

/// `element.get_or_add_title()`. On a `c:chartSpace` that is upstream's
/// `self.chart.get_or_add_title()`, and the `c:chart` may carry a method of its own.
fn get_or_add_title<'py>(element: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = element.py();
    if of_class(element, "CT_ChartSpace")?.is_none() {
        return element.call_method0("get_or_add_title");
    }
    let chart = c_chart(element)?;
    let Some(el) = of_class(&chart, "CT_Chart")? else {
        // `CT_ChartSpace.get_or_add_title`.
        return below(py, 1, || chart.call_method0("get_or_add_title"));
    };
    Ok(made(&el, |doc, n| ChartElement(n).title_target(doc))?.into_any())
}

fn axis_names(kind: AxisKind) -> (&'static str, &'static str) {
    match kind {
        AxisKind::Category => ("catAx_lst", "CategoryAxis"),
        AxisKind::Date => ("dateAx_lst", "DateAxis"),
        AxisKind::Value => ("valAx_lst", "ValueAxis"),
    }
}

/// A chart.
#[kit::pyclass(
    name = "Chart",
    module = "rusty_pptx.chart.chart",
    extends = PartElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct Chart;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.chart.Chart", gc)]
impl Chart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(PartElementProxy::blank())
            .add_subclass(Chart)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [chart_space, chart_part] =
            kit::bind!("pptx.chart.chart.Chart.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        // Upstream's `__init__` frame, under `super().__init__` and a `_chartSpace` setter.
        // When `Chart` in `rusty_pptx.chart.chart` is untouched, `super().__init__` runs native
        // `PartElementProxy.__init__` (which takes its own `Reentry`), so hold the extra hop only
        // across `_chartSpace` to avoid double-charging `Chart.__init__` on `PartElementProxy`.
        let mut frame = Hops::begin();
        if !chart_module(py)?
            .getattr("Chart")?
            .is(py.get_type::<Chart>())
        {
            frame.hop(py)?;
        }
        module_super_init(
            slf.as_any(),
            "Chart",
            PyTuple::new(py, [&chart_space, &chart_part])?,
        )?;
        if frame.count() == 0 {
            frame.hop(py)?;
        }
        slf.setattr("_chartSpace", chart_space)
    }

    /// The category axis of this chart. In the case of an XY or Bubble chart, this is the X axis.
    /// Raises |ValueError| if no category axis is defined (as is the case for a pie chart, for
    /// example).
    #[getter]
    fn category_axis<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        for kind in CATEGORY_AXIS_ORDER {
            let (list, class) = axis_names(kind);
            let space = slf.getattr("_chartSpace")?;
            if let Some(el) = of_class(&space, "CT_ChartSpace")? {
                let first = found(&el, move |doc, n| {
                    Ok(CoreChart(n).axes(doc, kind)?.first().copied())
                })?;
                let Some(axis) = first else {
                    continue;
                };
                let class = chart_module(py)?.getattr(class)?;
                return class.call1((axis,));
            }
            let axes = space.getattr(list)?;
            if axes.is_truthy()? {
                let class = chart_module(py)?.getattr(class)?;
                return class.call1((axes.get_item(0)?,));
            }
        }
        Err(PyValueError::new_err(NO_CATEGORY_AXIS))
    }

    /// A |ChartTitle| object providing access to title properties.
    ///
    /// Calling this property is destructive in the sense it adds a chart title element
    /// (`c:title`) to the chart XML if one is not already present. Use :attr:`has_title` to test
    /// for presence of a chart title non-destructively.
    #[getter]
    fn chart_title<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let class = chart_module(slf.py())?.getattr("ChartTitle")?;
        let element = slf.getattr("_element")?;
        class.call1((get_or_add_title(&element)?,))
    }

    /// Read/write boolean, |True| if the chart has a legend. Assigning |True| causes a legend to
    /// be added to the chart if it doesn't already have one. Assigning False removes any existing
    /// legend definition along with any existing legend settings.
    #[getter]
    fn has_legend<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let space = slf.getattr("_chartSpace")?;
        let Some(el) = of_class(&space, "CT_ChartSpace")? else {
            return space.getattr("chart")?.getattr("has_legend");
        };
        let found = el.get().read(py, |doc, n| CoreChart(n).has_legend(doc))?;
        Ok(PyBool::new(py, found).to_owned().into_any())
    }

    #[setter(has_legend)]
    fn set_has_legend(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let on = value.is_truthy()?;
        let chart = c_chart(&slf.getattr("_chartSpace")?)?;
        let Some(el) = of_class(&chart, "CT_Chart")? else {
            return chart.setattr("has_legend", PyBool::new(py, on).as_any());
        };
        el.get()
            .write(py, move |doc, n| ChartElement(n).set_has_legend(doc, on))
    }

    /// Read/write boolean, specifying whether this chart has a title.
    ///
    /// Assigning |True| causes a title to be added if not already present. Assigning |False|
    /// removes any existing title along with its text and settings.
    #[getter]
    fn has_title<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let space = slf.getattr("_chartSpace")?;
        let found = match of_class(&space, "CT_ChartSpace")? {
            Some(el) => el.get().read(py, |doc, n| CoreChart(n).has_title(doc))?,
            None => !space.getattr("chart")?.getattr("title")?.is_none(),
        };
        Ok(PyBool::new(py, found).to_owned().into_any())
    }

    #[setter(has_title)]
    fn set_has_title(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let chart = c_chart(&slf.getattr("_chartSpace")?)?;
        let on = value.is_truthy()?;
        let Some(el) = of_class(&chart, "CT_Chart")? else {
            if on {
                return chart.call_method0("get_or_add_title").map(drop);
            }
            chart.call_method0("_remove_title")?;
            let deleted = chart.call_method0("get_or_add_autoTitleDeleted")?;
            return deleted.setattr("val", PyBool::new(py, true).as_any());
        };
        if on {
            return el
                .get()
                .write(py, |doc, n| ChartElement(n).title_target(doc).map(drop));
        }
        let deleted = made(&el, |doc, n| ChartElement(n).delete_title(doc))?;
        if !untouched(&deleted)? {
            return deleted.setattr("val", PyBool::new(py, true).as_any());
        }
        deleted.get().write(py, ChartElement::mark_title_deleted)
    }

    /// A |Legend| object providing access to the properties of the legend for this chart.
    #[getter]
    fn legend<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let space = slf.getattr("_chartSpace")?;
        let legend = match of_class(&space, "CT_ChartSpace")? {
            Some(el) => found(&el, |doc, n| CoreChart(n).legend(doc))?
                .unwrap_or_else(|| py.None().into_bound(py)),
            None => space.getattr("chart")?.getattr("legend")?,
        };
        if legend.is_none() {
            return Ok(legend);
        }
        chart_module(py)?.getattr("Legend")?.call1((legend,))
    }

    /// The |ValueAxis| object providing access to properties of the value axis of this chart.
    /// Raises |ValueError| if the chart has no value axis.
    #[getter]
    fn value_axis<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let space = slf.getattr("_chartSpace")?;
        if let Some(el) = of_class(&space, "CT_ChartSpace")? {
            let axis = found(&el, |doc, n| CoreChart(n).value_axis(doc).map(Some))?
                .ok_or_else(wrong_count)?;
            let class = chart_module(py)?.getattr("ValueAxis")?;
            return class.call1((axis,));
        }
        let axes = space.getattr("valAx_lst")?;
        if !axes.is_truthy()? {
            return Err(PyValueError::new_err(NO_VALUE_AXIS));
        }
        let index = usize::from(axes.len()? > 1);
        let class = chart_module(py)?.getattr("ValueAxis")?;
        class.call1((axes.get_item(index)?,))
    }

    /// Read/write integer index of chart style used to format this chart. Range is from 1 to 48.
    /// Value is |None| if no explicit style has been assigned.
    #[getter]
    fn chart_style<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let space = slf.getattr("_chartSpace")?;
        if let Some((_, found)) = chart_read(&space, |doc, chart| chart.chart_style(doc))? {
            return match found {
                Some(value) => kit::text::int_to_py(py, value),
                None => Ok(py.None().into_bound(py)),
            };
        }
        let style = member(&space, "style")?;
        if style.is_none() {
            return Ok(style);
        }
        member(&style, "val")
    }

    #[setter(chart_style)]
    fn set_chart_style(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let space = slf.getattr("_chartSpace")?;
        if chart_write(&space, |doc, chart| chart.remove_style(doc))?.is_none() {
            invoke(&space, "_remove_style")?;
        }
        if value.is_none() {
            return Ok(());
        }
        let space = slf.getattr("_chartSpace")?;
        if chart_read(&space, |_, _| Ok(()))?.is_none() {
            let attrs = PyDict::new(slf.py());
            attrs.set_item("val", value)?;
            return space.call_method("_add_style", (), Some(&attrs)).map(drop);
        }
        // `_add_style`.
        let mut frames = Hops::begin();
        frames.hop(slf.py())?;
        if let Some(text) = int_attr_text(value, None, STYLE_RANGE)? {
            chart_write(&space, move |doc, chart| chart.add_style_text(doc, &text))?;
        }
        Ok(())
    }

    /// Member of :ref:`XlChartType` enumeration specifying type of this chart. If the chart has
    /// two plots, the type reported is for the first (back-most) plot. Read-only.
    #[getter]
    fn chart_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let first_plot = slf.getattr("plots")?.get_item(0)?;
        chart_module(slf.py())?
            .getattr("PlotTypeInspector")?
            .call_method1("chart_type", (first_plot,))
    }

    /// Use the categories and series values in the |ChartData| object *chart_data* to replace
    /// those in the XML and Excel worksheet for this chart.
    #[pyo3(signature = (*args, **kwargs))]
    fn replace_data(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [chart_data] = kit::bind!("pptx.chart.chart.Chart.replace_data", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let factory = chart_module(py)?.getattr("SeriesXmlRewriterFactory")?;
        let rewriter = factory.call1((slf.getattr("chart_type")?, &chart_data))?;
        let replace = rewriter.getattr("replace_series_data")?;
        replace.call1((slf.getattr("_chartSpace")?,))?;
        let update = slf.getattr("_workbook")?.getattr("update_from_xlsx_blob")?;
        update.call1((chart_data.getattr("xlsx_blob")?,)).map(drop)
    }

    /// The |ChartWorkbook| object providing access to the external chart data.
    #[getter]
    fn _workbook<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("part")?.getattr("chart_workbook")
    }
}

/// Font object controlling text format defaults for this chart.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.chart.Chart.font")]
#[pyo3(name = "font")]
fn chart_font<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let space = slf.getattr("_chartSpace")?;
    let def_r_pr = match chart_write(&space, |doc, chart| chart.font_target(doc))? {
        Some((el, node)) => wrap(py, &el.get().loc(), node)?,
        None => {
            let tx_pr = invoke(&space, "get_or_add_txPr")?;
            let paragraph = member(&tx_pr, "p_lst")?.get_item(0)?;
            let p_pr = invoke(&paragraph, "get_or_add_pPr")?;
            invoke(&p_pr, "get_or_add_defRPr")?
        }
    };
    chart_module(py)?.getattr("Font")?.call1((def_r_pr,))
}

/// The sequence of plots in this chart. A plot, called a *chart group* in the Microsoft API, is a
/// distinct sequence of one or more series depicted in a particular charting type.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.chart.Chart.plots")]
#[pyo3(name = "plots")]
fn chart_plots<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let space = slf.getattr("_chartSpace")?;
    let plot_area = match chart_child(&space, |doc, chart| chart.plot_area(doc))? {
        Some(found) => found,
        None => member(&member(&space, "chart")?, "plotArea")?,
    };
    chart_module(slf.py())?
        .getattr("_Plots")?
        .call1((plot_area, slf))
}

/// A |SeriesCollection| object containing all the series in this chart.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.chart.Chart.series")]
#[pyo3(name = "series")]
fn chart_series<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    // The class is the callee of upstream's one statement, looked up before its argument.
    let class = chart_module(slf.py())?.getattr("SeriesCollection")?;
    let space = slf.getattr("_chartSpace")?;
    let plot_area = match chart_child(&space, |doc, chart| chart.plot_area(doc))? {
        Some(found) => found,
        None => member(&space, "plotArea")?,
    };
    class.call1((plot_area,))
}

/// Sequence of |_BasePlot| subclass instances, each for one plot in a chart.
pub struct Plots;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.chart._Plots",
    py_bases = ["collections.abc.Sequence"],
    export = "_Plots",
    repr = object
)]
impl Plots {
    fn __init__(
        slf: &Bound<'_, PyAny>,
        plot_area: &Bound<'_, PyAny>,
        chart: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        plots_super_init(slf)?;
        slf.setattr("_plotArea", plot_area)?;
        slf.setattr("_chart", chart)
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        index: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let x_charts = slf.getattr("_plotArea")?.getattr("xCharts")?;
        let plot_of = |x_chart: Bound<'py, PyAny>| {
            let factory = chart_module(py)?.getattr("PlotFactory")?;
            factory.call1((x_chart, slf.getattr("_chart")?))
        };
        if index.is_instance(&py.get_type::<PySlice>())? {
            let plots = PyList::empty(py);
            for x_chart in x_charts.try_iter()? {
                plots.append(plot_of(x_chart?)?)?;
            }
            return plots.as_any().get_item(index);
        }
        plot_of(x_charts.get_item(index)?)
    }

    fn __len__(slf: &Bound<'_, PyAny>) -> PyResult<usize> {
        slf.getattr("_plotArea")?.getattr("xCharts")?.len()
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Chart>(m)?;
    plain_name(&m.py().get_type::<Chart>())?;
    kit::register_mixin::<Plots>(m)?;
    kit::register_function_as(m, "_chart_font", chart_font_kit)?;
    kit::register_function_as(m, "_chart_plots", chart_plots_kit)?;
    kit::register_function_as(m, "_chart_series", chart_series_kit)
}
