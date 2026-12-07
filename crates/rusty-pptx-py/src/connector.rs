//! `pptx.shapes.connector.Connector`. Every step is the Python operation upstream runs on the same
//! values, in the same order, so a number of any type, or an element that fails part-way, behaves
//! as upstream's does.

use crate::kit;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyInt, PyTuple};

use crate::dml::ecall;
use crate::shapes::{Connector, base_chain, read_member, write_member};
use crate::values::{LengthCls, length_class};

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyTypeError::new_err("argument binding returned the wrong count")
}

#[derive(Clone, Copy)]
struct Axis {
    pos: &'static str,
    size: &'static str,
    flip: &'static str,
}

const X: Axis = Axis {
    pos: "x",
    size: "cx",
    flip: "flipH",
};
const Y: Axis = Axis {
    pos: "y",
    size: "cy",
    flip: "flipV",
};

fn emu<'py>(py: Python<'py>, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    length_class(py, LengthCls::Emu)?.call1((value,))
}

fn element<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_element")
}

/// Begin and end points are the two ends of the span along an axis: the begin point is the high
/// end when the connector is flipped on that axis, the end point when it is not.
fn point<'py>(slf: &Bound<'py, PyAny>, axis: Axis, begin: bool) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let cxn_sp = element(slf)?;
    let pos = cxn_sp.getattr(axis.pos)?;
    let size = cxn_sp.getattr(axis.size)?;
    let flipped = cxn_sp.getattr(axis.flip)?.is_truthy()?;
    let value = if flipped == begin {
        pos.add(&size)?
    } else {
        pos
    };
    emu(py, &value)
}

fn set_point(
    slf: &Bound<'_, PyAny>,
    axis: Axis,
    begin: bool,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = slf.py();
    let cxn_sp = element(slf)?;
    let pos = cxn_sp.getattr(axis.pos)?;
    let size = cxn_sp.getattr(axis.size)?;
    let flipped = cxn_sp.getattr(axis.flip)?.is_truthy()?;
    let new = py.get_type::<PyInt>().call1((value,))?;
    if flipped == begin {
        let old = pos.add(&size)?;
        let dx = new.sub(&old)?.abs()?;
        if new.ge(&old)? {
            cxn_sp.setattr(axis.size, size.add(&dx)?)?;
        } else if dx.le(&size)? {
            cxn_sp.setattr(axis.size, size.sub(&dx)?)?;
        } else {
            cxn_sp.setattr(axis.flip, !begin)?;
            cxn_sp.setattr(axis.pos, &new)?;
            cxn_sp.setattr(axis.size, dx.sub(&size)?)?;
        }
    } else {
        let dx = new.sub(&pos)?.abs()?;
        if new.le(&pos)? {
            cxn_sp.setattr(axis.pos, &new)?;
            cxn_sp.setattr(axis.size, size.add(&dx)?)?;
        } else if dx.le(&size)? {
            cxn_sp.setattr(axis.pos, &new)?;
            cxn_sp.setattr(axis.size, size.sub(&dx)?)?;
        } else {
            cxn_sp.setattr(axis.flip, begin)?;
            cxn_sp.setattr(axis.pos, pos.add(&size)?)?;
            cxn_sp.setattr(axis.size, dx.sub(&size)?)?;
        }
    }
    Ok(())
}

/// `stCxn` or `endCxn` of this connector, pointed at `shape`'s connection site.
fn connect_to(
    slf: &Bound<'_, PyAny>,
    getter: &'static str,
    shape: &Bound<'_, PyAny>,
    cxn_pt_idx: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let nv_cxn_sp_pr = read_member(&element(slf)?, "nvCxnSpPr")?;
    let c_nv_cxn_sp_pr = read_member(&nv_cxn_sp_pr, "cNvCxnSpPr")?;
    let cxn = ecall(&c_nv_cxn_sp_pr, getter)?;
    write_member(&cxn, "id", &shape.getattr("shape_id")?)?;
    write_member(&cxn, "idx", cxn_pt_idx)
}

/// The coordinates of connection site `cxn_pt_idx` of `shape`: both are worked out for every
/// site, as upstream's dictionary of them is, before the index picks one.
fn move_to_site<'py>(
    slf: &Bound<'py, PyAny>,
    shape: &Bound<'py, PyAny>,
    cxn_pt_idx: &Bound<'py, PyAny>,
    names: [&str; 2],
) -> PyResult<()> {
    let py = slf.py();
    let int = py.get_type::<PyInt>();
    let x = shape.getattr("left")?;
    let y = shape.getattr("top")?;
    let cx = shape.getattr("width")?;
    let cy = shape.getattr("height")?;
    let sites = PyDict::new(py);
    sites.set_item(
        0,
        PyTuple::new(py, [int.call1((x.add(cx.div(2)?)?,))?, y.clone()])?,
    )?;
    sites.set_item(
        1,
        PyTuple::new(py, [x.clone(), int.call1((y.add(cy.div(2)?)?,))?])?,
    )?;
    sites.set_item(
        2,
        PyTuple::new(py, [int.call1((x.add(cx.div(2)?)?,))?, y.add(&cy)?])?,
    )?;
    sites.set_item(
        3,
        PyTuple::new(py, [x.add(&cx)?, int.call1((y.add(cy.div(2)?)?,))?])?,
    )?;
    let site = sites.as_any().get_item(cxn_pt_idx)?;
    let [first, second] = site
        .cast::<PyTuple>()?
        .iter()
        .collect::<Vec<_>>()
        .try_into()
        .map_err(|_| wrong_count())?;
    slf.setattr(names[0], first)?;
    slf.setattr(names[1], second)
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.connector.Connector", gc)]
impl Connector {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        base_chain().add_subclass(Connector)
    }

    /// Return the X-position of the begin point of this connector, in English Metric Units (as a
    /// |Length| object).
    #[getter]
    fn begin_x<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        point(slf.as_any(), X, true)
    }

    #[setter(begin_x)]
    fn set_begin_x(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_point(slf.as_any(), X, true, value)
    }

    /// Return the Y-position of the begin point of this connector, in English Metric Units (as a
    /// |Length| object).
    #[getter]
    fn begin_y<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        point(slf.as_any(), Y, true)
    }

    #[setter(begin_y)]
    fn set_begin_y(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_point(slf.as_any(), Y, true, value)
    }

    /// Return the X-position of the end point of this connector, in English Metric Units (as a
    /// |Length| object).
    #[getter]
    fn end_x<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        point(slf.as_any(), X, false)
    }

    #[setter(end_x)]
    fn set_end_x(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_point(slf.as_any(), X, false, value)
    }

    /// Return the Y-position of the end point of this connector, in English Metric Units (as a
    /// |Length| object).
    #[getter]
    fn end_y<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        point(slf.as_any(), Y, false)
    }

    #[setter(end_y)]
    fn set_end_y(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        set_point(slf.as_any(), Y, false, value)
    }

    /// Helper method required by |LineFormat|.
    ///
    /// The `<a:ln>` element containing the line format properties such as line color and width.
    /// |None| if no `<a:ln>` element is present.
    #[getter]
    fn ln<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&read_member(&element(slf.as_any())?, "spPr")?, "ln")
    }

    /// Member of `MSO_SHAPE_TYPE` identifying the type of this shape.
    ///
    /// Unconditionally `MSO_SHAPE_TYPE.LINE` for a `Connector` object.
    #[getter]
    fn shape_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.py()
            .import("rusty_pptx.enum.shapes")?
            .getattr("MSO_SHAPE_TYPE")?
            .getattr("LINE")
    }
}

/// The methods of `Connector` as Python functions installed on the class: upstream's are plain
/// functions, so `inspect.signature` reads `(self, shape, cxn_pt_idx)` and `self` is a keyword.
pub struct ConnectorMethods;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.shapes.connector.Connector", onto = Connector)]
impl ConnectorMethods {
    /// **EXPERIMENTAL** - *The current implementation only works properly with rectangular
    /// shapes, such as pictures and rectangles. Use with other shape types may cause unexpected
    /// visual alignment of the connected end-point and could lead to a load error if cxn_pt_idx
    /// exceeds the connection point count available on the connected shape. That said, a quick
    /// test should reveal what to expect when using this method with other shape types.*
    ///
    /// Connect the beginning of this connector to *shape* at the connection point specified by
    /// *cxn_pt_idx*. Each shape has zero or more connection points and they are identified by
    /// index, starting with 0. Generally, the first connection point of a shape is at the top
    /// center of its bounding box and numbering proceeds counter-clockwise from there. However
    /// this is only a convention and may vary, especially with non built-in shapes.
    fn begin_connect(
        slf: &Bound<'_, PyAny>,
        shape: &Bound<'_, PyAny>,
        cxn_pt_idx: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        slf.call_method1("_connect_begin_to", (shape, cxn_pt_idx))?;
        slf.call_method1("_move_begin_to_cxn", (shape, cxn_pt_idx))?;
        Ok(())
    }

    /// **EXPERIMENTAL** - *The current implementation only works properly with rectangular
    /// shapes, such as pictures and rectangles. Use with other shape types may cause unexpected
    /// visual alignment of the connected end-point and could lead to a load error if cxn_pt_idx
    /// exceeds the connection point count available on the connected shape. That said, a quick
    /// test should reveal what to expect when using this method with other shape types.*
    ///
    /// Connect the ending of this connector to *shape* at the connection point specified by
    /// *cxn_pt_idx*.
    fn end_connect(
        slf: &Bound<'_, PyAny>,
        shape: &Bound<'_, PyAny>,
        cxn_pt_idx: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        slf.call_method1("_connect_end_to", (shape, cxn_pt_idx))?;
        slf.call_method1("_move_end_to_cxn", (shape, cxn_pt_idx))?;
        Ok(())
    }

    /// Helper method required by |LineFormat|.
    fn get_or_add_ln<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        ecall(&read_member(&element(slf)?, "spPr")?, "get_or_add_ln")
    }

    /// Add or update a stCxn element for this connector that connects its begin point to the
    /// connection point of *shape* specified by *cxn_pt_idx*.
    fn _connect_begin_to(
        slf: &Bound<'_, PyAny>,
        shape: &Bound<'_, PyAny>,
        cxn_pt_idx: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        connect_to(slf, "get_or_add_stCxn", shape, cxn_pt_idx)
    }

    /// Add or update an endCxn element for this connector that connects its end point to the
    /// connection point of *shape* specified by *cxn_pt_idx*.
    fn _connect_end_to(
        slf: &Bound<'_, PyAny>,
        shape: &Bound<'_, PyAny>,
        cxn_pt_idx: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        connect_to(slf, "get_or_add_endCxn", shape, cxn_pt_idx)
    }

    /// Move the begin point of this connector to coordinates of the connection point of *shape*
    /// specified by *cxn_pt_idx*.
    fn _move_begin_to_cxn<'py>(
        slf: &Bound<'py, PyAny>,
        shape: &Bound<'py, PyAny>,
        cxn_pt_idx: &Bound<'py, PyAny>,
    ) -> PyResult<()> {
        move_to_site(slf, shape, cxn_pt_idx, ["begin_x", "begin_y"])
    }

    /// Move the end point of this connector to the coordinates of the connection point of
    /// *shape* specified by *cxn_pt_idx*.
    fn _move_end_to_cxn<'py>(
        slf: &Bound<'py, PyAny>,
        shape: &Bound<'py, PyAny>,
        cxn_pt_idx: &Bound<'py, PyAny>,
    ) -> PyResult<()> {
        move_to_site(slf, shape, cxn_pt_idx, ["end_x", "end_y"])
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Connector>(m)?;
    crate::shared::plain_name(&m.py().get_type::<Connector>())?;
    kit::install::<ConnectorMethods>(m)
}
