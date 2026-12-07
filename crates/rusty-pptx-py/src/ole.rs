//! `pptx.shapes.graphfrm._OleFormat`, `GraphicFrame.ole_format` and the OLE half of
//! `pptx.shapes.shapetree` (`_BaseGroupShapes.add_ole_object` and `_OleObjectElementCreator`'s
//! statements, written out in `graphic_frame`). Each statement is upstream's, in upstream's
//! order, over Python attributes; the numbers of the default icon come from the core.

use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};
use rusty_pptx_core::shapes::ole as core;

use crate::kit;
use crate::kit::recursion::{CUnits, Hops};
use crate::movie::under;
use crate::shared::{ElementProxy, ParentedElementProxy};
use crate::slide::ours;
use crate::values::{LengthCls, length};

fn wrong_count() -> PyErr {
    PyTypeError::new_err("argument binding returned the wrong count")
}

/// Provides attributes on an embedded OLE object.
#[kit::pyclass(
    name = "_OleFormat",
    module = "rusty_pptx.shapes.graphfrm",
    extends = ParentedElementProxy,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct OleFormat;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.graphfrm._OleFormat", gc)]
impl OleFormat {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(ParentedElementProxy::blank())
            .add_subclass(OleFormat)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [graphic_data, parent] =
            kit::bind!("pptx.shapes.graphfrm._OleFormat.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        py.get_type::<ParentedElementProxy>()
            .getattr("__init__")?
            .call1((slf, &graphic_data, parent))?;
        slf.setattr("_graphicData", graphic_data)
    }

    /// Optional bytes of OLE object, suitable for loading or saving as a file.
    ///
    /// This value is `None` if the embedded object does not represent a "file".
    #[getter]
    fn blob<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let data = slf.getattr("_graphicData")?;
        let blob_r_id = data.getattr("blob_rId")?;
        if blob_r_id.is_none() {
            return Ok(blob_r_id);
        }
        if ours(&data).is_some() {
            let py = slf.py();
            // The blob lookup uses one more shared recursion unit on CPython 3.9.
            check_ole_xml_depth(py, 7 + usize::from(py.version_info() < (3, 10)))?;
        }
        slf.getattr("part")?
            .call_method1("related_part", (blob_r_id,))?
            .getattr("blob")
    }

    /// str "progId" attribute of this embedded OLE object.
    ///
    /// The progId is a str like "Excel.Sheet.12" that identifies the "file-type" of the embedded
    /// object, or perhaps more precisely, the application (aka. "server" in OLE parlance) to be
    /// used to open this object.
    #[getter]
    fn prog_id<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_graphicData")?.getattr("progId")
    }

    /// True when OLE object should appear as an icon (rather than preview).
    #[getter]
    fn show_as_icon<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_graphicData")?.getattr("showAsIcon")
    }
}

/// The OLE XML reads run in the core. Their deepest upstream frame is five below the public
/// getter, in the namespace conversion of a generated getter. The legacy counter also includes
/// C calls inside that conversion. Check the room for the XML read before proceeding to the next
/// statement, without charging those completed frames to the user callback.
fn check_ole_xml_depth(py: Python<'_>, shared_units: usize) -> PyResult<()> {
    if py.version_info() >= (3, 12) {
        Hops::begin().reach(py, 5)
    } else {
        drop(CUnits::enter(py, shared_units)?);
        Ok(())
    }
}

/// `GraphicFrame.ole_format`.
pub(crate) fn graphic_frame_ole_format<'py>(
    frame: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let graphic_frame = frame.getattr("_graphicFrame")?;
    let has_oleobj = graphic_frame.getattr("has_oleobj")?;
    if ours(&graphic_frame).is_some() {
        check_ole_xml_depth(frame.py(), 7)?;
    }
    if !has_oleobj.is_truthy()? {
        return Err(PyValueError::new_err("not an OLE-object shape"));
    }
    frame
        .py()
        .import("rusty_pptx.shapes.graphfrm")?
        .getattr("_OleFormat")?
        .call1((
            frame.getattr("_graphicFrame")?.getattr("graphicData")?,
            frame.getattr("_parent")?,
        ))
}

fn emu<'py>(py: Python<'py>, value: i64) -> PyResult<Bound<'py, PyAny>> {
    Ok(length(py, LengthCls::Emu, value)?.into_bound(py))
}

/// The path upstream gives the default icon:
/// `os.path.abspath(os.path.join(<dir of shapetree.py>, "..", "templates", icon_filename))`.
fn default_icon_path<'py>(py: Python<'py>, icon_filename: &str) -> PyResult<Bound<'py, PyAny>> {
    let path = py.import("os.path")?;
    let this_dir = path
        .getattr("split")?
        .call1((py
            .import("rusty_pptx.shapes.shapetree")?
            .getattr("__file__")?,))?
        .get_item(0)?;
    path.getattr("abspath")?
        .call1((path
            .getattr("join")?
            .call1((this_dir, "..", "templates", icon_filename))?,))
}

/// `_OleObjectElementCreator.graphicFrame(...)`: the statements of its `_graphicFrame` in order.
/// `width` and the other optional arguments are `None` when the caller gave none.
#[allow(clippy::too_many_arguments)]
fn graphic_frame<'py>(
    shapes: &Bound<'py, PyAny>,
    shape_id: &Bound<'py, PyAny>,
    ole_object_file: &Bound<'py, PyAny>,
    prog_id: &Bound<'py, PyAny>,
    x: &Bound<'py, PyAny>,
    y: &Bound<'py, PyAny>,
    cx: &Bound<'py, PyAny>,
    cy: &Bound<'py, PyAny>,
    icon_file: &Bound<'py, PyAny>,
    icon_width: &Bound<'py, PyAny>,
    icon_height: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = shapes.py();
    let member = py.import("rusty_pptx.enum.shapes")?.getattr("PROG_ID")?;
    let new_frame = py
        .import("rusty_pptx.oxml.shapes.graphfrm")?
        .getattr("CT_GraphicalObjectFrame")?
        .getattr("new_ole_object_graphicFrame")?;
    let shape_name = under(py, 5, || {
        crate::convert::percent_format(py, "Object %d", shape_id.sub(1)?)
    })?;
    let slide_part = under(py, 7, || shapes.getattr("part"))?;
    let ole_object_r_id = under(py, 5, || {
        slide_part.call_method1("add_embedded_ole_object_part", (prog_id, ole_object_file))
    })?;
    let prog_id_text = under(py, 5, || {
        if prog_id.is_instance(&member)? {
            prog_id.getattr("progId")
        } else {
            Ok(prog_id.clone())
        }
    })?;
    let add_image = under(py, 5, || slide_part.getattr("get_or_add_image_part"))?;
    let icon_image_file = if icon_file.is_none() {
        under(py, 7, || {
            let filename = if prog_id.is_instance(&member)? {
                prog_id.getattr("icon_filename")?
            } else {
                PyString::new(py, core::icon_filename(None)).into_any()
            };
            default_icon_path(py, &filename.extract::<String>()?)
        })?
    } else {
        icon_file.clone()
    };
    let (_, icon_r_id) =
        kit::args::unpack2(&under(py, 5, || add_image.call1((icon_image_file,)))?)?;
    let cx = if cx.is_none() {
        under(py, 5, || {
            let width = if prog_id.is_instance(&member)? {
                prog_id.getattr("width")?
            } else {
                emu(py, core::DEFAULT_ICON_CX)?
            };
            emu_of(py, &width)
        })?
    } else {
        cx.clone()
    };
    let cy = if cy.is_none() {
        under(py, 5, || {
            let height = if prog_id.is_instance(&member)? {
                prog_id.getattr("height")?
            } else {
                emu(py, core::DEFAULT_ICON_CY)?
            };
            emu_of(py, &height)
        })?
    } else {
        cy.clone()
    };
    let icon_width = if icon_width.is_none() {
        emu(py, core::DEFAULT_ICON_CX)?
    } else {
        icon_width.clone()
    };
    let icon_height = if icon_height.is_none() {
        emu(py, core::DEFAULT_ICON_CY)?
    } else {
        icon_height.clone()
    };
    under(py, 3, || {
        new_frame.call1((
            shape_id,
            shape_name,
            ole_object_r_id,
            prog_id_text,
            icon_r_id,
            x,
            y,
            cx,
            cy,
            icon_width,
            icon_height,
        ))
    })
}

/// `Emu(value)`.
fn emu_of<'py>(py: Python<'py>, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    crate::values::length_class(py, LengthCls::Emu)?.call1((value,))
}

/// `_BaseGroupShapes.add_ole_object` after its arguments are bound.
pub(crate) fn add_ole_object<'py>(
    slf: &Bound<'py, PyAny>,
    given: &[Option<Bound<'py, PyAny>>],
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let [
        Some(object_file),
        Some(prog_id),
        Some(left),
        Some(top),
        width,
        height,
        icon_file,
        icon_width,
        icon_height,
    ] = given
    else {
        return Err(wrong_count());
    };
    let none = py.None().into_bound(py);
    let or_none = |v: &Option<Bound<'py, PyAny>>| v.clone().unwrap_or_else(|| none.clone());
    let shape_id = slf.getattr("_next_shape_id")?;
    let frame = graphic_frame(
        slf,
        &shape_id,
        object_file,
        prog_id,
        left,
        top,
        &or_none(width),
        &or_none(height),
        &or_none(icon_file),
        &or_none(icon_width),
        &or_none(icon_height),
    )?;
    slf.getattr("_spTree")?.call_method1("append", (&frame,))?;
    slf.call_method0("_recalculate_extents")?;
    slf.call_method1("_shape_factory", (frame,))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<OleFormat>(m)?;
    crate::shared::plain_name(&m.py().get_type::<OleFormat>())
}
