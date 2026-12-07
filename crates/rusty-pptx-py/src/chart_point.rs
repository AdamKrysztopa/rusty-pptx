//! `pptx.chart.point`: `Point` and the point sequences. T27a adds their members inside the blocks.

use crate::kit;
use pyo3::exceptions::PyIndexError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyInt, PyTuple};
use rusty_pptx_core::chart::oxml_series::PtCount;
use rusty_pptx_core::chart::point::{Points, PointsKind};

use crate::chart_part::{super_init, wrong_count};
use crate::element::wrap;
use crate::shared::plain_name;
use crate::slide::ours;

fn point_module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    py.import("rusty_pptx.chart.point")
}

/// `min(...)` of the counts of the sources a sequence takes its length from, in upstream's order,
/// `self._ser` read once for each. The result is the Python int itself: `len()` applies CPython's
/// own checks to it.
fn points_len<'py>(slf: &Bound<'py, PyAny>, kind: PointsKind) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let mut counts = Vec::new();
    for &which in kind.sources() {
        counts.push(count_of(&slf.getattr("_ser")?, which)?);
    }
    if counts.len() == 1 {
        return Ok(counts.into_iter().next().expect("one count"));
    }
    py.import("builtins")?
        .getattr("min")?
        .call1(PyTuple::new(py, counts)?)
}

/// `ser.<source>_ptCount_val`, from core when `ser` is a series element, else by name.
fn count_of<'py>(ser: &Bound<'py, PyAny>, which: PtCount) -> PyResult<Bound<'py, PyAny>> {
    let py = ser.py();
    if let Some(el) = ours(ser)
        && let Some(count) = el
            .get()
            .read(py, move |doc, n| Points { ser: n }.count(doc, which))?
    {
        return kit::text::int_to_py(py, count);
    }
    ser.getattr(match which {
        PtCount::Cat => "cat_ptCount_val",
        PtCount::XVal => "xVal_ptCount_val",
        PtCount::YVal => "yVal_ptCount_val",
        PtCount::BubbleSize => "bubbleSize_ptCount_val",
    })
}

/// Sequence providing access to the individual data points in a series.
pub struct BasePoints;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.point._BasePoints",
    py_bases = ["collections.abc.Sequence"],
    export = "_BasePoints",
    repr = object
)]
impl BasePoints {
    fn __init__(slf: &Bound<'_, PyAny>, ser: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let class = crate::kit::mixin::registered::<BasePoints>(py)?;
        crate::chart_part::super_init(slf, &class, pyo3::types::PyTuple::empty(py))?;
        slf.setattr("_element", ser)?;
        slf.setattr("_ser", ser)
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        idx: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        if idx.lt(0)? || idx.ge(slf.call_method0("__len__")?)? {
            return Err(PyIndexError::new_err("point index out of range"));
        }
        point_module(py)?
            .getattr("Point")?
            .call1((slf.getattr("_ser")?, idx))
    }
}

/// Sequence of data points in a category chart series.
pub struct CategoryPoints;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.point.CategoryPoints",
    bases = [BasePoints],
    export = "CategoryPoints",
    repr = object
)]
impl CategoryPoints {
    fn __len__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        points_len(slf, PointsKind::Category)
    }
}

/// Sequence of data points in an XY chart series.
pub struct XyPoints;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.point.XyPoints",
    bases = [BasePoints],
    export = "XyPoints",
    repr = object
)]
impl XyPoints {
    fn __len__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        points_len(slf, PointsKind::Xy)
    }
}

/// Sequence of data points in a bubble chart series.
pub struct BubblePoints;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.chart.point.BubblePoints",
    bases = [BasePoints],
    export = "BubblePoints",
    repr = object
)]
impl BubblePoints {
    fn __len__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        points_len(slf, PointsKind::Bubble)
    }
}

/// Provides access to various properties of a data point contained in a chart.
#[kit::pyclass(
    name = "Point",
    module = "rusty_pptx.chart.point",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Point;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.point.Point", gc)]
impl Point {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        Point
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [ser, idx] = kit::bind!("pptx.chart.point.Point.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let py = slf.py();
        super_init(slf.as_any(), &py.get_type::<Point>(), PyTuple::empty(py))?;
        slf.setattr("_element", &ser)?;
        slf.setattr("_ser", ser)?;
        slf.setattr("_idx", idx)
    }
}

/// `self._ser.get_or_add_dPt_for_point(self._idx)`. The method is looked up first, so an element
/// without it raises its own `AttributeError` before `_idx` is read. On a series element an index
/// that is an exact `int` of `0..=u32::MAX` takes the typed entry; any other object goes to the
/// method, which keeps its type, formats it as `%d` and leaves a `c:dPt` behind when the value is
/// rejected.
fn d_pt_of<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let ser = slf.getattr("_ser")?;
    let method = ser.getattr("get_or_add_dPt_for_point")?;
    let idx = slf.getattr("_idx")?;
    // Of the package's elements only a series has the method.
    if let Some(el) = ours(&ser)
        && idx.is_exact_instance_of::<PyInt>()
        && let Ok(idx) = idx.extract::<u32>()
    {
        let node = el
            .get()
            .write(py, move |doc, n| Points { ser: n }.dpt_target(doc, idx))?;
        return wrap(py, &el.get().loc(), node);
    }
    method.call1((idx,))
}

/// The |DataLabel| object for this data point.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.point.Point.data_label")]
#[pyo3(name = "data_label")]
fn point_data_label<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let ser = slf.getattr("_ser")?;
    let idx = slf.getattr("_idx")?;
    point_module(py)?.getattr("DataLabel")?.call1((ser, idx))
}

/// The |ChartFormat| object providing access to the formatting of this data point.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.point.Point.format")]
#[pyo3(name = "format")]
fn point_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let d_pt = d_pt_of(slf)?;
    point_module(py)?.getattr("ChartFormat")?.call1((d_pt,))
}

/// The |Marker| instance for this data point, providing access to the visual properties of the
/// data point marker, such as fill and line.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.point.Point.marker")]
#[pyo3(name = "marker")]
fn point_marker<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let d_pt = d_pt_of(slf)?;
    point_module(py)?.getattr("Marker")?.call1((d_pt,))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_mixin::<BasePoints>(m)?;
    kit::register_mixin::<CategoryPoints>(m)?;
    kit::register_mixin::<XyPoints>(m)?;
    kit::register_mixin::<BubblePoints>(m)?;
    kit::register::<Point>(m)?;
    kit::register_function_as(m, "_point_data_label", point_data_label_kit)?;
    kit::register_function_as(m, "_point_format", point_format_kit)?;
    kit::register_function_as(m, "_point_marker", point_marker_kit)?;
    plain_name(&m.py().get_type::<Point>())
}
