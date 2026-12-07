//! The hand-written members of the shape element classes that need Python arguments or build
//! elements: `CT_Shape`'s factories, `CT_GroupShape`'s adders and the guide rewriting of
//! `CT_PresetGeometry2D`. The members core answers (`x`, `cx`, `xfrm`, `ph_type`...) are routed
//! to the engine's overrides by `Hand::Engine`.

use pyo3::exceptions::{PyRuntimeError, PyTypeError, PyUnicodeEncodeError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyString, PyTuple};
use rusty_pptx_core::oxml::engine::{self, Arg};
use rusty_pptx_core::oxml::schema_generated::{BASEOXMLELEMENT, CT_GRAPHICALOBJECTFRAME};
use rusty_pptx_core::shapes as core;

use crate::convert::percent_format;
use crate::element::{self, Element, generated, generated_py, val_from_py};
use crate::kit;
use crate::kit::args::{bind_class, bind_required, bind_static, unpack2};
use crate::kit::recursion::{CUnits, Hops, is_legacy};
use crate::oxml_hand::Hand;
use crate::shapes::read_member;
use crate::slide::{LazyIter, Walk, ours};

fn no_such_arity() -> PyErr {
    PyTypeError::new_err("argument binding returned the wrong count")
}

/// A property or no-argument method answered by core's overrides through the engine.
pub(crate) fn engine_call<'py>(
    el: &Bound<'py, Element>,
    member: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let member = member.to_owned();
    let (loc, got) = el.get().write_at(py, move |doc, n| {
        let ret = engine::call(doc, n, BASEOXMLELEMENT, &member, Arg::None)?;
        generated(doc, ret)
    })?;
    generated_py(py, loc, got)
}

/// Assignment to a property core's overrides set through the engine.
pub(crate) fn engine_set(
    el: &Bound<'_, Element>,
    member: &str,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = el.py();
    if member == "text"
        && let Ok(text) = value.cast::<PyString>()
        && let Err(refused) = text.to_cow()
    {
        if !refused.is_instance_of::<PyUnicodeEncodeError>(py) {
            return Err(refused);
        }
        let escaped = crate::oxml_text::escape_run_text_with_surrogates(text)?;
        el.get().write(py, rusty_pptx_core::text::clear_run_text)?;
        return escaped.to_cow().map(drop);
    }
    element::set_member(el, member, value, None)
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("BaseShapeElement", "x" | "y" | "cx" | "cy" | "flipH" | "flipV") => {
            Hand::Engine { settable: true }
        }
        ("BaseShapeElement", "rot") => Hand::Settable(rotation, set_rotation),
        (
            "BaseShapeElement",
            "_nvXxPr" | "has_ph_elm" | "ph" | "ph_idx" | "ph_orient" | "ph_sz" | "ph_type"
            | "shape_id" | "shape_name" | "txBody" | "xfrm",
        ) => Hand::Engine { settable: false },
        ("BaseShapeElement", "get_or_add_xfrm") => {
            Hand::EngineMethod("BaseShapeElement.get_or_add_xfrm")
        }
        ("BaseShapeElement", "_get_xfrm_attr") => {
            Hand::Method("BaseShapeElement._get_xfrm_attr", get_xfrm_attr)
        }
        ("BaseShapeElement", "_set_xfrm_attr") => {
            Hand::Method("BaseShapeElement._set_xfrm_attr", set_xfrm_attr)
        }
        (
            "CT_Shape",
            "has_custom_geometry" | "is_autoshape" | "is_textbox" | "ln" | "prst" | "prstGeom",
        ) => Hand::Engine { settable: false },
        ("CT_Picture", "blip_rId" | "ln") => Hand::Engine { settable: false },
        ("CT_Picture", "srcRect_l" | "srcRect_t" | "srcRect_r" | "srcRect_b") => {
            Hand::Engine { settable: true }
        }
        ("CT_Picture", "get_or_add_ln") => Hand::EngineMethod("CT_Picture.get_or_add_ln"),
        ("CT_Picture", "_srcRect_x") => Hand::Method("CT_Picture._srcRect_x", src_rect_x),
        ("CT_Picture", "_fill_cropping") => {
            Hand::Method("CT_Picture._fill_cropping", fill_cropping)
        }
        ("CT_Picture", "crop_to_fit") => Hand::Method("CT_Picture.crop_to_fit", crop_to_fit),
        ("CT_Picture", "new_pic") => Hand::Method("CT_Picture.new_pic", |_, a, k| new_pic(a, k)),
        ("CT_Picture", "new_ph_pic") => {
            Hand::Method("CT_Picture.new_ph_pic", |_, a, k| new_ph_pic(a, k))
        }
        ("CT_Picture", "new_video_pic") => {
            Hand::Method("CT_Picture.new_video_pic", |_, a, k| new_video_pic(a, k))
        }
        ("CT_Picture", "_pic_tmpl") => Hand::Method("CT_Picture._pic_tmpl", |el, a, k| {
            kit::bind!("pptx.oxml.shapes.picture.CT_Picture._pic_tmpl", a, k)?;
            Ok(PyString::new(el.py(), core::picture::PIC_TMPL).into_any())
        }),
        ("CT_Picture", "_pic_ph_tmpl") => Hand::Method("CT_Picture._pic_ph_tmpl", |el, a, k| {
            kit::bind!("pptx.oxml.shapes.picture.CT_Picture._pic_ph_tmpl", a, k)?;
            Ok(PyString::new(el.py(), core::picture::PIC_PH_TMPL).into_any())
        }),
        ("CT_Picture", "_pic_video_tmpl") => {
            Hand::Method("CT_Picture._pic_video_tmpl", |el, a, k| {
                kit::bind!("pptx.oxml.shapes.picture.CT_Picture._pic_video_tmpl", a, k)?;
                Ok(PyString::new(el.py(), core::picture::PIC_VIDEO_TMPL).into_any())
            })
        }
        ("CT_GroupShape", "add_pic") => Hand::Method("CT_GroupShape.add_pic", add_pic),
        ("CT_GraphicalObjectFrame", "get_or_add_xfrm") => {
            Hand::EngineMethod("CT_GraphicalObjectFrame.get_or_add_xfrm")
        }
        ("CT_Shape", "get_or_add_ln") => Hand::EngineMethod("CT_Shape.get_or_add_ln"),
        ("CT_Shape", "_new_txBody") => Hand::EngineMethod("CT_Shape._new_txBody"),
        ("CT_Shape", "new_autoshape_sp") => Hand::Method("CT_Shape.new_autoshape_sp", |_, a, k| {
            new_autoshape_sp(a, k)
        }),
        ("CT_Shape", "new_textbox_sp") => {
            Hand::Method("CT_Shape.new_textbox_sp", |_, a, k| new_textbox_sp(a, k))
        }
        ("CT_Shape", "new_placeholder_sp") => {
            Hand::Method("CT_Shape.new_placeholder_sp", |_, a, k| {
                new_placeholder_sp(a, k)
            })
        }
        ("CT_Shape", "_textbox_sp_tmpl") => {
            Hand::Method("CT_Shape._textbox_sp_tmpl", |el, a, k| {
                textbox_sp_tmpl(el.py(), a, k)
            })
        }
        (
            "CT_GroupShape",
            "_child_extents" | "_next_shape_id" | "chExt" | "chOff" | "max_shape_id" | "xfrm",
        ) => Hand::Engine { settable: false },
        ("CT_GroupShape", "get_or_add_xfrm") => Hand::EngineMethod("CT_GroupShape.get_or_add_xfrm"),
        ("CT_GroupShape", "recalculate_extents") => {
            Hand::Method("CT_GroupShape.recalculate_extents", recalculate_extents)
        }
        ("CT_GroupShape", "add_autoshape") => {
            Hand::Method("CT_GroupShape.add_autoshape", add_autoshape)
        }
        ("CT_GroupShape", "add_textbox") => Hand::Method("CT_GroupShape.add_textbox", add_textbox),
        ("CT_GroupShape", "add_placeholder") => {
            Hand::Method("CT_GroupShape.add_placeholder", add_placeholder)
        }
        ("CT_GroupShape", "add_grpSp") => Hand::Method("CT_GroupShape.add_grpSp", add_grp_sp),
        ("CT_GroupShape", "new_grpSp") => {
            Hand::Method("CT_GroupShape.new_grpSp", |_, a, k| new_grp_sp(a, k))
        }
        ("CT_GroupShape", "iter_shape_elms") => {
            Hand::Method("CT_GroupShape.iter_shape_elms", iter_shape_elms)
        }
        ("CT_GroupShape", "iter_ph_elms") => {
            Hand::Method("CT_GroupShape.iter_ph_elms", iter_ph_elms)
        }
        ("CT_Transform2D", "x" | "y" | "cx" | "cy") => Hand::Engine { settable: true },
        ("CT_Transform2D", "_new_off") => Hand::EngineMethod("CT_Transform2D._new_off"),
        ("CT_Transform2D", "_new_ext") => Hand::EngineMethod("CT_Transform2D._new_ext"),
        ("CT_ShapeProperties", "x" | "y" | "cx" | "cy") => Hand::Engine { settable: false },
        ("CT_ShapeProperties", "_new_gradFill") => {
            Hand::EngineMethod("CT_ShapeProperties._new_gradFill")
        }
        ("CT_PresetGeometry2D", "gd_lst") => Hand::Engine { settable: false },
        ("CT_PresetGeometry2D", "rewrite_guides") => {
            Hand::Method("CT_PresetGeometry2D.rewrite_guides", rewrite_guides)
        }
        ("CT_LineProperties", "eg_fillProperties") => Hand::Engine { settable: false },
        ("CT_LineProperties", "prstDash_val") => Hand::Engine { settable: true },
        _ => return None,
    })
}

fn rotation<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    // shared.py's xfrm getter reads the properties child and then the transform.
    // A graphic frame has a direct xfrm child, one Python level closer.
    let depth = match el.get().pin().pinned_class() {
        Some(CT_GRAPHICALOBJECTFRAME) => 3,
        Some(_) => 4,
        None => 0,
    };
    let legacy = if is_legacy() {
        Some(CUnits::enter(py, depth)?)
    } else {
        Hops::begin().reach(py, depth)?;
        None
    };
    let transform = el.getattr(pyo3::intern!(py, "xfrm"))?;
    let rot = pyo3::intern!(py, "rot");
    // shared.py:147 reads xfrm.rot to test for None, then reads it again for the value.
    if transform.is_none() {
        if legacy.is_some() && depth != 0 {
            drop(legacy);
            // xmlchemy resolves the child name even when the transform is absent.
            Hops::begin().reach(py, depth + 2)?;
        }
        return Ok(PyFloat::new(py, 0.0).into_any());
    }
    if transform.getattr(rot)?.is_none() {
        return Ok(PyFloat::new(py, 0.0).into_any());
    }
    transform.getattr(rot)
}

pub(crate) fn set_rotation(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    let float_subclass =
        value.is_instance_of::<PyFloat>() && !value.is_exact_instance_of::<PyFloat>();
    let int_subclass = value.is_instance_of::<PyInt>()
        && !value.is_exact_instance_of::<PyInt>()
        && !value.is_exact_instance_of::<PyBool>();
    if float_subclass || int_subclass {
        // The transform's ST_Angle descriptor multiplies the original Python operand.
        return el.call_method0("get_or_add_xfrm")?.setattr("rot", value);
    }
    engine_set(el, "rot", value)
}

fn unpack<'py, const N: usize>(
    what: &str,
    qualified: &str,
    names: &[&str; N],
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<[Bound<'py, PyAny>; N]> {
    let bound = match what {
        "static" => bind_static(qualified, names, args, kwargs)?,
        "class" => bind_class(qualified, names, args, kwargs)?,
        _ => bind_required(qualified, names, args, kwargs)?,
    };
    bound.try_into().map_err(|_| no_such_arity())
}

// ------------------------------------------------------------------------------ element factories

fn new_autoshape_sp<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [id_, name, prst, left, top, width, height] = unpack(
        "static",
        "CT_Shape.new_autoshape_sp",
        &["id_", "name", "prst", "left", "top", "width", "height"],
        args,
        kwargs,
    )?;
    let xml = percent_format(
        py,
        core::AUTOSHAPE_SP_TMPL,
        (id_, name, left, top, width, height, prst),
    )?;
    element::parse_xml(py, &xml)
}

fn new_textbox_sp<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [id_, name, left, top, width, height] = unpack(
        "static",
        "CT_Shape.new_textbox_sp",
        &["id_", "name", "left", "top", "width", "height"],
        args,
        kwargs,
    )?;
    let xml = percent_format(
        py,
        core::TEXTBOX_SP_TMPL,
        (id_, name, left, top, width, height),
    )?;
    element::parse_xml(py, &xml)
}

fn textbox_sp_tmpl<'py>(
    py: Python<'py>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    bind_static("CT_Shape._textbox_sp_tmpl", &[], args, kwargs)?;
    Ok(PyString::new(py, core::TEXTBOX_SP_TMPL).into_any())
}

fn new_grp_sp<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [id_, name] = unpack(
        "class",
        "CT_GroupShape.new_grpSp",
        &["id_", "name"],
        args,
        kwargs,
    )?;
    let xml = percent_format(py, core::GRPSP_TMPL, (id_, name))?;
    element::parse_xml(py, &xml)
}

fn new_placeholder_sp<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [id_, name, ph_type, orient, sz, idx] = unpack(
        "static",
        "CT_Shape.new_placeholder_sp",
        &["id_", "name", "ph_type", "orient", "sz", "idx"],
        args,
        kwargs,
    )?;
    let (id_text, name_text) = (
        crate::oxml_table::format_xml_str(&id_)?,
        crate::oxml_table::format_xml_str(&name)?,
    );
    let xml = format!(
        "<p:sp {}>\n  <p:nvSpPr>\n    <p:cNvPr id=\"{}\" name=\"{}\"/>\n    <p:cNvSpPr>\n      <a:spLocks noGrp=\"1\"/>\n    </p:cNvSpPr>\n    <p:nvPr/>\n  </p:nvSpPr>\n  <p:spPr/>\n</p:sp>",
        core::NSDECLS_AP,
        crate::oxml_table::xml_utf8(&id_text)?,
        crate::oxml_table::xml_utf8(&name_text)?
    );
    let sp = element::parse_xml(py, &PyString::new(py, &xml).into_any())?;
    let el = ours(&sp).ok_or_else(no_such_arity)?;
    let (ty, idx_v, orient_v, sz_v) = (
        val_from_py(&ph_type)?,
        val_from_py(&idx)?,
        val_from_py(&orient)?,
        val_from_py(&sz)?,
    );
    el.get().write(py, move |doc, n| {
        core::init_placeholder(doc, n, &ty, &idx_v, &orient_v, &sz_v)
    })?;
    let members = py
        .import("rusty_pptx.enum.shapes")?
        .getattr("PP_PLACEHOLDER")?;
    let with_text = PyTuple::new(
        py,
        ["TITLE", "CENTER_TITLE", "SUBTITLE", "BODY", "OBJECT"]
            .iter()
            .map(|n| members.getattr(*n))
            .collect::<PyResult<Vec<_>>>()?,
    )?;
    if with_text.as_any().contains(&ph_type)? {
        let body = element::parse_xml(py, &PyString::new(py, core::TXBODY_TMPL).into_any())?;
        sp.call_method1("append", (body,))?;
    }
    Ok(sp)
}

// -------------------------------------------------------------------------- CT_GroupShape adders

fn insert_before_ext_lst<'py>(el: &Bound<'py, Element>, child: &Bound<'py, PyAny>) -> PyResult<()> {
    el.as_any()
        .call_method1("insert_element_before", (child, "p:extLst"))
        .map(drop)
}

fn add_autoshape<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [id_, name, prst, x, y, cx, cy] = unpack(
        "",
        "CT_GroupShape.add_autoshape",
        &["id_", "name", "prst", "x", "y", "cx", "cy"],
        args,
        kwargs,
    )?;
    let sp = new_autoshape_sp(
        &PyTuple::new(el.py(), [id_, name, prst, x, y, cx, cy])?,
        None,
    )?;
    insert_before_ext_lst(el, &sp)?;
    Ok(sp)
}

fn add_textbox<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [id_, name, x, y, cx, cy] = unpack(
        "",
        "CT_GroupShape.add_textbox",
        &["id_", "name", "x", "y", "cx", "cy"],
        args,
        kwargs,
    )?;
    let sp = new_textbox_sp(&PyTuple::new(el.py(), [id_, name, x, y, cx, cy])?, None)?;
    insert_before_ext_lst(el, &sp)?;
    Ok(sp)
}

fn add_placeholder<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [id_, name, ph_type, orient, sz, idx] = unpack(
        "",
        "CT_GroupShape.add_placeholder",
        &["id_", "name", "ph_type", "orient", "sz", "idx"],
        args,
        kwargs,
    )?;
    let sp = new_placeholder_sp(
        &PyTuple::new(el.py(), [id_, name, ph_type, orient, sz, idx])?,
        None,
    )?;
    insert_before_ext_lst(el, &sp)?;
    Ok(sp)
}

fn add_grp_sp<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    bind_required("CT_GroupShape.add_grpSp", &[], args, kwargs)?;
    let shape_id = engine_call(el, "_next_shape_id")?;
    let name = percent_format(py, "Group %d", (shape_id.sub(1)?,))?;
    let grp = new_grp_sp(&PyTuple::new(py, [shape_id, name])?, None)?;
    insert_before_ext_lst(el, &grp)?;
    Ok(grp)
}

fn recalculate_extents<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    bind_required("CT_GroupShape.recalculate_extents", &[], args, kwargs)?;
    let mut reentry = crate::kit::recursion::Hops::begin();
    // Before 3.12 upstream's climb is deeper at its end by the builtin calls the counter holds.
    let room = reentry
        .room_below(py)?
        .saturating_sub(crate::kit::recursion::per_interpreter(0, 3, 7));
    let stopped = el.get().write(py, move |doc, n| {
        rusty_pptx_core::shapes::recalculate_extents_within(doc, n, room)
    })?;
    if stopped {
        return Err(crate::kit::recursion::recursion_error());
    }
    Ok(py.None().into_bound(py))
}

fn iter_shape_elms<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    bind_required("CT_GroupShape.iter_shape_elms", &[], args, kwargs)?;
    kit::new(
        el.py(),
        LazyIter::named(
            el.as_any(),
            Walk::members(false, false),
            "iter_shape_elms",
            "CT_GroupShape.iter_shape_elms",
        ),
    )
    .map(Bound::into_any)
}

fn iter_ph_elms<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    bind_required("CT_GroupShape.iter_ph_elms", &[], args, kwargs)?;
    kit::new(
        el.py(),
        LazyIter::named(
            el.as_any(),
            Walk::members(true, false),
            "iter_ph_elms",
            "CT_GroupShape.iter_ph_elms",
        ),
    )
    .map(Bound::into_any)
}

// ------------------------------------------------------------------------------- CT_Picture

fn escape_text<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    value
        .py()
        .import("xml.sax.saxutils")?
        .getattr("escape")?
        .call1((value,))
}

fn new_pic<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [shape_id, name, desc, r_id, x, y, cx, cy] =
        kit::bind!("pptx.oxml.shapes.picture.CT_Picture.new_pic", args, kwargs)?
            .try_into()
            .map_err(|_| no_such_arity())?;
    let xml = percent_format(
        py,
        core::picture::PIC_TMPL,
        (shape_id, name, escape_text(&desc)?, r_id, x, y, cx, cy),
    )?;
    element::parse_xml(py, &xml)
}

fn new_ph_pic<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [id_, name, desc, r_id] = kit::bind!(
        "pptx.oxml.shapes.picture.CT_Picture.new_ph_pic",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| no_such_arity())?;
    let xml = percent_format(py, core::picture::PIC_PH_TMPL, (id_, name, desc, r_id))?;
    element::parse_xml(py, &xml)
}

fn new_video_pic<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [
        shape_id,
        shape_name,
        video_r_id,
        media_r_id,
        poster_frame_r_id,
        x,
        y,
        cx,
        cy,
    ] = kit::bind!(
        "pptx.oxml.shapes.picture.CT_Picture.new_video_pic",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| no_such_arity())?;
    let xml = percent_format(
        py,
        core::picture::PIC_VIDEO_TMPL,
        (
            shape_id,
            shape_name,
            video_r_id,
            media_r_id,
            poster_frame_r_id,
            x,
            y,
            cx,
            cy,
        ),
    )?;
    element::parse_xml(py, &xml)
}

fn src_rect_x<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [attr_name] = unpack("", "CT_Picture._srcRect_x", &["attr_name"], args, kwargs)?;
    let src_rect = read_member(&read_member(el.as_any(), "blipFill")?, "srcRect")?;
    if src_rect.is_none() {
        return Ok(PyFloat::new(py, 0.0).into_any());
    }
    let name = attr_name.cast::<PyString>().map_err(|_| {
        if py.version_info() < (3, 11) {
            return PyTypeError::new_err("getattr(): attribute name must be string");
        }
        PyTypeError::new_err(format!(
            "attribute name must be string, not '{}'",
            attr_name
                .get_type()
                .name()
                .map_or_else(|_| String::new(), |n| n.to_string())
        ))
    })?;
    src_rect.getattr(name)
}

static ASPECT_RATIO: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

fn init_aspect_ratio(py: Python<'_>) -> PyResult<()> {
    ASPECT_RATIO.get_or_try_init(py, || {
        let globals = PyDict::new(py);
        globals.set_item("__name__", "pptx.oxml.shapes.picture")?;
        kit::source::run(
            py,
            c"def aspect_ratio(width, height):\n    return width / height\n",
            Some(&globals),
            None,
        )?;
        let ratio = globals.as_any().get_item("aspect_ratio")?;
        ratio.setattr(
            "__qualname__",
            "CT_Picture._fill_cropping.<locals>.aspect_ratio",
        )?;
        Ok::<_, PyErr>(ratio.unbind())
    })?;
    Ok(())
}

/// `aspect_ratio(*size)` of `_fill_cropping`: `width / height`.
fn aspect_ratio<'py>(size: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    if let Ok(tuple) = size.cast_exact::<PyTuple>()
        && tuple.len() == 2
    {
        return tuple.get_item(0)?.div(tuple.get_item(1)?);
    }
    let py = size.py();
    let ratio = ASPECT_RATIO
        .get(py)
        .ok_or_else(|| PyRuntimeError::new_err("picture aspect ratio was not initialized"))?;
    kit::source::call_starred(ratio.bind(py), size)
}

fn fill_cropping<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [image_size, view_size] = unpack(
        "",
        "CT_Picture._fill_cropping",
        &["image_size", "view_size"],
        args,
        kwargs,
    )?;
    let ar_view = aspect_ratio(&view_size)?;
    let ar_image = aspect_ratio(&image_size)?;
    if let (Ok(v), Ok(i)) = (
        ar_view.cast_exact::<PyFloat>(),
        ar_image.cast_exact::<PyFloat>(),
    ) && let Some(sides) = core::picture::fill_cropping(v.value(), i.value())
    {
        return Ok(PyTuple::new(py, sides.map(|s| PyFloat::new(py, s)))?.into_any());
    }
    let (zero, one, two) = (
        PyFloat::new(py, 0.0),
        PyFloat::new(py, 1.0),
        PyFloat::new(py, 2.0),
    );
    let crop_of =
        |small: &Bound<'py, PyAny>, large: &Bound<'py, PyAny>| -> PyResult<Bound<'py, PyAny>> {
            one.as_any().sub(small.div(large)?)?.div(&two)
        };
    if ar_view.lt(&ar_image)? {
        let crop = crop_of(&ar_view, &ar_image)?;
        return Ok(PyTuple::new(
            py,
            [crop.clone(), zero.clone().into_any(), crop, zero.into_any()],
        )?
        .into_any());
    }
    if ar_view.gt(&ar_image)? {
        let crop = crop_of(&ar_image, &ar_view)?;
        return Ok(PyTuple::new(
            py,
            [zero.clone().into_any(), crop.clone(), zero.into_any(), crop],
        )?
        .into_any());
    }
    Ok(PyTuple::new(py, [zero.clone(), zero.clone(), zero.clone(), zero])?.into_any())
}

fn crop_to_fit<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [image_size, view_size] = unpack(
        "",
        "CT_Picture.crop_to_fit",
        &["image_size", "view_size"],
        args,
        kwargs,
    )?;
    let blip_fill = read_member(el.as_any(), "blipFill")?;
    let cropping = el
        .as_any()
        .call_method1("_fill_cropping", (image_size, view_size))?;
    blip_fill.call_method1("crop", (cropping,))?;
    Ok(py.None().into_bound(py))
}

fn add_pic<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [id_, name, desc, r_id, x, y, cx, cy] = unpack(
        "",
        "CT_GroupShape.add_pic",
        &["id_", "name", "desc", "rId", "x", "y", "cx", "cy"],
        args,
        kwargs,
    )?;
    let pic = new_pic(
        &PyTuple::new(el.py(), [id_, name, desc, r_id, x, y, cx, cy])?,
        None,
    )?;
    insert_before_ext_lst(el, &pic)?;
    Ok(pic)
}

// ------------------------------------------------------------------------ other hand members

fn get_xfrm_attr<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [name_obj] = unpack(
        "",
        "BaseShapeElement._get_xfrm_attr",
        &["name"],
        args,
        kwargs,
    )?;
    let Some(xfrm) = el.get().read_wrap_opt(py, core::xfrm)? else {
        return Ok(py.None().into_bound(py));
    };
    if let Ok(name) = name_obj.cast::<PyString>()
        && name.to_cow().is_err()
    {
        let class_name = xfrm.getattr("__class__")?.getattr("__name__")?;
        let prefix = percent_format(py, "'%s' object has no attribute '", class_name)?;
        let suffix = PyString::new(py, "'");
        let parts = PyTuple::new(py, [prefix.as_any(), &name_obj, suffix.as_any()])?;
        let message = PyString::new(py, "").call_method1("join", (parts,))?;
        let class = py.get_type::<pyo3::exceptions::PyAttributeError>();
        let error = if py.version_info() >= (3, 10) {
            let kwargs = PyDict::new(py);
            kwargs.set_item("name", &name_obj)?;
            kwargs.set_item("obj", &xfrm)?;
            class.call((message,), Some(&kwargs))?
        } else {
            class.call1((message,))?
        };
        return Err(PyErr::from_value(error));
    }
    py.import("builtins")?
        .getattr("getattr")?
        .call1((xfrm, name_obj))
}

/// The name as `getattr` takes it: the str, or the type name of what was passed instead.
fn attr_name(name: &Bound<'_, PyAny>) -> PyResult<Result<String, String>> {
    match name.cast::<PyString>() {
        Ok(s) => Ok(Ok(s.to_cow()?.into_owned())),
        Err(_) => Ok(Err(name.get_type().name()?.to_string())),
    }
}

fn set_xfrm_attr<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [name, value] = unpack(
        "",
        "BaseShapeElement._set_xfrm_attr",
        &["name", "value"],
        args,
        kwargs,
    )?;
    let name = attr_name(&name)?;
    let v = val_from_py(&value)?;
    el.get().write(py, move |doc, n| {
        let name = name.as_ref().map(String::as_str).map_err(String::as_str);
        core::set_xfrm_attr_checked(doc, n, name, &v)
    })?;
    Ok(py.None().into_bound(py))
}

fn rewrite_guides<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [guides] = unpack(
        "",
        "CT_PresetGeometry2D.rewrite_guides",
        &["guides"],
        args,
        kwargs,
    )?;
    let loc = el.get().loc();
    let av_lst = el.get().write(py, core::reset_av_lst)?;
    let av = element::wrap(py, &loc, av_lst)?;
    let av = ours(&av).ok_or_else(no_such_arity)?;
    for item in guides.try_iter()? {
        let (name, val) = unpack2(&item?)?;
        let name_v = val_from_py(&name)?;
        let gd = av
            .get()
            .write(py, move |doc, n| core::add_gd(doc, n, &name_v))?;
        let fmla = percent_format(py, "val %d", val)?;
        let fmla_v = val_from_py(&fmla)?;
        element::write_answered(py, gd, move |doc, gd| core::set_fmla(doc, gd, &fmla_v))?;
    }
    Ok(py.None().into_bound(py))
}

// ------------------------------------------------------------------------------- class-level API

macro_rules! static_fn {
    ($rust:ident, $name:literal, $id:literal, $body:expr) => {
        #[guard_macros::guarded]
        #[kit::pyfunction($id)]
        #[pyo3(name = $name, signature = (*args, **kwargs))]
        fn $rust<'py>(
            args: &Bound<'py, PyTuple>,
            kwargs: Option<&Bound<'py, PyDict>>,
        ) -> PyResult<Bound<'py, PyAny>> {
            $body(args, kwargs)
        }
    };
}

static_fn!(
    ct_shape_new_autoshape_sp,
    "_ct_shape_new_autoshape_sp",
    "pptx.oxml.shapes.autoshape.CT_Shape.new_autoshape_sp",
    new_autoshape_sp
);
static_fn!(
    ct_shape_new_textbox_sp,
    "_ct_shape_new_textbox_sp",
    "pptx.oxml.shapes.autoshape.CT_Shape.new_textbox_sp",
    new_textbox_sp
);
static_fn!(
    ct_shape_new_placeholder_sp,
    "_ct_shape_new_placeholder_sp",
    "pptx.oxml.shapes.autoshape.CT_Shape.new_placeholder_sp",
    new_placeholder_sp
);
/// `CT_GroupShape.new_grpSp` is a classmethod: its first argument is the class.
fn new_grp_sp_of_class<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let rest = PyTuple::new(args.py(), args.iter().skip(1))?;
    new_grp_sp(&rest, kwargs)
}

/// A classmethod's first argument is the class.
fn without_class<'py>(args: &Bound<'py, PyTuple>) -> PyResult<Bound<'py, PyTuple>> {
    PyTuple::new(args.py(), args.iter().skip(1))
}

macro_rules! class_fn {
    ($rust:ident, $name:literal, $id:literal, $body:expr) => {
        #[guard_macros::guarded]
        #[kit::pyfunction($id)]
        #[pyo3(name = $name, signature = (*args, **kwargs))]
        fn $rust<'py>(
            args: &Bound<'py, PyTuple>,
            kwargs: Option<&Bound<'py, PyDict>>,
        ) -> PyResult<Bound<'py, PyAny>> {
            $body(&without_class(args)?, kwargs)
        }
    };
}

class_fn!(
    ct_picture_new_pic,
    "_ct_picture_new_pic",
    "pptx.oxml.shapes.picture.CT_Picture.new_pic",
    new_pic
);
class_fn!(
    ct_picture_new_ph_pic,
    "_ct_picture_new_ph_pic",
    "pptx.oxml.shapes.picture.CT_Picture.new_ph_pic",
    new_ph_pic
);
class_fn!(
    ct_picture_new_video_pic,
    "_ct_picture_new_video_pic",
    "pptx.oxml.shapes.picture.CT_Picture.new_video_pic",
    new_video_pic
);

macro_rules! template_fn {
    ($rust:ident, $name:literal, $id:literal, $template:expr) => {
        #[guard_macros::guarded]
        #[kit::pyfunction($id)]
        #[pyo3(name = $name, signature = (*args, **kwargs))]
        fn $rust<'py>(
            args: &Bound<'py, PyTuple>,
            kwargs: Option<&Bound<'py, PyDict>>,
        ) -> PyResult<Bound<'py, PyAny>> {
            kit::bind!($id, &without_class(args)?, kwargs)?;
            Ok(PyString::new(args.py(), $template).into_any())
        }
    };
}

template_fn!(
    ct_picture_pic_tmpl,
    "_ct_picture_pic_tmpl",
    "pptx.oxml.shapes.picture.CT_Picture._pic_tmpl",
    core::picture::PIC_TMPL
);
template_fn!(
    ct_picture_pic_ph_tmpl,
    "_ct_picture_pic_ph_tmpl",
    "pptx.oxml.shapes.picture.CT_Picture._pic_ph_tmpl",
    core::picture::PIC_PH_TMPL
);
template_fn!(
    ct_picture_pic_video_tmpl,
    "_ct_picture_pic_video_tmpl",
    "pptx.oxml.shapes.picture.CT_Picture._pic_video_tmpl",
    core::picture::PIC_VIDEO_TMPL
);

static_fn!(
    ct_group_shape_new_grp_sp,
    "_ct_group_shape_new_grpsp",
    "pptx.oxml.shapes.groupshape.CT_GroupShape.new_grpSp",
    new_grp_sp_of_class
);

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.shapes.autoshape.CT_Shape._textbox_sp_tmpl")]
#[pyo3(name = "_ct_shape_textbox_sp_tmpl", signature = (*args, **kwargs))]
fn ct_shape_textbox_sp_tmpl<'py>(
    py: Python<'py>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    textbox_sp_tmpl(py, args, kwargs)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    init_aspect_ratio(m.py())?;
    kit::register_function(m, ct_shape_new_autoshape_sp_kit)?;
    kit::register_function(m, ct_shape_new_textbox_sp_kit)?;
    kit::register_function(m, ct_shape_new_placeholder_sp_kit)?;
    kit::register_function(m, ct_shape_textbox_sp_tmpl_kit)?;
    kit::register_function(m, ct_group_shape_new_grp_sp_kit)?;
    kit::register_function(m, ct_picture_new_pic_kit)?;
    kit::register_function(m, ct_picture_new_ph_pic_kit)?;
    kit::register_function(m, ct_picture_new_video_pic_kit)?;
    kit::register_function(m, ct_picture_pic_tmpl_kit)?;
    kit::register_function(m, ct_picture_pic_ph_tmpl_kit)?;
    kit::register_function(m, ct_picture_pic_video_tmpl_kit)?;
    Ok(())
}
