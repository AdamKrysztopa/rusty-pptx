//! `pptx.presentation.Presentation`, `pptx.api.Presentation` and `PresentationPart`, the part
//! that holds the presentation element.

use crate::kit;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple};
use rusty_pptx_core::oxml::PyVal;
use rusty_pptx_core::presentation::{self as core, Dim};

use crate::convert::{percent_format, validate_slide_size};
use crate::element::{Element, write_answered};
use crate::kit::args::wrong_count;
use crate::kit::source::resolve_global;
use crate::kit::text::{int_to_py, small_int};
use crate::parts::{XmlPart, blank_xml_part};
use crate::shared::{ElementProxy, PartElementProxy};
use crate::slide_parts;
use crate::values::{LengthCls, length, length_class};

/// `Emu(value)` for the length a slide-size attribute read gave.
fn emu_to_py(py: Python<'_>, value: PyVal) -> PyResult<Py<PyAny>> {
    let PyVal::Length { emu, .. } = value else {
        return Ok(py.None());
    };
    match small_int(&emu) {
        Some(i) => length(py, LengthCls::Emu, i),
        None => Ok(length_class(py, LengthCls::Emu)?
            .call1((int_to_py(py, emu)?,))?
            .unbind()),
    }
}

/// PresentationML (PML) presentation.
///
/// Not intended to be constructed directly. Use :func:`pptx.Presentation` to open or
/// create a presentation.
#[kit::pyclass(
    name = "Presentation",
    module = "rusty_pptx.presentation",
    extends = PartElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct Presentation;

impl Presentation {
    fn element(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        ElementProxy::held_element(slf.as_super().as_super())
    }

    fn slide_dim(slf: &Bound<'_, Self>, dim: Dim) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let element = Presentation::element(slf)?;
        let element = element.bind(py);
        let Ok(el) = element.cast::<Element>() else {
            let sld_sz = element.getattr("sldSz")?;
            if sld_sz.is_none() {
                return Ok(py.None());
            }
            let name = if dim == Dim::Width { "cx" } else { "cy" };
            return Ok(sld_sz.getattr(name)?.unbind());
        };
        match el
            .get()
            .read(py, move |doc, n| core::slide_size(doc, n, dim))?
        {
            Some(v) => emu_to_py(py, v),
            None => Ok(py.None()),
        }
    }

    fn set_slide_dim(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>, dim: Dim) -> PyResult<()> {
        let py = slf.py();
        let element = Presentation::element(slf)?;
        let element = element.bind(py);
        let Ok(el) = element.cast::<Element>() else {
            let sld_sz = element.call_method0("get_or_add_sldSz")?;
            let name = if dim == Dim::Width { "cx" } else { "cy" };
            return sld_sz.setattr(name, value);
        };
        let sld_sz = el.get().write(py, core::add_slide_size)?;
        let text = validate_slide_size(value)?;
        write_answered(py, sld_sz, move |doc, sld_sz| {
            core::set_slide_size_text(doc, sld_sz, dim, &text)
        })
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.presentation.Presentation", gc)]
impl Presentation {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(PartElementProxy::blank())
            .add_subclass(Presentation)
    }

    /// |CoreProperties| instance for this presentation.
    ///
    /// Provides read/write access to the Dublin Core document properties for the presentation.
    #[getter]
    fn core_properties<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("part")?.getattr("core_properties")
    }

    /// Writes this presentation to `file`.
    ///
    /// `file` can be either a file-path or a file-like object open for writing bytes.
    #[pyo3(signature = (*args, **kwargs))]
    fn save<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<()> {
        let [file] = kit::bind!("pptx.presentation.Presentation.save", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.getattr("part")?.call_method1("save", (file,)).map(drop)
    }

    /// Height of slides in this presentation, in English Metric Units (EMU).
    ///
    /// Returns |None| if no slide width is defined. Read/write.
    #[getter]
    fn slide_height(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        Presentation::slide_dim(slf, Dim::Height)
    }

    #[setter]
    fn set_slide_height(slf: &Bound<'_, Self>, height: &Bound<'_, PyAny>) -> PyResult<()> {
        Presentation::set_slide_dim(slf, height, Dim::Height)
    }

    /// |SlideLayouts| collection belonging to the first |SlideMaster| of this presentation.
    ///
    /// A presentation can have more than one slide master and each master will have its own set
    /// of layouts. This property is a convenience for the common case where the presentation has
    /// only a single slide master.
    #[getter]
    fn slide_layouts<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("slide_masters")?
            .get_item(0)?
            .getattr("slide_layouts")
    }

    /// The |NotesMaster| object for this presentation.
    ///
    /// If the presentation does not have a notes master, one is created from a default template.
    /// The same single instance is returned on each call.
    #[getter]
    fn notes_master<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("part")?.getattr("notes_master")
    }

    /// First |SlideMaster| object belonging to this presentation. Typically,
    /// presentations have only a single slide master. This property provides
    /// simpler access in that common case.
    #[getter]
    fn slide_master<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("slide_masters")?.get_item(0)
    }

    /// Width of slides in this presentation, in English Metric Units (EMU).
    ///
    /// Returns |None| if no slide width is defined. Read/write.
    #[getter]
    fn slide_width(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        Presentation::slide_dim(slf, Dim::Width)
    }

    #[setter]
    fn set_slide_width(slf: &Bound<'_, Self>, width: &Bound<'_, PyAny>) -> PyResult<()> {
        Presentation::set_slide_dim(slf, width, Dim::Width)
    }
}

/// Part containing the presentation XML: the top level class in the object model.
#[kit::pyclass(
    name = "PresentationPart",
    module = "rusty_pptx.parts.presentation",
    extends = XmlPart,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct PresentationPart;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.presentation.PresentationPart", gc)]
impl PresentationPart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        blank_xml_part().add_subclass(PresentationPart)
    }

    /// Return (rId, slide) pair of a newly created blank slide.
    ///
    /// New slide inherits appearance from the layout identified by `slide_layout`. The new
    /// slide is related to this part by the returned rId.
    fn add_slide<'py>(
        slf: &Bound<'py, Self>,
        slide_layout: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let partname = slide_parts::next_slide_partname(slf.as_any())?;
        let slide_layout_part = slide_layout.getattr("part")?;
        let slide_part = py
            .import("rusty_pptx.parts.slide")?
            .getattr("SlidePart")?
            .call_method1(
                "new",
                (partname, slf.getattr("package")?, slide_layout_part),
            )?;
        let r_id = slf.call_method1(
            "relate_to",
            (&slide_part, rusty_pptx_core::opc::constants::rt::SLIDE),
        )?;
        PyTuple::new(py, [r_id, slide_part.getattr("slide")?])
    }

    /// Return optional |Slide| object identified by unique `slide_id`.
    ///
    /// Returns |None| if not found.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_slide<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [slide_id] = kit::bind!(
            "pptx.parts.presentation.PresentationPart.get_slide",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        slide_parts::presentation_part_get_slide(slf.as_any(), &slide_id)
    }

    /// Return |Slide| object related to this package by `rId`.
    #[pyo3(signature = (*args, **kwargs))]
    fn related_slide<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [r_id] = kit::bind!(
            "pptx.parts.presentation.PresentationPart.related_slide",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        slf.call_method1("related_part", (r_id,))?.getattr("slide")
    }

    /// Return |SlideMaster| object related to this package by `rId`.
    #[allow(non_snake_case)]
    fn related_slide_master<'py>(
        slf: &Bound<'py, Self>,
        rId: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.call_method1("related_part", (rId,))?
            .getattr("slide_master")
    }

    /// Assign incrementing partnames to the slide parts identified by `rIds`.
    ///
    /// Partnames are like `/ppt/slides/slide9.xml` and are assigned in the order their id appears
    /// in the `rIds` sequence. The name portion is always `slide`. The number part forms a
    /// continuous sequence starting at 1 (e.g. 1, 2, ... 10, ...). The extension is always
    /// `.xml`.
    #[allow(non_snake_case)]
    fn rename_slide_parts(slf: &Bound<'_, Self>, rIds: &Bound<'_, PyAny>) -> PyResult<()> {
        slide_parts::rename_slide_parts(slf.as_any(), rIds)
    }

    /// Return the slide-id associated with `slide_part`.
    #[pyo3(signature = (*args, **kwargs))]
    fn slide_id<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [slide_part] = kit::bind!(
            "pptx.parts.presentation.PresentationPart.slide_id",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        slide_parts::presentation_part_slide_id(slf.as_any(), &slide_part)
    }

    /// Return |PackURI| instance containing next available slide partname.
    #[getter]
    fn _next_slide_partname<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slide_parts::next_slide_partname(slf.as_any())
    }

    /// A |CoreProperties| object for the presentation.
    ///
    /// Provides read/write access to the Dublin Core properties of this presentation.
    #[getter]
    fn core_properties<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("package")?.getattr("core_properties")
    }

    /// Save this presentation package to `path_or_stream`.
    ///
    /// `path_or_stream` can be either a path to a filesystem location (a string) or a
    /// file-like object.
    fn save(slf: &Bound<'_, Self>, path_or_stream: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.getattr("package")?
            .call_method1("save", (path_or_stream,))
            .map(drop)
    }
}

/// A |Presentation| object providing access to the content of this presentation.
#[guard_macros::guarded]
#[kit::pyfunction]
#[pyo3(name = "presentation")]
pub(crate) fn presentation_part_presentation<'py>(
    part: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = part.py();
    py.get_type::<Presentation>()
        .call1((part.getattr("_element")?, part))
}

/// The path to the built-in default .pptx package.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.api._default_pptx_path")]
#[pyo3(name = "_default_pptx_path")]
fn default_pptx_path<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
    let api = py.import("rusty_pptx.api")?;
    let os_path = resolve_global(&api, "os")?.getattr("path")?;
    let file = resolve_global(&api, "__file__")?;
    let thisdir = os_path.call_method1("split", (file,))?.get_item(0)?;
    resolve_global(&api, "os")?
        .getattr("path")?
        .call_method1("join", (thisdir, "templates", "default.pptx"))
}

/// Whether the main document part has a PowerPoint presentation content type.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.api._is_pptx_package")]
#[pyo3(name = "_is_pptx_package")]
fn is_pptx_package(prs_part: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = prs_part.py();
    let api = py.import("rusty_pptx.api")?;
    let presentation = resolve_global(&api, "CT")?.getattr("PML_PRESENTATION_MAIN")?;
    let macro_enabled = resolve_global(&api, "CT")?.getattr("PML_PRES_MACRO_MAIN")?;
    let valid = PyTuple::new(py, [presentation, macro_enabled])?;
    valid.contains(prs_part.getattr("content_type")?)
}

/// Return a |Presentation| object loaded from *pptx*, where *pptx* can be either a path to a
/// ``.pptx`` file (a string) or a file-like object. If *pptx* is missing or ``None``, the
/// built-in default presentation "template" is loaded.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.api.Presentation")]
#[pyo3(name = "Presentation", signature = (pptx=None))]
pub(crate) fn api_presentation<'py>(
    py: Python<'py>,
    pptx: Option<Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let api = py.import("rusty_pptx.api")?;
    let pptx = match pptx {
        Some(p) if !p.is_none() => p,
        _ => resolve_global(&api, "_default_pptx_path")?.call0()?,
    };
    let presentation_part = resolve_global(&api, "Package")?
        .call_method1("open", (&pptx,))?
        .getattr("main_document_part")?;
    if !resolve_global(&api, "_is_pptx_package")?
        .call1((&presentation_part,))?
        .is_truthy()?
    {
        let content_type = presentation_part.getattr("content_type")?;
        let msg = percent_format(
            py,
            "file '%s' is not a PowerPoint file, content type is '%s'",
            (&pptx, &content_type),
        )?;
        return Err(pyo3::exceptions::PyValueError::new_err((msg.unbind(),)));
    }
    presentation_part.getattr("presentation")
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Presentation>(m)?;
    crate::shared::plain_name(&m.py().get_type::<Presentation>())?;
    kit::register::<PresentationPart>(m)?;
    kit::register_function_as(m, "_api_presentation", api_presentation_kit)?;
    kit::register_function_as(m, "_api_default_pptx_path", default_pptx_path_kit)?;
    kit::register_function_as(m, "_api_is_pptx_package", is_pptx_package_kit)?;
    kit::register_function_as(
        m,
        "_presentation_part_presentation",
        presentation_part_presentation_kit,
    )?;
    Ok(())
}
