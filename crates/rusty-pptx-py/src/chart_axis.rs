//! `pptx.chart.axis`: the axes, their titles, tick labels and gridlines. Each member runs
//! upstream's statements over the element members of [`ops`], which call core for a package
//! element with nothing of the user's on it and the method by name otherwise.

#[path = "chart_axis_ops.rs"]
mod ops;

use crate::kit;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyString, PyTuple};

use crate::chart_part::wrong_count;
use crate::kit::recursion::Hops;
use crate::shared::{ElementProxy, plain_name};
use crate::slide::element_attr;

/// A name `pptx.chart.axis` looks up as a module global.
fn global<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    kit::source::resolve_global(&py.import("rusty_pptx.chart.axis")?, name)
}

/// `bool(value) is True` uses the resolved conversion, including a module override.
fn bool_is_true(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = value.py();
    let convert = global(py, "bool")?;
    if convert.is(py.get_type::<PyBool>()) {
        return value.is_truthy();
    }
    Ok(convert.call1((value,))?.is(PyBool::new(py, true)))
}

/// `super(<name>, self).__init__(*args)`, the class looked up as upstream's global.
fn super_init(slf: &Bound<'_, PyAny>, name: &str, args: Bound<'_, PyTuple>) -> PyResult<()> {
    let py = slf.py();
    let parent = py.import("builtins")?.getattr("super")?;
    let found = parent.call1((global(py, name)?, slf))?;
    let init = found.getattr("__init__")?;
    // Past the end of the MRO `__init__` is the `super` object's own: upstream then calls a bare
    // `super()` from a method that has the `__class__` cell, which changes nothing.
    if args.is_empty() && init.getattr("__self__")?.is(&found) {
        return Ok(());
    }
    init.call1(args).map(drop)
}

/// `child.val`, or `None` when the child is.
fn val_or_none(child: Bound<'_, PyAny>) -> PyResult<Bound<'_, PyAny>> {
    if child.is_none() {
        Ok(child)
    } else {
        ops::get_attr(&child, "val")
    }
}

/// `self._element.<prop> is not None`.
fn present(slf: &Bound<'_, PyAny>, prop: &str) -> PyResult<bool> {
    Ok(!ops::get(&element_attr(slf)?, prop)?.is_none())
}

/// `get_or_add_<prop>()` when `bool(value)`, else `_remove_<prop>()`.
fn set_presence(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>, prop: &str) -> PyResult<()> {
    let on = bool_is_true(value)?;
    let element = element_attr(slf)?;
    if on {
        ops::get_or_add(&element, prop).map(drop)
    } else {
        ops::remove(&element, prop)
    }
}

fn tick_mark<'py>(slf: &Bound<'py, PyAny>, prop: &str) -> PyResult<Bound<'py, PyAny>> {
    let mark = ops::get(&element_attr(slf)?, prop)?;
    if mark.is_none() {
        global(slf.py(), "XL_TICK_MARK")?.getattr("CROSS")
    } else {
        ops::get_attr(&mark, "val")
    }
}

/// The old element goes first; `XL_TICK_MARK.CROSS` itself adds none.
fn set_tick_mark(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>, prop: &str) -> PyResult<()> {
    ops::remove(&element_attr(slf)?, prop)?;
    if value.is(&global(slf.py(), "XL_TICK_MARK")?.getattr("CROSS")?) {
        return Ok(());
    }
    ops::add(&element_attr(slf)?, prop, Some(value)).map(drop)
}

/// `self._element.scaling.<member>`.
fn scale<'py>(slf: &Bound<'py, PyAny>, names: [&str; 2]) -> PyResult<Bound<'py, PyAny>> {
    ops::bound(&ops::get(&element_attr(slf)?, "scaling")?, names)
}

/// `scaling = self._element.scaling; scaling.<member> = value`.
fn set_scale<'py>(
    slf: &Bound<'py, PyAny>,
    value: &Bound<'py, PyAny>,
    names: [&str; 2],
) -> PyResult<()> {
    let scaling = ops::get(&element_attr(slf)?, "scaling")?;
    ops::set_bound(&scaling, names, value)
}

fn remove_crossing(cross: &Bound<'_, PyAny>) -> PyResult<()> {
    ops::remove(cross, "crosses")?;
    ops::remove(cross, "crossesAt")
}

/// `value == XL_AXIS_CROSSES.CUSTOM`.
fn is_custom(value: &Bound<'_, PyAny>) -> PyResult<bool> {
    value.eq(global(value.py(), "XL_AXIS_CROSSES")?.getattr("CUSTOM")?)
}

fn unit<'py>(slf: &Bound<'py, PyAny>, prop: &str) -> PyResult<Bound<'py, PyAny>> {
    val_or_none(ops::get(&element_attr(slf)?, prop)?)
}

fn set_unit(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>, prop: &str) -> PyResult<()> {
    ops::remove(&element_attr(slf)?, prop)?;
    if value.is_none() {
        return Ok(());
    }
    ops::add(&element_attr(slf)?, prop, Some(value)).map(drop)
}

/// Base class for chart axis objects.
#[kit::pyclass(
    name = "_BaseAxis",
    module = "rusty_pptx.chart.axis",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct BaseAxis;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.axis._BaseAxis", gc)]
impl BaseAxis {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        BaseAxis
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [x_ax] = kit::bind!("pptx.chart.axis._BaseAxis.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        super_init(slf.as_any(), "_BaseAxis", PyTuple::empty(slf.py()))?;
        slf.setattr("_element", &x_ax)?;
        slf.setattr("_xAx", x_ax)
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        crate::shared::proxy_state(slf.as_any())
    }

    #[getter]
    fn axis_title<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let cls = global(slf.py(), "AxisTitle")?;
        let title = ops::get_or_add(&element_attr(slf.as_any())?, "title")?;
        construct(&cls, title, ELEMENT_PROXY)
    }

    #[getter]
    fn has_major_gridlines(slf: &Bound<'_, Self>) -> PyResult<bool> {
        present(slf.as_any(), "majorGridlines")
    }

    #[setter(has_major_gridlines)]
    fn set_has_major_gridlines(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_presence(slf.as_any(), value, "majorGridlines")
    }

    #[getter]
    fn has_minor_gridlines(slf: &Bound<'_, Self>) -> PyResult<bool> {
        present(slf.as_any(), "minorGridlines")
    }

    #[setter(has_minor_gridlines)]
    fn set_has_minor_gridlines(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_presence(slf.as_any(), value, "minorGridlines")
    }

    #[getter]
    fn has_title(slf: &Bound<'_, Self>) -> PyResult<bool> {
        present(slf.as_any(), "title")
    }

    #[setter(has_title)]
    fn set_has_title(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_presence(slf.as_any(), value, "title")
    }

    #[getter]
    fn major_tick_mark<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        tick_mark(slf.as_any(), "majorTickMark")
    }

    #[setter(major_tick_mark)]
    fn set_major_tick_mark(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_tick_mark(slf.as_any(), value, "majorTickMark")
    }

    #[getter]
    fn maximum_scale<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        scale(slf.as_any(), ["maximum", "max"])
    }

    #[setter(maximum_scale)]
    fn set_maximum_scale(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_scale(slf.as_any(), value, ["maximum", "max"])
    }

    #[getter]
    fn minimum_scale<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        scale(slf.as_any(), ["minimum", "min"])
    }

    #[setter(minimum_scale)]
    fn set_minimum_scale(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_scale(slf.as_any(), value, ["minimum", "min"])
    }

    #[getter]
    fn minor_tick_mark<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        tick_mark(slf.as_any(), "minorTickMark")
    }

    #[setter(minor_tick_mark)]
    fn set_minor_tick_mark(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_tick_mark(slf.as_any(), value, "minorTickMark")
    }

    /// `self._element.orientation == ST_Orientation.MAX_MIN`, whatever that comparison answers.
    #[getter]
    fn reverse_order<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let orientation = ops::orientation(&element_attr(slf.as_any())?)?;
        let max_min = global(slf.py(), "ST_Orientation")?.getattr("MAX_MIN")?;
        orientation.rich_compare(max_min, pyo3::basic::CompareOp::Eq)
    }

    #[setter(reverse_order)]
    fn set_reverse_order(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let member = if bool_is_true(value)? {
            "MAX_MIN"
        } else {
            "MIN_MAX"
        };
        let chosen = global(slf.py(), "ST_Orientation")?.getattr(member)?;
        ops::set_orientation(&element_attr(slf.as_any())?, &chosen)
    }

    #[getter]
    fn tick_label_position<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let position = ops::get(&element_attr(slf.as_any())?, "tickLblPos")?;
        if position.is_none() || ops::get_attr(&position, "val")?.is_none() {
            global(slf.py(), "XL_TICK_LABEL_POSITION")?.getattr("NEXT_TO_AXIS")
        } else {
            ops::get_attr(&position, "val")
        }
    }

    #[setter(tick_label_position)]
    fn set_tick_label_position(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let position = ops::get_or_add(&element_attr(slf.as_any())?, "tickLblPos")?;
        ops::set_attr(&position, "val", value)
    }

    #[getter]
    fn visible(slf: &Bound<'_, Self>) -> PyResult<bool> {
        let delete = ops::get(&element_attr(slf.as_any())?, "delete_")?;
        if delete.is_none() {
            return Ok(false);
        }
        Ok(!ops::get_attr(&delete, "val")?.is_truthy()?)
    }

    /// `value not in (True, False)` first; `not value` only once `c:delete` exists.
    #[setter(visible)]
    fn set_visible(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        if !PyTuple::new(py, [true, false])?.contains(value)? {
            let template = PyString::new(py, "assigned value must be True or False, got: %s");
            return Err(PyValueError::new_err(template.rem(value)?.unbind()));
        }
        let delete = ops::get_or_add(&element_attr(slf.as_any())?, "delete_")?;
        let hidden = !value.is_truthy()?;
        ops::set_attr(&delete, "val", PyBool::new(py, hidden).as_any())
    }
}

/// A category axis of a chart.
#[kit::pyclass(
    name = "CategoryAxis",
    module = "rusty_pptx.chart.axis",
    extends = BaseAxis,
    subclass,
    frozen,
    weakref
)]
pub struct CategoryAxis;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.axis.CategoryAxis", gc)]
impl CategoryAxis {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BaseAxis).add_subclass(CategoryAxis)
    }

    #[getter]
    fn category_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        global(slf.py(), "XL_CATEGORY_TYPE")?.getattr("CATEGORY_SCALE")
    }
}

/// A date axis of a chart.
#[kit::pyclass(
    name = "DateAxis",
    module = "rusty_pptx.chart.axis",
    extends = BaseAxis,
    subclass,
    frozen,
    weakref
)]
pub struct DateAxis;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.axis.DateAxis", gc)]
impl DateAxis {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BaseAxis).add_subclass(DateAxis)
    }

    #[getter]
    fn category_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        global(slf.py(), "XL_CATEGORY_TYPE")?.getattr("TIME_SCALE")
    }
}

/// An axis having continuous (as opposed to discrete) values.
#[kit::pyclass(
    name = "ValueAxis",
    module = "rusty_pptx.chart.axis",
    extends = BaseAxis,
    subclass,
    frozen,
    weakref
)]
pub struct ValueAxis;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.axis.ValueAxis", gc)]
impl ValueAxis {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(BaseAxis).add_subclass(ValueAxis)
    }

    #[getter]
    fn crosses<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let crosses = ops::get(&slf.getattr("_cross_xAx")?, "crosses")?;
        if crosses.is_none() {
            global(slf.py(), "XL_AXIS_CROSSES")?.getattr("CUSTOM")
        } else {
            ops::get_attr(&crosses, "val")
        }
    }

    /// Writes on the crossing axis; `value == CUSTOM` is asked before the old elements go and
    /// again after.
    #[setter(crosses)]
    fn set_crosses(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let cross = slf.getattr("_cross_xAx")?;
        if is_custom(value)? && !ops::get(&cross, "crossesAt")?.is_none() {
            return Ok(());
        }
        remove_crossing(&cross)?;
        if is_custom(value)? {
            ops::add(&cross, "crossesAt", Some(PyFloat::new(py, 0.0).as_any())).map(drop)
        } else {
            ops::add(&cross, "crosses", Some(value)).map(drop)
        }
    }

    #[getter]
    fn crosses_at<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        val_or_none(ops::get(&slf.getattr("_cross_xAx")?, "crossesAt")?)
    }

    #[setter(crosses_at)]
    fn set_crosses_at(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let cross = slf.getattr("_cross_xAx")?;
        remove_crossing(&cross)?;
        if value.is_none() {
            return Ok(());
        }
        ops::add(&cross, "crossesAt", Some(value)).map(drop)
    }

    #[getter]
    fn major_unit<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        unit(slf.as_any(), "majorUnit")
    }

    #[setter(major_unit)]
    fn set_major_unit(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_unit(slf.as_any(), value, "majorUnit")
    }

    #[getter]
    fn minor_unit<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        unit(slf.as_any(), "minorUnit")
    }

    #[setter(minor_unit)]
    fn set_minor_unit(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_unit(slf.as_any(), value, "minorUnit")
    }

    /// The axis of the same plot area whose `c:axId` is this one's `c:crossAx`.
    #[getter]
    #[allow(non_snake_case)]
    fn _cross_xAx<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let cross_ax = ops::get(&element_attr(slf.as_any())?, "crossAx")?;
        let id = ops::get_attr(&cross_ax, "val")?;
        let template = "(../c:catAx | ../c:valAx | ../c:dateAx)/c:axId[@val=\"%d\"]";
        let expr = PyString::new(slf.py(), template).rem(id)?;
        element_attr(slf.as_any())?
            .call_method1("xpath", (expr,))?
            .get_item(0)?
            .call_method0("getparent")
    }
}

/// Provides properties for manipulating axis title.
#[kit::pyclass(
    name = "AxisTitle",
    module = "rusty_pptx.chart.axis",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct AxisTitle;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.axis.AxisTitle", gc)]
impl AxisTitle {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank()).add_subclass(AxisTitle)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [title] = kit::bind!("pptx.chart.axis.AxisTitle.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        super_init(slf.as_any(), "AxisTitle", PyTuple::new(slf.py(), [&title])?)?;
        slf.setattr("_title", title)
    }

    #[getter]
    fn has_text_frame(slf: &Bound<'_, Self>) -> PyResult<bool> {
        Ok(!ops::tx_rich(&slf.getattr("_title")?)?.is_none())
    }

    #[setter(has_text_frame)]
    fn set_has_text_frame(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let on = bool_is_true(value)?;
        let title = slf.getattr("_title")?;
        if on {
            ops::get_or_add_tx_rich(&title).map(drop)
        } else {
            ops::remove(&title, "tx")
        }
    }

    /// The text frame of the title, added when there is none.
    #[getter]
    fn text_frame<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let rich = ops::get_or_add_tx_rich(&slf.getattr("_title")?)?;
        global(slf.py(), "TextFrame")?.call1((rich, slf))
    }
}

/// Provides access to the properties of the major gridlines appearing on an axis.
#[kit::pyclass(
    name = "MajorGridlines",
    module = "rusty_pptx.chart.axis",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct MajorGridlines;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.axis.MajorGridlines", gc)]
impl MajorGridlines {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank()).add_subclass(MajorGridlines)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [x_ax] = kit::bind!("pptx.chart.axis.MajorGridlines.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        super_init(
            slf.as_any(),
            "MajorGridlines",
            PyTuple::new(slf.py(), [&x_ax])?,
        )?;
        slf.setattr("_xAx", x_ax)
    }
}

/// A service class providing access to formatting of axis tick mark labels.
#[kit::pyclass(
    name = "TickLabels",
    module = "rusty_pptx.chart.axis",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct TickLabels;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.chart.axis.TickLabels", gc)]
impl TickLabels {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        TickLabels
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [x_ax_elm] = kit::bind!("pptx.chart.axis.TickLabels.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        super_init(slf.as_any(), "TickLabels", PyTuple::empty(slf.py()))?;
        slf.setattr("_element", x_ax_elm)
    }

    #[getter]
    fn number_format<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let num_fmt = ops::get(&element_attr(slf.as_any())?, "numFmt")?;
        if num_fmt.is_none() {
            Ok(PyString::new(slf.py(), "General").into_any())
        } else {
            ops::get_attr(&num_fmt, "formatCode")
        }
    }

    #[setter(number_format)]
    fn set_number_format(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let num_fmt = ops::get_or_add(&element_attr(slf.as_any())?, "numFmt")?;
        ops::set_attr(&num_fmt, "formatCode", value)?;
        slf.setattr("number_format_is_linked", false)
    }

    #[getter]
    fn number_format_is_linked<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let answer = |on| PyBool::new(slf.py(), on).to_owned().into_any();
        let num_fmt = ops::get(&element_attr(slf.as_any())?, "numFmt")?;
        if num_fmt.is_none() {
            return Ok(answer(false));
        }
        if ops::get_attr(&num_fmt, "sourceLinked")?.is_none() {
            return Ok(answer(true));
        }
        ops::get_attr(&num_fmt, "sourceLinked")
    }

    #[setter(number_format_is_linked)]
    fn set_number_format_is_linked(
        slf: &Bound<'_, Self>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let num_fmt = ops::get_or_add(&element_attr(slf.as_any())?, "numFmt")?;
        ops::set_attr(&num_fmt, "sourceLinked", value)
    }

    #[getter]
    fn offset<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let offset = ops::get(&element_attr(slf.as_any())?, "lblOffset")?;
        if offset.is_none() {
            Ok(100_i32.into_pyobject(slf.py())?.into_any())
        } else {
            ops::get_attr(&offset, "val")
        }
    }

    /// Only a `c:catAx` takes one; `value == 100` is asked after the old element is gone.
    #[setter(offset)]
    fn set_offset(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let tag = element_attr(slf.as_any())?.getattr("tag")?;
        if tag.ne(global(slf.py(), "qn")?.call1(("c:catAx",))?)? {
            return Err(PyValueError::new_err("only a category axis has an offset"));
        }
        ops::remove(&element_attr(slf.as_any())?, "lblOffset")?;
        if value.eq(100)? {
            return Ok(());
        }
        let offset = ops::add(&element_attr(slf.as_any())?, "lblOffset", None)?;
        ops::set_attr(&offset, "val", value)
    }
}

/// The `__init__` of `ElementProxy`, or of a class with no base of its own.
const ONE_INIT: usize = 1;
/// A class's `__init__` and the `ElementProxy.__init__` it calls.
const ELEMENT_PROXY: usize = 2;

/// `cls(element)`, entering the `frames` Python frames upstream's constructors are, which native
/// constructors are not.
fn construct<'py>(
    cls: &Bound<'py, PyAny>,
    element: Bound<'py, PyAny>,
    frames: usize,
) -> PyResult<Bound<'py, PyAny>> {
    Hops::begin().reach(cls.py(), frames)?;
    cls.call1((element,))
}

/// What a lazy getter asks for around `cls(..)`: upstream's constructor frames, and the frame
/// of the function behind the `lazyproperty`, which CPython counts differently by version
/// (measured by the boundary comparison in `tests/chart/test_axis_binding.py`).
fn lazy_construction(py: Python<'_>, frames: usize) -> usize {
    let minor = py.version_info().minor;
    match minor {
        12 => frames,
        14.. if frames == ONE_INIT => 0,
        _ => frames + 1,
    }
}

/// `cls(self._element)` for `pptx.chart.axis.<cls>`, the class looked up first.
fn proxy_over<'py>(
    slf: &Bound<'py, PyAny>,
    cls: &str,
    frames: usize,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let cls = global(py, cls)?;
    construct(&cls, element_attr(slf)?, lazy_construction(py, frames))
}

/// The fill and line of the axis.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.axis._BaseAxis.format")]
#[pyo3(name = "format")]
fn base_axis_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    proxy_over(slf, "ChartFormat", ONE_INIT)
}

/// The major gridlines of the axis, whether or not it shows them.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.axis._BaseAxis.major_gridlines")]
#[pyo3(name = "major_gridlines")]
fn base_axis_major_gridlines<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    proxy_over(slf, "MajorGridlines", ELEMENT_PROXY)
}

/// The formatting of the tick mark labels.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.axis._BaseAxis.tick_labels")]
#[pyo3(name = "tick_labels")]
fn base_axis_tick_labels<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    proxy_over(slf, "TickLabels", ONE_INIT)
}

/// The fill and line of the title.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.axis.AxisTitle.format")]
#[pyo3(name = "format")]
fn axis_title_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    proxy_over(slf, "ChartFormat", ONE_INIT)
}

/// The line of the major gridlines, which are added when absent.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.axis.MajorGridlines.format")]
#[pyo3(name = "format")]
fn major_gridlines_format<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let gridlines = ops::get_or_add(&slf.getattr("_xAx")?, "majorGridlines")?;
    construct(&global(slf.py(), "ChartFormat")?, gridlines, ONE_INIT)
}

/// The font of the tick labels, over `a:defRPr` of the axis's `c:txPr`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.chart.axis.TickLabels.font")]
#[pyo3(name = "font")]
fn tick_labels_font<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let def_rpr = ops::def_rpr(&element_attr(slf)?)?;
    global(slf.py(), "Font")?.call1((def_rpr,))
}

/// `ST_Orientation.validate(value)`.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "validate")]
fn st_orientation_validate(cls: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = value.py();
    cls.call_method1("validate_string", (value,))?;
    let members = cls.getattr("_members")?;
    if !members.contains(value)? {
        let msg =
            crate::convert::percent_format(py, "must be one of %s, got '%s'", (members, value))?;
        return Err(PyValueError::new_err((msg.unbind(),)));
    }
    Ok(())
}

/// `ST_Orientation.from_xml(xml_value)` delegates to the receiving class.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "from_xml")]
fn st_orientation_from_xml<'py>(
    cls: &Bound<'py, PyAny>,
    xml_value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    cls.call_method1("convert_from_xml", (xml_value,))
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "convert_from_xml")]
fn st_orientation_convert_from_xml<'py>(
    cls: &Bound<'py, PyAny>,
    str_value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let _ = cls;
    Ok(str_value.clone())
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "convert_to_xml")]
fn st_orientation_convert_to_xml<'py>(
    cls: &Bound<'py, PyAny>,
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let _ = cls;
    Ok(value.clone())
}

#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "validate_string")]
fn st_orientation_validate_string<'py>(
    cls: &Bound<'py, PyAny>,
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let _ = cls;
    if value.is_instance_of::<pyo3::types::PyString>() {
        return Ok(value.clone());
    }
    let ty = crate::convert::upstream_type_str(value)?;
    Err(pyo3::exceptions::PyTypeError::new_err(format!(
        "value must be a string, got {ty}"
    )))
}

/// `ST_Orientation.to_xml(value)`: validates then converts to XML text.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "to_xml")]
fn st_orientation_to_xml<'py>(
    cls: &Bound<'py, PyAny>,
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    cls.call_method1("validate", (value,))?;
    cls.call_method1("convert_to_xml", (value,))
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
        BaseAxis,
        CategoryAxis,
        DateAxis,
        ValueAxis,
        AxisTitle,
        MajorGridlines,
        TickLabels
    );
    kit::register_function_as(m, "_base_axis_format", base_axis_format_kit)?;
    kit::register_function_as(
        m,
        "_base_axis_major_gridlines",
        base_axis_major_gridlines_kit,
    )?;
    kit::register_function_as(m, "_base_axis_tick_labels", base_axis_tick_labels_kit)?;
    kit::register_function_as(m, "_axis_title_format", axis_title_format_kit)?;
    kit::register_function_as(m, "_major_gridlines_format", major_gridlines_format_kit)?;
    kit::register_function_as(m, "_tick_labels_font", tick_labels_font_kit)?;
    kit::register_function_as(m, "_capture_axis_enums", ops::_capture_axis_enums_kit)?;
    kit::register_function_as(m, "_st_orientation_validate", st_orientation_validate_kit)?;
    kit::register_function_as(m, "_st_orientation_from_xml", st_orientation_from_xml_kit)?;
    kit::register_function_as(
        m,
        "_st_orientation_convert_from_xml",
        st_orientation_convert_from_xml_kit,
    )?;
    kit::register_function_as(
        m,
        "_st_orientation_convert_to_xml",
        st_orientation_convert_to_xml_kit,
    )?;
    kit::register_function_as(
        m,
        "_st_orientation_validate_string",
        st_orientation_validate_string_kit,
    )?;
    kit::register_function_as(m, "_st_orientation_to_xml", st_orientation_to_xml_kit)?;
    Ok(())
}
