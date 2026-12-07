//! `pptx.chart.series`: the series classes. T27a adds their members inside the blocks.

use crate::kit;
use crate::kit::GcRefs;
use crate::kit::iter::{Body, IterCore};
use crate::kit::recursion::Hops;
use pyo3::exceptions::{PyKeyError, PyNotImplementedError, PyTypeError};
use pyo3::prelude::*;
use pyo3::pyclass::CompareOp;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBool, PyDict, PyFloat, PyIterator, PyList, PyString, PyTuple};
use rusty_pptx_core::chart::lexical::{Lexical, Num};
use rusty_pptx_core::chart::oxml_chart::set_bool_explicit_val;
use rusty_pptx_core::chart::oxml_series::{
    num_data_source_pt_count_val, num_data_source_pt_v_text,
};
use rusty_pptx_core::chart::series::{
    PtValue, Series as CoreSeries, SeriesKind, ValueSource, Values, index_limit, write_boolean,
};
use rusty_pptx_core::oxml::engine;
use rusty_pptx_core::oxml::schema_generated::BASEOXMLELEMENT;
use rusty_pptx_core::xml::Document;

use crate::chart_part::{super_init, wrong_count};
use crate::convert::percent_format;
use crate::element::{Element, wrap};
use crate::errors::to_py_err;
use crate::slide::{ours, with_context};

fn series_module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    py.import("rusty_pptx.chart.series")
}

/// One read of the series `element` holds, `None` when it is not a series: the caller then runs
/// upstream's statements on the element, which raises its own `AttributeError` or answers with its
/// class's own member.
fn series_read<R: crate::answer::Answer + Send>(
    py: Python<'_>,
    element: &Bound<'_, PyAny>,
    read: impl FnOnce(&Document, CoreSeries) -> rusty_pptx_core::error::Result<R> + Send,
) -> PyResult<Option<R>> {
    let Some(el) = ours(element) else {
        return Ok(None);
    };
    el.get().read(py, move |doc, n| {
        CoreSeries::of_element(doc, n)?
            .map(|series| read(doc, series))
            .transpose()
    })
}

/// [`series_read`] for a write: the element written to, and what `write` answers.
fn series_write<'py, R: crate::answer::Answer + Send>(
    element: &Bound<'py, PyAny>,
    write: impl FnOnce(&mut Document, CoreSeries) -> rusty_pptx_core::error::Result<R> + Send,
) -> PyResult<Option<(Bound<'py, Element>, R)>> {
    let Some(el) = ours(element) else {
        return Ok(None);
    };
    let written = el.get().write(element.py(), move |doc, n| {
        CoreSeries::of_element(doc, n)?
            .map(|series| write(doc, series))
            .transpose()
    })?;
    Ok(written.map(|value| (el, value)))
}

/// `self._element` (series.py:39 and its neighbours read the attribute, not the constructor's
/// argument).
fn element_of<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_element")
}

fn float_of<'py>(py: Python<'py>, lexical: &Lexical) -> PyResult<Bound<'py, PyAny>> {
    if let Some(Num::Float(f)) = lexical.plain() {
        return Ok(PyFloat::new(py, f).into_any());
    }
    let text = match &lexical.text {
        Some(t) => PyString::new(py, t).into_any(),
        None => py.None().into_bound(py),
    };
    py.get_type::<PyFloat>().call1((text,))
}

/// The tuple `values` returns: `None` at every index below the count that has no `c:pt`, a float
/// where one has. The cache is read first, in index order, so the first failing index raises.
fn values_tuple<'py>(py: Python<'py>, values: Values) -> PyResult<Bound<'py, PyAny>> {
    let Values { count, pts } = values;
    let empty = index_limit(&count) == 0;
    let count = kit::text::int_to_py(py, count)?;
    if empty {
        return Ok(PyTuple::empty(py).into_any());
    }
    let mut items = Vec::with_capacity(pts.len());
    for (idx, point) in pts {
        let item = match point {
            PtValue::Text(lexical) => float_of(py, &lexical)?,
            PtValue::MissingV(e) => return Err(to_py_err(py, e)),
        };
        items.push((idx, item));
    }
    let list = PyList::new(py, [py.None()])?
        .call_method1("__mul__", (count,))?
        .cast_into::<PyList>()?;
    for (idx, item) in items {
        list.set_item(idx as usize, item)?;
    }
    Ok(list.to_tuple().into_any())
}

/// `tuple(iter_values())` of the upstream generator over `source.pt_v(idx)`, one statement at a
/// time, for an element that is not ours.
fn foreign_values<'py>(
    py: Python<'py>,
    element: &Bound<'py, PyAny>,
    member: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let builtins = py.import("builtins")?;
    let source = element.getattr(member)?;
    if source.is_none() {
        return Ok(PyTuple::empty(py).into_any());
    }
    let range = builtins
        .getattr("range")?
        .call1((source.getattr("ptCount_val")?,))?;
    let mut items = Vec::new();
    for idx in crate::kit::iter::interruptible(&range)? {
        items.push(source.call_method1("pt_v", (idx?,))?);
    }
    Ok(PyTuple::new(py, items)?.into_any())
}

fn series_values<'py>(
    slf: &Bound<'py, PyAny>,
    src: ValueSource,
    member: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_of(slf)?;
    match series_read(py, &element, move |doc, series| series.values(doc, src))? {
        Some(values) => values_tuple(py, values),
        None => {
            let mut frames = Hops::begin();
            frames.hop(py)?;
            foreign_values(py, &element, member)
        }
    }
}

/// Base class for |BarSeries| and other data series classes.
pub struct BaseSeries;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series._BaseSeries")]
impl BaseSeries {
    fn __init__(slf: &Bound<'_, PyAny>, ser: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        super_init(
            slf,
            &crate::kit::mixin::registered::<BaseSeries>(py)?,
            PyTuple::empty(py),
        )?;
        slf.setattr("_element", ser)?;
        slf.setattr("_ser", ser)
    }

    /// The zero-based integer index of this series as reported in its `c:ser/c:idx` element.
    #[getter]
    fn index<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_of(slf)?;
        match series_read(py, &element, |doc, series| series.index(doc))? {
            Some(index) => kit::text::int_to_py(py, index),
            None => element.getattr("idx")?.getattr("val"),
        }
    }

    /// The string label given to this series, appears as the title of the column for this series
    /// in the Excel worksheet. It also appears as the label for this series in the legend.
    #[getter]
    fn name<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_of(slf)?;
        let Some(el) = ours(&element) else {
            let names = element.call_method1("xpath", ("./c:tx//c:pt/c:v/text()",))?;
            return if names.is_truthy()? {
                names.get_item(0)
            } else {
                Ok(PyString::new(py, "").into_any())
            };
        };
        let name = el.get().read(py, |doc, n| CoreSeries::new(n).name(doc))?;
        if name.is_empty() {
            return Ok(PyString::new(py, "").into_any());
        }
        // python-pptx answers the string its XPath found, an lxml smart string whose parent is
        // the `c:v` element.
        let found = element.call_method1("xpath", ("./c:tx//c:pt/c:v/text()",))?;
        if found.is_truthy()? {
            found.get_item(0)
        } else {
            Ok(PyString::new(py, &name).into_any())
        }
    }
}

/// |ChartFormat| instance for this series, providing access to shape properties such as fill and
/// line.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.series._BaseSeries.format")]
#[pyo3(name = "format")]
fn base_series_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let ser = slf.getattr("_ser")?;
    series_module(py)?.getattr("ChartFormat")?.call1((ser,))
}

/// Base class for |BarSeries| and other category chart series classes.
pub struct BaseCategorySeries;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series._BaseCategorySeries", bases = [BaseSeries])]
impl BaseCategorySeries {
    /// A sequence containing the float values for this series, in the order they appear on the
    /// chart.
    #[getter]
    fn values<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        series_values(slf, ValueSource::Val, "val")
    }
}

/// |DataLabels| object controlling data labels for this series.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.series._BaseCategorySeries.data_labels")]
#[pyo3(name = "data_labels")]
fn base_category_series_data_labels<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let ser = slf.getattr("_ser")?;
    let d_lbls = match series_write(&ser, |doc, series| series.data_labels_target(doc))? {
        Some((el, node)) => wrap(py, &el.get().loc(), node)?,
        None => ser.call_method0("get_or_add_dLbls")?,
    };
    series_module(py)?.getattr("DataLabels")?.call1((d_lbls,))
}

/// The |CategoryPoints| object providing access to individual data points in this series.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.series._BaseCategorySeries.points")]
#[pyo3(name = "points")]
fn base_category_series_points<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let ser = slf.getattr("_ser")?;
    series_module(py)?.getattr("CategoryPoints")?.call1((ser,))
}

/// A data point series belonging to an area plot.
pub struct AreaSeries;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series.AreaSeries", bases = [BaseCategorySeries])]
impl AreaSeries {}

/// A data point series belonging to a bar plot.
pub struct BarSeries;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series.BarSeries", bases = [BaseCategorySeries])]
impl BarSeries {
    /// |True| if a point having a value less than zero should appear with a fill different than
    /// those with a positive value. |False| if the fill should be the same regardless of the
    /// bar's value.
    #[getter]
    fn invert_if_negative<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_of(slf)?;
        if let Some(value) =
            series_read(py, &element, |doc, series| series.invert_if_negative(doc))?
        {
            return Ok(PyBool::new(py, value).to_owned().into_any());
        }
        let invert = element.getattr("invertIfNegative")?;
        if invert.is_none() {
            Ok(PyBool::new(py, true).to_owned().into_any())
        } else {
            invert.getattr("val")
        }
    }

    #[setter(invert_if_negative)]
    fn set_invert_if_negative(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_of(slf)?;
        reach_get_or_add(&element)?;
        let Some((el, target)) = series_write(&element, |doc, series| {
            series.invert_if_negative_target(doc)
        })?
        else {
            let invert = element.call_method0("get_or_add_invertIfNegative")?;
            return invert.setattr("val", value);
        };
        // The wrapper holds the element through `bool(value)`, which may remove or move it.
        let target = wrap(py, &el.get().loc(), target)?;
        let truthy = {
            // The frame of `CT_Boolean_Explicit.val`'s setter, which calls `bool(value)`.
            let mut frames = Hops::begin();
            frames.hop(py)?;
            value.is_truthy()?
        };
        match ours(&target) {
            Some(target) => target
                .get()
                .write(py, move |doc, n| set_bool_explicit_val(doc, n, truthy)),
            None => target.setattr("val", truthy),
        }
    }
}

/// The deepest point of upstream's `get_or_add_<child>()`, which core answers without Python: the
/// method, the child's property getter and the `qn` it calls. An element that is not ours runs the
/// Python itself.
fn reach_get_or_add(element: &Bound<'_, PyAny>) -> PyResult<()> {
    if ours(element).is_some() {
        // Counted from the setter's caller, so the setter's own frame is the first.
        Hops::begin().reach(element.py(), 4)?;
    }
    Ok(())
}

/// The comparisons of `CT_Boolean.val`'s setter, made by the interpreter on the assigned object:
/// `None` when it equals the default `True` (xmlchemy.py `OptionalAttribute`), `TypeError` when it
/// is not `in (True, False)`, else its `{True: "1", False: "0"}` spelling (`XsdBoolean`).
fn boolean_text(value: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
    let py = value.py();
    let mut frames = Hops::begin();
    // `set_attr_value`'s frame.
    frames.hop(py)?;
    let default = PyBool::new(py, true).to_owned().into_any();
    if value.rich_compare(default, CompareOp::Eq)?.is_truthy()? {
        return Ok(None);
    }
    // `to_xml`, then `validate` or `convert_to_xml`.
    frames.hop(py)?;
    frames.hop(py)?;
    if !PyTuple::new(py, [true, false])?.contains(value)? {
        let template = "only True or False (and possibly None) may be assigned, got '%s'";
        let message = percent_format(py, template, value)?;
        return Err(PyTypeError::new_err((message.unbind(),)));
    }
    let spellings = PyDict::new(py);
    spellings.set_item(true, "1")?;
    spellings.set_item(false, "0")?;
    spellings.as_any().get_item(value)?.extract().map(Some)
}

/// A data point series belonging to a pie plot.
pub struct PieSeries;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series.PieSeries", bases = [BaseCategorySeries])]
impl PieSeries {}

/// A data point series belonging to a line plot.
pub struct LineSeries;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series.LineSeries", bases = [BaseCategorySeries, MarkerMixin])]
impl LineSeries {
    /// Read/write boolean specifying whether to use curve smoothing to form the line connecting
    /// the data points in this series into a continuous curve. If |False|, a series of straight
    /// line segments are used to connect the points.
    #[getter]
    fn smooth<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_of(slf)?;
        if let Some(value) = series_read(py, &element, |doc, series| series.smooth(doc))? {
            return Ok(PyBool::new(py, value).to_owned().into_any());
        }
        let smooth = element.getattr("smooth")?;
        if smooth.is_none() {
            Ok(PyBool::new(py, true).to_owned().into_any())
        } else {
            smooth.getattr("val")
        }
    }

    #[setter(smooth)]
    fn set_smooth(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_of(slf)?;
        reach_get_or_add(&element)?;
        let Some((el, target)) = series_write(&element, |doc, series| series.smooth_target(doc))?
        else {
            let smooth = element.call_method0("get_or_add_smooth")?;
            return smooth.setattr("val", value);
        };
        // The wrapper holds the element through the comparisons, which may remove or move it.
        let target = wrap(py, &el.get().loc(), target)?;
        let spelled = boolean_text(value)?;
        match ours(&target) {
            Some(target) => target
                .get()
                .write(py, move |doc, n| write_boolean(doc, n, spelled.as_deref())),
            None => target.setattr("val", value),
        }
    }
}

/// A data point series belonging to a radar plot.
pub struct RadarSeries;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series.RadarSeries", bases = [BaseCategorySeries, MarkerMixin])]
impl RadarSeries {}

/// A data point series belonging to an XY (scatter) plot.
pub struct XySeries;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series.XySeries", bases = [BaseSeries, MarkerMixin])]
impl XySeries {
    /// Generate each float Y value in this series, in the order they appear on the chart. A value
    /// of `None` represents a missing Y value (corresponding to a blank Excel cell).
    fn iter_values<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, YValuesIter>> {
        kit::new(slf.py(), YValuesIter::new(slf.clone().unbind(), None))
    }

    /// A sequence containing the float values for this series, in the order they appear on the
    /// chart.
    #[getter]
    fn values<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let method = slf.getattr("iter_values")?;
        let tuple = py.import("builtins")?.getattr("tuple")?;
        if !is_native_iter_values(slf, &method)? {
            return tuple.call1((method.call0()?,));
        }
        let element = {
            // Upstream reads `_element` inside the generator's frame.
            let mut frames = Hops::begin();
            frames.hop(py)?;
            element_of(slf)?
        };
        let read = series_read(py, &element, |doc, series| {
            series.values(doc, ValueSource::YVal)
        })?;
        match read {
            Some(values) => values_tuple(py, values),
            None => {
                let series = slf.clone().unbind();
                let generator = kit::new(py, YValuesIter::new(series, Some(element.unbind())))?;
                tuple.call1((generator,))
            }
        }
    }
}

/// `XySeries.iter_values` as the module is built with it, whatever the class holds later.
static ITER_VALUES: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// Whether `method`, what `self.iter_values` resolved to, is the shipped `XySeries.iter_values`
/// bound to this series. Two bound built-in methods are equal when they hold the same object and
/// function, so no user code runs in the comparison.
fn is_native_iter_values(slf: &Bound<'_, PyAny>, method: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = slf.py();
    let Some(shipped) = ITER_VALUES.get(py) else {
        return Ok(false);
    };
    let native = shipped.bind(py).call_method1("__get__", (slf,))?;
    Ok(method.get_type().is(native.get_type()) && method.eq(&native)?)
}

/// The frame of upstream's `XySeries.iter_values` generator: nothing runs before the first
/// `next()`, which reads `yVal` and `ptCount_val` once; each later one reads the value at the next
/// index, so an edit between two `next()` calls is seen.
#[derive(GcRefs)]
struct YValuesBody {
    slf: Py<PyAny>,
    /// `self._element` when `values` has read it already.
    element: Option<Py<PyAny>>,
    y_val: Option<Py<PyAny>>,
    range: Option<Py<PyIterator>>,
    #[gc(skip)]
    started: bool,
    #[gc(skip)]
    next: u64,
    #[gc(skip)]
    limit: u64,
}

impl YValuesBody {
    fn start(&mut self, py: Python<'_>) -> PyResult<bool> {
        let element = match self.element.take() {
            Some(element) => element.into_bound(py),
            None => element_of(self.slf.bind(py))?,
        };
        let found = series_write(&element, |doc, series| {
            series.value_source(doc, ValueSource::YVal)
        })?;
        let (y_val, typed) = match found {
            Some((el, Some(node))) => (wrap(py, &el.get().loc(), node)?, true),
            Some((_, None)) => return Ok(false),
            None => {
                let y_val = element.getattr("yVal")?;
                if y_val.is_none() {
                    return Ok(false);
                }
                (y_val, false)
            }
        };
        match ours(&y_val).filter(|_| typed) {
            Some(source) => {
                let count = source.get().read(py, num_data_source_pt_count_val)?;
                kit::text::int_to_py(py, count.clone())?;
                self.limit = index_limit(&count);
            }
            None => {
                let count = y_val.getattr("ptCount_val")?;
                let range = py.import("builtins")?.getattr("range")?.call1((count,))?;
                self.range = Some(range.try_iter()?.unbind());
            }
        }
        self.y_val = Some(y_val.unbind());
        Ok(true)
    }
}

impl Body for YValuesBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        if !self.started {
            self.started = true;
            if !self.start(py)? {
                return Ok(None);
            }
        }
        let Some(y_val) = self.y_val.as_ref().map(|y| y.bind(py).clone()) else {
            return Ok(None);
        };
        if let Some(range) = &self.range {
            let Some(idx) = range.bind(py).clone().next() else {
                return Ok(None);
            };
            return Ok(Some(y_val.call_method1("pt_v", (idx?,))?.unbind()));
        }
        if self.next >= self.limit {
            return Ok(None);
        }
        let idx = self.next;
        self.next += 1;
        let Some(source) = ours(&y_val) else {
            return Ok(Some(y_val.call_method1("pt_v", (idx,))?.unbind()));
        };
        let text = idx.to_string();
        let value = source
            .get()
            .read(py, move |doc, n| num_data_source_pt_v_text(doc, n, &text))?;
        Ok(Some(match value {
            Some(lexical) => float_of(py, &lexical)?.unbind(),
            None => py.None(),
        }))
    }
}

#[kit::pyclass(name = "generator", module = "builtins", frozen, weakref)]
pub struct YValuesIter {
    core: IterCore,
}

impl YValuesIter {
    fn new(slf: Py<PyAny>, element: Option<Py<PyAny>>) -> YValuesIter {
        YValuesIter {
            core: IterCore::named(
                YValuesBody {
                    slf,
                    element,
                    y_val: None,
                    range: None,
                    started: false,
                    next: 0,
                    limit: 0,
                },
                "iter_values",
                "XySeries.iter_values",
            ),
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl YValuesIter {}

/// The |XyPoints| object providing access to individual data points in this series.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.series.XySeries.points")]
#[pyo3(name = "points")]
fn xy_series_points<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let ser = slf.getattr("_ser")?;
    series_module(py)?.getattr("XyPoints")?.call1((ser,))
}

/// A data point series belonging to a bubble plot.
pub struct BubbleSeries;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series.BubbleSeries", bases = [XySeries])]
impl BubbleSeries {}

/// The |BubblePoints| object providing access to individual data point objects used to discover
/// and adjust the formatting and data labels of a data point.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.series.BubbleSeries.points")]
#[pyo3(name = "points")]
fn bubble_series_points<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let ser = slf.getattr("_ser")?;
    series_module(py)?.getattr("BubblePoints")?.call1((ser,))
}

/// A sequence of |Series| objects, in the order of their `c:order` values.
pub struct SeriesCollection;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.series.SeriesCollection",
    py_bases = ["collections.abc.Sequence"],
    export = "SeriesCollection",
    repr = object
)]
impl SeriesCollection {
    fn __init__(slf: &Bound<'_, PyAny>, parent_elm: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let class = crate::kit::mixin::registered::<SeriesCollection>(py)?;
        crate::chart_part::super_init(slf, &class, pyo3::types::PyTuple::empty(py))?;
        slf.setattr("_element", parent_elm)
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        index: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_of(slf)?;
        let sers = sers_of(&element)?;
        let ser = sers.get_item(index)?;
        series_module(py)?.getattr("_SeriesFactory")?.call1((ser,))
    }

    fn __len__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_of(slf)?;
        let Some(el) = ours(&element) else {
            let len = element.getattr("sers")?.len()?;
            return Ok(len.into_pyobject(py)?.into_any());
        };
        let len = el.get().read(py, |doc, n| {
            rusty_pptx_core::shapes::registered(doc, n, "sers")?;
            match engine::call_ref(doc, n, BASEOXMLELEMENT, "sers")? {
                engine::Ret::Nodes(nodes) => Ok(nodes.len()),
                _ => Ok(0),
            }
        })?;
        Ok(len.into_pyobject(py)?.into_any())
    }
}

/// `self._element.sers`, a tuple on either arm.
fn sers_of<'py>(element: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = element.py();
    let sers = crate::dml::eget(element, "sers")?;
    if ours(element).is_some() {
        return py.import("builtins")?.getattr("tuple")?.call1((sers,));
    }
    Ok(sers)
}

/// Return an instance of the appropriate subclass of _BaseSeries based on the xChart element
/// *ser* appears in.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.series._SeriesFactory")]
#[pyo3(name = "_SeriesFactory", signature = (*args, **kwargs))]
fn series_factory<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [ser] = kit::bind!("pptx.chart.series._SeriesFactory", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    let class = match ours(&ser) {
        Some(el) => {
            let kind = el.get().read(py, SeriesKind::factory)?;
            series_module(py)?.getattr(kind.class_name())?
        }
        None => series_class_for(&ser.call_method0("getparent")?.getattr("tag")?)?,
    };
    class.call1((ser,))
}

/// `{qn("c:areaChart"): AreaSeries, ...}[tag]` inside upstream's `try`, whose `except KeyError`
/// raises `NotImplementedError` (series.py:243-256): the interpreter hashes and compares `tag`.
fn series_class_for<'py>(tag: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = tag.py();
    let lookup = || -> PyResult<Bound<'py, PyAny>> {
        let module = series_module(py)?;
        let classes = PyDict::new(py);
        for (x_chart, kind) in SeriesKind::factory_entries() {
            classes.set_item(x_chart, module.getattr(kind.class_name())?)?;
        }
        classes.as_any().get_item(tag)
    };
    lookup().map_err(|error| {
        if !error.is_instance_of::<PyKeyError>(py) {
            return error;
        }
        let template = "series class for %s not yet implemented";
        let raised = match percent_format(py, template, tag) {
            Ok(message) => PyNotImplementedError::new_err((message.unbind(),)),
            Err(failed) => failed,
        };
        with_context(py, raised, error)
    })
}

/// Mixin class providing `.marker` property for line-type series.
pub struct MarkerMixin;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.chart.series._MarkerMixin", export = "_MarkerMixin", repr = object)]
impl MarkerMixin {}

/// The |Marker| instance for this series, providing access to data point marker properties such
/// as fill and line.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.series._MarkerMixin.marker")]
#[pyo3(name = "marker")]
fn marker_mixin_marker<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let ser = slf.getattr("_ser")?;
    series_module(py)?.getattr("Marker")?.call1((ser,))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    // A mixin is registered after the classes it names as bases.
    kit::register_mixin::<BaseSeries>(m)?;
    kit::register_mixin::<BaseCategorySeries>(m)?;
    kit::register_mixin::<MarkerMixin>(m)?;
    kit::register_mixin::<AreaSeries>(m)?;
    kit::register_mixin::<BarSeries>(m)?;
    kit::register_mixin::<PieSeries>(m)?;
    kit::register_mixin::<LineSeries>(m)?;
    kit::register_mixin::<RadarSeries>(m)?;
    kit::register_mixin::<XySeries>(m)?;
    kit::register_mixin::<BubbleSeries>(m)?;
    kit::register::<YValuesIter>(m)?;
    let shipped = crate::kit::mixin::registered::<XySeries>(py)?.getattr("iter_values")?;
    // A second import of the module records the same object.
    let _ = ITER_VALUES.set(py, shipped.unbind());
    kit::register_mixin::<SeriesCollection>(m)?;
    kit::register_function(m, series_factory_kit)?;
    kit::register_function_as(m, "_base_series_format", base_series_format_kit)?;
    kit::register_function_as(
        m,
        "_base_category_series_data_labels",
        base_category_series_data_labels_kit,
    )?;
    kit::register_function_as(
        m,
        "_base_category_series_points",
        base_category_series_points_kit,
    )?;
    kit::register_function_as(m, "_xy_series_points", xy_series_points_kit)?;
    kit::register_function_as(m, "_bubble_series_points", bubble_series_points_kit)?;
    kit::register_function_as(m, "_marker_mixin_marker", marker_mixin_marker_kit)?;
    Ok(())
}
