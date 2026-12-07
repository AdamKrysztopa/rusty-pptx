//! `pptx.shapes.picture`: `_BasePicture` (cropping and outline) and `Picture`. A shape holds its
//! `p:pic` element as `_pic`; every read and write goes to its hand-written members.

use pyo3::exceptions::PyValueError;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple};

use crate::kit;
use crate::shapes::{BasePicture, Picture, base_chain, picture_chain, read_member, write_member};

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn pic_of<'py, T>(slf: &Bound<'py, T>) -> PyResult<Bound<'py, PyAny>> {
    slf.as_any().getattr("_pic")
}

/// The body of `_BasePicture.__init__`.
pub(crate) fn write_base_picture(
    slf: &Bound<'_, PyAny>,
    pic: &Bound<'_, PyAny>,
    parent: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = slf.py();
    pyo3::types::PySuper::new(&py.get_type::<BasePicture>(), slf)?
        .call_method1(intern!(py, "__init__"), (pic, parent))?;
    slf.setattr(intern!(py, "_pic"), pic)
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.picture._BasePicture", gc)]
impl BasePicture {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        base_chain().add_subclass(BasePicture)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [pic, parent] = kit::bind!("pptx.shapes.picture._BasePicture.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        write_base_picture(slf.as_any(), &pic, &parent)
    }

    #[doc = "|float| representing relative portion cropped from shape bottom.\n\nRead/write. 1.0 represents 100%. For example, 25% is represented by 0.25. Negative values are valid as are values greater than 1.0."]
    #[getter]
    fn crop_bottom<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&pic_of(slf)?, "srcRect_b")
    }

    #[setter(crop_bottom)]
    fn set_crop_bottom(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&pic_of(slf)?, "srcRect_b", value)
    }

    #[doc = "|float| representing relative portion cropped from left of shape.\n\nRead/write. 1.0 represents 100%. A negative value extends the side beyond the image boundary."]
    #[getter]
    fn crop_left<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&pic_of(slf)?, "srcRect_l")
    }

    #[setter(crop_left)]
    fn set_crop_left(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&pic_of(slf)?, "srcRect_l", value)
    }

    #[doc = "|float| representing relative portion cropped from right of shape.\n\nRead/write. 1.0 represents 100%."]
    #[getter]
    fn crop_right<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&pic_of(slf)?, "srcRect_r")
    }

    #[setter(crop_right)]
    fn set_crop_right(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&pic_of(slf)?, "srcRect_r", value)
    }

    #[doc = "|float| representing relative portion cropped from shape top.\n\nRead/write. 1.0 represents 100%."]
    #[getter]
    fn crop_top<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&pic_of(slf)?, "srcRect_t")
    }

    #[setter(crop_top)]
    fn set_crop_top(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&pic_of(slf)?, "srcRect_t", value)
    }

    /// Return the `a:ln` element for this `p:pic`-based image.
    ///
    /// The `a:ln` element contains the line format properties XML.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_or_add_ln<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!(
            "pptx.shapes.picture._BasePicture.get_or_add_ln",
            args,
            kwargs
        )?;
        crate::dml::ecall(&pic_of(slf)?, "get_or_add_ln")
    }

    /// The `a:ln` element for this `p:pic`.
    ///
    /// Contains the line format properties such as line color and width. |None| if no `a:ln`
    /// element is present.
    #[getter]
    fn ln<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&pic_of(slf)?, "ln")
    }
}

/// Provides access to properties of the picture outline, such as its color and width.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.shapes.picture._BasePicture.line")]
fn base_picture_line<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.py()
        .import("rusty_pptx.dml.line")?
        .getattr("LineFormat")?
        .call1((slf,))
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.picture.Picture", gc)]
impl Picture {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        picture_chain().add_subclass(Picture)
    }

    /// Member of MSO_SHAPE indicating masking shape.
    ///
    /// A picture can be masked by any of the so-called "auto-shapes" available in PowerPoint,
    /// such as an ellipse or triangle. When a picture is masked by a shape, the shape assumes the
    /// same dimensions as the picture and the portion of the picture outside the shape boundaries
    /// does not appear. Note the default value for a newly-inserted picture is
    /// `MSO_AUTO_SHAPE_TYPE.RECTANGLE`, which performs no cropping because the extents of the
    /// rectangle exactly correspond to the extents of the picture.
    ///
    /// The available shapes correspond to the members of :ref:`MsoAutoShapeType`.
    ///
    /// The return value can also be |None|, indicating the picture either has no geometry (not
    /// expected) or has custom geometry, like a freeform shape. A picture with no geometry will
    /// have no visible representation on the slide, although it can be selected. This is because
    /// without geometry, there is no "inside-the-shape" for it to appear in.
    #[getter]
    fn auto_shape_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let sp_pr = read_member(&pic_of(slf)?, "spPr")?;
        let prst_geom = read_member(&sp_pr, "prstGeom")?;
        if prst_geom.is_none() {
            return Ok(prst_geom);
        }
        read_member(&prst_geom, "prst")
    }

    #[setter(auto_shape_type)]
    fn set_auto_shape_type(slf: &Bound<'_, Self>, member: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        py.import("rusty_pptx.enum.shapes")?
            .getattr("MSO_SHAPE")?
            .call_method1("validate", (member,))?;
        let sp_pr = read_member(&pic_of(slf)?, "spPr")?;
        let mut prst_geom = read_member(&sp_pr, "prstGeom")?;
        if prst_geom.is_none() {
            crate::dml::ecall(&sp_pr, "_remove_custGeom")?;
            prst_geom = crate::dml::ecall(&sp_pr, "_add_prstGeom")?;
        }
        write_member(&prst_geom, "prst", member)
    }

    /// The |Image| object for this picture.
    ///
    /// Provides access to the properties and bytes of the image in this picture shape.
    #[getter]
    fn image<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let slide_part = slf.getattr("part")?;
        let r_id = read_member(&pic_of(slf)?, "blip_rId")?;
        if r_id.is_none() {
            return Err(PyValueError::new_err("no embedded image"));
        }
        slide_part.call_method1("get_image", (r_id,))
    }

    /// Unconditionally `MSO_SHAPE_TYPE.PICTURE` in this case.
    #[getter]
    fn shape_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.py()
            .import("rusty_pptx.enum.shapes")?
            .getattr("MSO_SHAPE_TYPE")?
            .getattr("PICTURE")
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register::<BasePicture>(m)?;
    kit::register::<Picture>(m)?;
    crate::shared::plain_name(&py.get_type::<BasePicture>())?;
    crate::shared::plain_name(&py.get_type::<Picture>())?;
    kit::register_function_as(m, "_base_picture_line", base_picture_line_kit)
}
