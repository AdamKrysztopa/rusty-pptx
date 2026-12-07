//! `pptx.chart.legend.Legend`.

use crate::kit;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyTuple};
use rusty_pptx_core::chart::legend::{Legend as CoreLegend, default_position};
use rusty_pptx_core::oxml::pyval::PyVal;
use rusty_pptx_core::oxml::schema_generated::ENUM_XL_LEGEND_POSITION;

use crate::chart_datalabel::{
    ATTRIBUTE, ENUM_VALUE, below, held, of_class, refused_by_type, untouched,
};
use crate::chart_part::{super_init, wrong_count};
use crate::element::{enum_val_from_py, wrap};
use crate::shared::plain_name;
use crate::slide::element_attr;

/// Frames below `horz_offset = value` when `value == 0.0` is asked: the setters of `c:legend`
/// and `c:layout`.
const ZERO_TEST: usize = 2;
/// Frames below it when the value is converted: those two, the setter of `c:manualLayout`, the
/// attribute setter, `to_xml`, `convert_to_xml`.
const OFFSET_WRITE: usize = 6;

fn module(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    py.import("rusty_pptx.chart.legend")
}

/// What `c:x.val = value` writes: `str(float(value))` of an int or float, and a refusal naming
/// the type of anything else.
fn offset_value(value: &Bound<'_, PyAny>) -> PyResult<PyVal> {
    let py = value.py();
    let float = py.get_type::<PyFloat>();
    let numbers = PyTuple::new(py, [py.get_type::<PyInt>(), float.clone()])?;
    if !value.is_instance(&numbers)? {
        return refused_by_type(value);
    }
    Ok(PyVal::Float(float.call1((value,))?.extract()?))
}

/// What `c:legendPos.val = value` writes. The attribute setter asks `value == RIGHT`, its
/// default, before it asks the enum for the member.
fn position_value(value: &Bound<'_, PyAny>) -> PyResult<PyVal> {
    let py = value.py();
    let cls = &ENUM_XL_LEGEND_POSITION;
    let member = default_position().map_err(|e| crate::errors::to_py_err(py, e))?;
    let default = crate::values::xml_enum_member(py, cls, member)?;
    if below(py, ATTRIBUTE, || value.eq(&default))? {
        return Ok(PyVal::Enum { cls, member });
    }
    below(py, ENUM_VALUE, || {
        enum_val_from_py(py, "rusty_pptx.enum.chart", cls.name, value)
    })
}

/// Represents the legend in a chart.
#[kit::pyclass(
    name = "Legend",
    module = "rusty_pptx.chart.legend",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Legend;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.legend.Legend", gc)]
impl Legend {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        Legend
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [legend_elm] = kit::bind!("pptx.chart.legend.Legend.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let py = slf.py();
        super_init(slf.as_any(), &py.get_type::<Legend>(), PyTuple::empty(py))?;
        slf.setattr("_element", legend_elm)
    }

    /// The x offset of the legend's manual layout, 0.0 without one.
    #[getter]
    fn horz_offset<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = of_class(&element, "CT_Legend")? else {
            return element.getattr("horz_offset");
        };
        let offset = el.get().read(py, |doc, n| CoreLegend(n).horz_offset(doc))?;
        Ok(PyFloat::new(py, offset).into_any())
    }

    #[setter(horz_offset)]
    fn set_horz_offset(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = of_class(&element, "CT_Legend")? else {
            return element.setattr("horz_offset", value);
        };
        let layout = el
            .get()
            .write(py, |doc, n| CoreLegend(n).begin_horz_offset(doc))?;
        let layout = held(&el, layout)?;
        if !untouched(&layout)? {
            return layout.setattr("horz_offset", value);
        }
        let is_zero = below(py, ZERO_TEST, || value.eq(0.0_f64))?;
        let Some(x) = layout.get().write(py, move |doc, n| {
            CoreLegend::horz_offset_target(doc, n, is_zero)
        })?
        else {
            return Ok(());
        };
        let x = held(&layout, x)?;
        let value = below(py, OFFSET_WRITE, || offset_value(value))?;
        x.get().write(py, move |doc, n| {
            CoreLegend::finish_horz_offset(doc, n, &value)
        })
    }

    #[getter]
    fn include_in_layout<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = of_class(&element, "CT_Legend")? else {
            let overlay = element.getattr("overlay")?;
            return if overlay.is_none() {
                Ok(PyBool::new(py, true).to_owned().into_any())
            } else {
                overlay.getattr("val")
            };
        };
        let on = el
            .get()
            .read(py, |doc, n| CoreLegend(n).include_in_layout(doc))?;
        Ok(PyBool::new(py, on).to_owned().into_any())
    }

    #[setter(include_in_layout)]
    fn set_include_in_layout(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let on = if value.is_none() {
            None
        } else {
            Some(value.is_truthy()?)
        };
        let element = element_attr(slf.as_any())?;
        let Some(el) = of_class(&element, "CT_Legend")? else {
            let Some(on) = on else {
                return element.call_method0("_remove_overlay").map(drop);
            };
            let overlay = element.call_method0("get_or_add_overlay")?;
            return overlay.setattr("val", PyBool::new(py, on).as_any());
        };
        el.get().write(py, move |doc, n| {
            CoreLegend(n).set_include_in_layout(doc, on)
        })
    }

    #[getter]
    fn position<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = of_class(&element, "CT_Legend")? else {
            let pos = element.getattr("legendPos")?;
            return if pos.is_none() {
                module(py)?.getattr("XL_LEGEND_POSITION")?.getattr("RIGHT")
            } else {
                pos.getattr("val")
            };
        };
        let member = el.get().read(py, |doc, n| CoreLegend(n).position(doc))?;
        crate::values::xml_enum_member(py, &ENUM_XL_LEGEND_POSITION, member)
    }

    #[setter(position)]
    fn set_position(slf: &Bound<'_, Self>, position: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let Some(el) = of_class(&element, "CT_Legend")? else {
            let pos = element.call_method0("get_or_add_legendPos")?;
            return pos.setattr("val", position);
        };
        let pos = el
            .get()
            .write(py, |doc, n| CoreLegend(n).begin_position(doc))?;
        let pos = held(&el, pos)?;
        let value = position_value(position)?;
        pos.get().write(py, move |doc, n| {
            CoreLegend::finish_position(doc, n, &value)
        })
    }
}

/// The font of the legend, over `a:defRPr` of its `c:txPr`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.legend.Legend.font")]
#[pyo3(name = "font")]
fn legend_font<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    let def_rpr = match of_class(&element, "CT_Legend")? {
        Some(el) => {
            let node = el
                .get()
                .write(py, |doc, n| CoreLegend(n).font_target(doc))?;
            wrap(py, &el.get().loc(), node)?
        }
        None => element.getattr("defRPr")?,
    };
    module(py)?.getattr("Font")?.call1((def_rpr,))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Legend>(m)?;
    kit::register_function_as(m, "_legend_font", legend_font_kit)?;
    plain_name(&m.py().get_type::<Legend>())
}
