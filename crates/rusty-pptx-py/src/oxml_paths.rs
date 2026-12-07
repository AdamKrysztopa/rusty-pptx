//! The hand-written members of the connector and freeform elements: `CT_Connector.new_cxnSp`,
//! `CT_GroupShape.add_cxnSp` and `add_freeform_sp`, `CT_Shape.new_freeform_sp` and `add_path`,
//! `CT_Path2DList.add_path` and the `CT_Path2D` operations. Each runs the same member calls in the
//! same order as upstream, so a value that fails part-way leaves the same elements behind.

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};
use rusty_pptx_core::shapes as core;

use crate::convert::percent_format;
use crate::dml::ecall;
use crate::element::{self, Element};
use crate::kit;
use crate::oxml_hand::Hand;
use crate::oxml_shapes::engine_call;
use crate::shapes::{read_member, write_member};

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyTypeError::new_err("argument binding returned the wrong count")
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("CT_Connector", "new_cxnSp") => {
            Hand::Method("CT_Connector.new_cxnSp", |_, a, k| new_cxn_sp(a, k))
        }
        ("CT_GroupShape", "add_cxnSp") => Hand::Method("CT_GroupShape.add_cxnSp", add_cxn_sp),
        ("CT_GroupShape", "add_freeform_sp") => {
            Hand::Method("CT_GroupShape.add_freeform_sp", add_freeform_sp)
        }
        ("CT_Shape", "new_freeform_sp") => {
            Hand::Method("CT_Shape.new_freeform_sp", |_, a, k| new_freeform_sp(a, k))
        }
        ("CT_Shape", "add_path") => Hand::Method("CT_Shape.add_path", shape_add_path),
        ("CT_Path2DList", "add_path") => Hand::Method("CT_Path2DList.add_path", path_list_add_path),
        ("CT_Path2D", "add_close") => Hand::Method("CT_Path2D.add_close", add_close),
        ("CT_Path2D", "add_lnTo") => Hand::Method("CT_Path2D.add_lnTo", add_ln_to),
        ("CT_Path2D", "add_moveTo") => Hand::Method("CT_Path2D.add_moveTo", add_move_to),
        _ => return None,
    })
}

/// `f"{value}"`.
pub(crate) fn formatted(value: &Bound<'_, PyAny>) -> PyResult<String> {
    let py = value.py();
    // SAFETY: `value` is live; `PyObject_Format` returns a new reference or null with the error
    // set, and a null spec is the empty one an f-string passes.
    let text = unsafe {
        Bound::from_owned_ptr_or_err(
            py,
            pyo3::ffi::PyObject_Format(value.as_ptr(), std::ptr::null_mut()),
        )?
    };
    Ok(text.cast::<PyString>()?.to_cow()?.into_owned())
}

fn new_cxn_sp<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [id_, name, prst, x, y, cx, cy, flip_h, flip_v] = kit::bind!(
        "pptx.oxml.shapes.connector.CT_Connector.new_cxnSp",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let flip_h = flip_h.is_truthy()?;
    let flip_v = flip_v.is_truthy()?;
    let (id_, name) = (formatted(&id_)?, formatted(&name)?);
    let (x, y, cx, cy) = (
        formatted(&x)?,
        formatted(&y)?,
        formatted(&cx)?,
        formatted(&cy)?,
    );
    let prst = formatted(&prst)?;
    let xml = core::cxn_sp_xml(&core::CxnFields {
        id: &id_,
        name: &name,
        prst: &prst,
        x: &x,
        y: &y,
        cx: &cx,
        cy: &cy,
        flip_h,
        flip_v,
    });
    element::parse_xml(py, &PyString::new(py, &xml).into_any())
}

pub(crate) fn new_freeform_sp<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [shape_id, name, x, y, cx, cy] = kit::bind!(
        "pptx.oxml.shapes.autoshape.CT_Shape.new_freeform_sp",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let xml = percent_format(py, core::FREEFORM_SP_TMPL, (shape_id, name, x, y, cx, cy))?;
    element::parse_xml(py, &xml)
}

fn insert_before_ext_lst<'py>(el: &Bound<'py, Element>, child: &Bound<'py, PyAny>) -> PyResult<()> {
    el.as_any()
        .call_method1("insert_element_before", (child, "p:extLst"))
        .map(drop)
}

fn add_cxn_sp<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [id_, name, type_member, x, y, cx, cy, flip_h, flip_v] = kit::bind!(
        "pptx.oxml.shapes.groupshape.CT_GroupShape.add_cxnSp",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let prst = py
        .import("rusty_pptx.enum.shapes")?
        .getattr("MSO_CONNECTOR_TYPE")?
        .call_method1("to_xml", (type_member,))?;
    let cxn_sp = new_cxn_sp(
        &PyTuple::new(py, [id_, name, prst, x, y, cx, cy, flip_h, flip_v])?,
        None,
    )?;
    insert_before_ext_lst(el, &cxn_sp)?;
    Ok(cxn_sp)
}

fn add_freeform_sp<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [x, y, cx, cy] = kit::bind!(
        "pptx.oxml.shapes.groupshape.CT_GroupShape.add_freeform_sp",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let shape_id = engine_call(el, "_next_shape_id")?;
    let name = percent_format(py, "Freeform %d", (shape_id.sub(1)?,))?;
    let sp = new_freeform_sp(&PyTuple::new(py, [shape_id, name, x, y, cx, cy])?, None)?;
    insert_before_ext_lst(el, &sp)?;
    Ok(sp)
}

fn shape_add_path<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [w, h] = kit::bind!("pptx.oxml.shapes.autoshape.CT_Shape.add_path", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    let sp_pr = read_member(el.as_any(), "spPr")?;
    let cust_geom = read_member(&sp_pr, "custGeom")?;
    if cust_geom.is_none() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "shape must be freeform",
        ));
    }
    let path_lst = ecall(&cust_geom, "get_or_add_pathLst")?;
    let named = PyDict::new(py);
    named.set_item("w", w)?;
    named.set_item("h", h)?;
    path_lst.call_method("add_path", (), Some(&named))
}

fn path_list_add_path<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [w, h] = kit::bind!(
        "pptx.oxml.shapes.autoshape.CT_Path2DList.add_path",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let path = engine_call(el, "_add_path")?;
    write_member(&path, "w", &w)?;
    write_member(&path, "h", &h)?;
    Ok(path)
}

fn add_close<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!(
        "pptx.oxml.shapes.autoshape.CT_Path2D.add_close",
        args,
        kwargs
    )?;
    engine_call(el, "_add_close")
}

fn add_point<'py>(
    el: &Bound<'py, Element>,
    adder: &str,
    [x, y]: [Bound<'py, PyAny>; 2],
) -> PyResult<Bound<'py, PyAny>> {
    let operation = engine_call(el, adder)?;
    let pt = ecall(&operation, "_add_pt")?;
    write_member(&pt, "x", &x)?;
    write_member(&pt, "y", &y)?;
    Ok(operation)
}

fn add_ln_to<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let point = kit::bind!(
        "pptx.oxml.shapes.autoshape.CT_Path2D.add_lnTo",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    add_point(el, "_add_lnTo", point)
}

fn add_move_to<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let point = kit::bind!(
        "pptx.oxml.shapes.autoshape.CT_Path2D.add_moveTo",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    add_point(el, "_add_moveTo", point)
}

/// `CT_Connector.new_cxnSp` is a classmethod: its first argument is the class.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.shapes.connector.CT_Connector.new_cxnSp")]
#[pyo3(name = "_ct_connector_new_cxnsp", signature = (*args, **kwargs))]
fn ct_connector_new_cxn_sp<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let rest = PyTuple::new(args.py(), args.iter().skip(1))?;
    new_cxn_sp(&rest, kwargs)
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.shapes.autoshape.CT_Shape.new_freeform_sp")]
#[pyo3(name = "_ct_shape_new_freeform_sp", signature = (*args, **kwargs))]
fn ct_shape_new_freeform_sp<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    new_freeform_sp(args, kwargs)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function_as(m, "_ct_connector_new_cxnsp", ct_connector_new_cxn_sp_kit)?;
    kit::register_function_as(m, "_ct_shape_new_freeform_sp", ct_shape_new_freeform_sp_kit)
}
