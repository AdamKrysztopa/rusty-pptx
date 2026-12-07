//! `pptx.chart.marker.Marker`. T27c adds its members inside the block.

use crate::kit;
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple};
use rusty_pptx_core::chart::marker::Marker as CoreMarker;
use rusty_pptx_core::oxml::schema_generated::ENUMS;

use crate::dml::{ecall, eget, eset};
use crate::element::{enum_val_from_py, int_val_from_py, wrap, write_answered};
use crate::shared::{ElementProxy, plain_name};
use crate::slide::{element_attr, ours};

/// Represents a data point marker, such as a diamond or circle, on a line-type chart.
#[kit::pyclass(
    name = "Marker",
    module = "rusty_pptx.chart.marker",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct Marker;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.marker.Marker", gc)]
impl Marker {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank()).add_subclass(Marker)
    }

    /// The size of the marker in points, or |None| when no `c:size` is set.
    #[getter]
    fn size<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = ours(&element) else {
            let marker = eget(&element, "marker")?;
            return if marker.is_none() {
                Ok(marker)
            } else {
                eget(&marker, "size_val")
            };
        };
        match el.get().read(py, |doc, n| CoreMarker(n).size(doc))? {
            Some(size) => kit::text::int_to_py(py, size),
            None => Ok(py.None().into_bound(py)),
        }
    }

    #[setter(size)]
    fn set_size(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = ours(&element) else {
            let marker = ecall(&element, "get_or_add_marker")?;
            ecall(&marker, "_remove_size")?;
            if value.is_none() {
                return Ok(());
            }
            let size = ecall(&marker, "_add_size")?;
            return eset(&size, "val", value);
        };
        let add = !value.is_none();
        let Some(size) = el
            .get()
            .write(py, move |doc, n| CoreMarker(n).begin_size(doc, add))?
        else {
            return Ok(());
        };
        let value = if !value.is_exact_instance_of::<pyo3::types::PyInt>()
            && value.is_instance(&py.import("numbers")?.getattr("Integral")?)?
        {
            if value.lt(2)? || value.gt(72)? {
                let msg = crate::convert::percent_format(
                    py,
                    "value must be in range 2 to 72 inclusive, got %d",
                    value,
                )?;
                return Err(pyo3::exceptions::PyValueError::new_err((msg.unbind(),)));
            }
            int_val_from_py(value, |_| Ok(()))?
        } else {
            int_val_from_py(value, CoreMarker::check_size)?
        };
        write_answered(py, size, move |doc, size| {
            CoreMarker::finish_size(doc, size, &value)
        })
    }

    /// The marker style, a member of `XL_MARKER_STYLE`, or |None| when no `c:symbol` is set.
    #[getter]
    fn style<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = ours(&element) else {
            let marker = eget(&element, "marker")?;
            return if marker.is_none() {
                Ok(marker)
            } else {
                eget(&marker, "symbol_val")
            };
        };
        match el.get().read(py, |doc, n| CoreMarker(n).style(doc))? {
            Some(member) => {
                let cls = ENUMS
                    .iter()
                    .find(|e| e.name == "XL_MARKER_STYLE")
                    .ok_or_else(|| {
                        PyRuntimeError::new_err("no enum class named XL_MARKER_STYLE")
                    })?;
                crate::values::xml_enum_member(py, cls, member)
            }
            None => Ok(py.None().into_bound(py)),
        }
    }

    #[setter(style)]
    fn set_style(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = ours(&element) else {
            let marker = ecall(&element, "get_or_add_marker")?;
            ecall(&marker, "_remove_symbol")?;
            if value.is_none() {
                return Ok(());
            }
            let symbol = ecall(&marker, "_add_symbol")?;
            return eset(&symbol, "val", value);
        };
        let add = !value.is_none();
        let Some(symbol) = el
            .get()
            .write(py, move |doc, n| CoreMarker(n).begin_style(doc, add))?
        else {
            return Ok(());
        };
        let value = enum_val_from_py(py, "rusty_pptx.enum.chart", "XL_MARKER_STYLE", value)?;
        write_answered(py, symbol, move |doc, symbol| {
            CoreMarker::finish_style(doc, symbol, &value)
        })
    }
}

/// |ChartFormat| instance for this marker, providing access to the visual properties of the
/// marker such as fill and line. Creates the `c:marker` element when it is absent.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.marker.Marker.format")]
#[pyo3(name = "format")]
fn marker_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    let marker = match ours(&element) {
        Some(el) => {
            let node = el
                .get()
                .write(py, |doc, n| CoreMarker(n).format_target(doc))?;
            wrap(py, &el.get().loc(), node)?
        }
        None => ecall(&element, "get_or_add_marker")?,
    };
    py.import("rusty_pptx.chart.marker")?
        .getattr("ChartFormat")?
        .call1((marker,))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Marker>(m)?;
    kit::register_function_as(m, "_marker_format", marker_format_kit)?;
    plain_name(&m.py().get_type::<Marker>())
}
