//! Notes: `NotesMaster`, `NotesSlide`, `NotesMasterPart`, `NotesSlidePart`, the notes shape
//! collections and the `PresentationPart` / `SlidePart` members that create and find them. Each
//! member performs the steps upstream performs through the same attributes, so a stand-in part or
//! package reaches the error upstream reaches.

use pyo3::exceptions::PyKeyError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple, PyType};
use rusty_pptx_core::opc::constants::{ct, rt};

use crate::kit;
use crate::shapes::{base_shape_factory, construct, is_placeholder_sp, placeholder_type};
use crate::shapetree::{BasePlaceholders, BaseShapes, MasterPlaceholders, shapes_chain};
use crate::shared::{ElementProxy, PartElementProxy, plain_name};
use crate::slide::{BaseMaster, BaseSlide, element_attr, with_handled_exception};
use crate::slide_parts::{BaseSlidePart, init_base_slide_part};
use crate::values::pack_uri;

fn import<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(module)?.getattr(name)
}

fn slide_global<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    kit::source::resolve_global(&py.import("rusty_pptx.parts.slide")?, name)
}

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn base_slide_chain() -> PyClassInitializer<BaseSlide> {
    PyClassInitializer::from(ElementProxy::blank())
        .add_subclass(PartElementProxy::blank())
        .add_subclass(BaseSlide)
}

/// `part.part_related_by(reltype)`, with the `KeyError` upstream's `except KeyError` catches
/// told apart from every other failure.
fn part_related_by<'py>(
    part: &Bound<'py, PyAny>,
    reltype: &str,
) -> PyResult<Result<Bound<'py, PyAny>, PyErr>> {
    match part.call_method1("part_related_by", (reltype,)) {
        Ok(found) => Ok(Ok(found)),
        Err(e) if e.is_instance_of::<PyKeyError>(part.py()) => Ok(Err(e)),
        Err(e) => Err(e),
    }
}

/// Run the notes factory with the active exception from the relationship lookup.
fn handled<'py, T>(
    py: Python<'py>,
    caught: PyErr,
    body: impl FnOnce() -> PyResult<T>,
) -> PyResult<T> {
    let caught = caught.into_value(py);
    with_handled_exception(caught.bind(py), body)
}

// ----------------------------------------------------------------------------- NotesMaster

/// Proxy for the notes master XML document.
///
/// Provides access to shapes, the most commonly used of which are placeholders.
#[kit::pyclass(
    name = "NotesMaster",
    module = "rusty_pptx.slide",
    extends = BaseMaster,
    subclass,
    frozen,
    weakref
)]
pub struct NotesMaster;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide.NotesMaster", gc)]
impl NotesMaster {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        base_slide_chain()
            .add_subclass(BaseMaster)
            .add_subclass(NotesMaster)
    }
}

// ----------------------------------------------------------------------------- NotesSlide

/// Notes slide object.
///
/// Provides access to slide notes placeholder and other shapes on the notes handout page.
#[kit::pyclass(
    name = "NotesSlide",
    module = "rusty_pptx.slide",
    extends = BaseSlide,
    subclass,
    frozen,
    weakref
)]
pub struct NotesSlide;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide.NotesSlide", gc)]
impl NotesSlide {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        base_slide_chain().add_subclass(NotesSlide)
    }

    /// Selectively add placeholder shape elements from `notes_master`.
    ///
    /// Selected placeholder shape elements from `notes_master` are added to the shapes collection
    /// of this notes slide. Z-order of placeholders is preserved. Certain placeholders (header,
    /// date, footer) are not cloned.
    #[pyo3(signature = (*args, **kwargs))]
    fn clone_master_placeholders<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [notes_master] = kit::bind!(
            "pptx.slide.NotesSlide.clone_master_placeholders",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let shapes = slf.getattr("shapes")?;
        let members = import(py, "rusty_pptx.enum.shapes", "PP_PLACEHOLDER")?;
        let cloneable = PyTuple::new(
            py,
            [
                members.getattr("SLIDE_IMAGE")?,
                members.getattr("BODY")?,
                members.getattr("SLIDE_NUMBER")?,
            ],
        )?;
        for placeholder in notes_master.getattr("placeholders")?.try_iter()? {
            let placeholder = placeholder?;
            if cloneable.contains(placeholder.getattr("element")?.getattr("ph_type")?)? {
                shapes.call_method1("clone_placeholder", (placeholder,))?;
            }
        }
        Ok(())
    }

    /// The notes placeholder on this notes slide, the shape that contains the actual notes text.
    ///
    /// Return |None| if no notes placeholder is present; while this is probably uncommon, it can
    /// happen if the notes master does not have a body placeholder, or if the notes placeholder
    /// has been deleted from the notes slide.
    #[getter]
    fn notes_placeholder<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let body = import(py, "rusty_pptx.enum.shapes", "PP_PLACEHOLDER")?.getattr("BODY")?;
        for placeholder in slf.getattr("placeholders")?.try_iter()? {
            let placeholder = placeholder?;
            if placeholder
                .getattr("placeholder_format")?
                .getattr("type")?
                .eq(&body)?
            {
                return Ok(placeholder);
            }
        }
        Ok(py.None().into_bound(py))
    }

    /// The text frame of the notes placeholder on this notes slide.
    ///
    /// |None| if there is no notes placeholder. This is a shortcut to accommodate the common case
    /// of simply adding "notes" text to the notes "page".
    #[getter]
    fn notes_text_frame<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let notes_placeholder = slf.getattr("notes_placeholder")?;
        if notes_placeholder.is_none() {
            return Ok(notes_placeholder);
        }
        notes_placeholder.getattr("text_frame")
    }
}

/// Instance of |NotesSlidePlaceholders| for this notes-slide.
///
/// Contains the sequence of placeholder shapes in this notes slide.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.slide.NotesSlide.placeholders")]
fn notes_slide_placeholders<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let sp_tree = slf.getattr("element")?.getattr("spTree")?;
    py.get_type::<NotesSlidePlaceholders>()
        .call1((sp_tree, slf))
}

/// Sequence of shape objects appearing on this notes slide.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.slide.NotesSlide.shapes")]
fn notes_slide_shapes<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let sp_tree = element_attr(slf)?.getattr("spTree")?;
    py.get_type::<NotesSlideShapes>().call1((sp_tree, slf))
}

// ----------------------------------------------------------------------------- shape collections

/// Sequence of shapes appearing on a notes slide.
///
/// The first shape in the sequence is the backmost in z-order and the last shape is topmost.
/// Supports indexed access, len(), index(), and iteration.
#[kit::pyclass(
    name = "NotesSlideShapes",
    module = "rusty_pptx.shapes.shapetree",
    extends = BaseShapes,
    subclass,
    frozen,
    weakref,
    sequence
)]
pub struct NotesSlideShapes;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.shapetree.NotesSlideShapes", gc)]
impl NotesSlideShapes {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        shapes_chain().add_subclass(NotesSlideShapes)
    }

    /// Return the base name for a placeholder of `ph_type` in this shape collection.
    ///
    /// A notes slide uses a different name for the body placeholder and has some unique
    /// placeholder types, so this method overrides the default in the base class.
    #[pyo3(signature = (*args, **kwargs))]
    fn ph_basename<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [ph_type] = kit::bind!(
            "pptx.shapes.shapetree.NotesSlideShapes.ph_basename",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let members = import(py, "rusty_pptx.enum.shapes", "PP_PLACEHOLDER")?;
        let table = PyDict::new(py);
        for (name, text) in [
            ("BODY", "Notes Placeholder"),
            ("DATE", "Date Placeholder"),
            ("FOOTER", "Footer Placeholder"),
            ("HEADER", "Header Placeholder"),
            ("SLIDE_IMAGE", "Slide Image Placeholder"),
            ("SLIDE_NUMBER", "Slide Number Placeholder"),
        ] {
            table.set_item(members.getattr(name)?, text)?;
        }
        table.into_any().get_item(ph_type)
    }

    /// Return appropriate shape object for `shape_elm` appearing on a notes slide.
    fn _shape_factory<'py>(
        slf: &Bound<'py, Self>,
        shape_elm: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        notes_slide_shape_factory(shape_elm, slf.as_any())
    }
}

/// Sequence of placeholder shapes on a notes slide.
#[kit::pyclass(
    name = "NotesSlidePlaceholders",
    module = "rusty_pptx.shapes.shapetree",
    extends = MasterPlaceholders,
    subclass,
    frozen,
    weakref,
    sequence
)]
pub struct NotesSlidePlaceholders;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.shapetree.NotesSlidePlaceholders", gc)]
impl NotesSlidePlaceholders {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        shapes_chain()
            .add_subclass(BasePlaceholders)
            .add_subclass(MasterPlaceholders)
            .add_subclass(NotesSlidePlaceholders)
    }

    /// Return an instance of the appropriate placeholder proxy class for `placeholder_elm`.
    fn _shape_factory<'py>(
        slf: &Bound<'py, Self>,
        placeholder_elm: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        notes_slide_shape_factory(placeholder_elm, slf.as_any())
    }
}

/// Return appropriate shape object for `shape_elm` appearing on a notes slide.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.shapes.shapetree._NotesSlideShapeFactory")]
#[pyo3(name = "_NotesSlideShapeFactory", signature = (*args, **kwargs))]
fn notes_slide_shape_factory_entry<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [shape_elm, parent] = kit::bind!(
        "pptx.shapes.shapetree._NotesSlideShapeFactory",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    notes_slide_shape_factory(&shape_elm, &parent)
}

fn notes_slide_shape_factory<'py>(
    shape_elm: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    if is_placeholder_sp(shape_elm)? {
        return construct(
            placeholder_type(shape_elm.py(), "NotesSlidePlaceholder")?,
            shape_elm,
            parent,
        );
    }
    base_shape_factory(shape_elm, parent)
}

// ----------------------------------------------------------------------------- parts

/// Notes master part.
///
/// Corresponds to package file `ppt/notesMasters/notesMaster1.xml`.
#[kit::pyclass(
    name = "NotesMasterPart",
    module = "rusty_pptx.parts.slide",
    extends = BaseSlidePart,
    subclass,
    frozen,
    weakref
)]
pub struct NotesMasterPart;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.slide.NotesMasterPart", gc)]
impl NotesMasterPart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        init_base_slide_part().add_subclass(NotesMasterPart)
    }

    /// Create and return a default notes master part, including creating the new theme it
    /// requires.
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn create_default<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [package] = kit::bind!(
            "pptx.parts.slide.NotesMasterPart.create_default",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let notes_master_part = cls.call_method1("_new", (&package,))?;
        let theme_part = cls.call_method1("_new_theme_part", (&package,))?;
        notes_master_part.call_method1("relate_to", (theme_part, rt::THEME))?;
        Ok(notes_master_part)
    }

    /// Create and return a standalone, default notes master part based on the built-in template
    /// (without any related parts, such as theme).
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _new<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let [package] = kit::bind!("pptx.parts.slide.NotesMasterPart._new", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        py.get_type::<NotesMasterPart>().call1((
            pack_uri(py, "/ppt/notesMasters/notesMaster1.xml")?,
            ct::PML_NOTES_MASTER,
            package,
            slide_global(py, "CT_NotesMaster")?.call_method0("new_default")?,
        ))
    }

    /// Return new default theme-part suitable for use with a notes master.
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _new_theme_part<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let [package] = kit::bind!(
            "pptx.parts.slide.NotesMasterPart._new_theme_part",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let xml_part = slide_global(py, "XmlPart")?;
        let partname = package.call_method1("next_partname", ("/ppt/theme/theme%d.xml",))?;
        xml_part.call1((
            partname,
            ct::OFC_THEME,
            &package,
            slide_global(py, "CT_OfficeStyleSheet")?.call_method0("new_default")?,
        ))
    }
}

/// The |NotesMaster| object that proxies this notes master part.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.slide.NotesMasterPart.notes_master")]
fn notes_master_part_notes_master<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.py()
        .get_type::<NotesMaster>()
        .call1((slf.getattr("_element")?, slf))
}

/// Notes slide part.
///
/// Contains the slide notes content and the layout for the slide handout page. Corresponds to
/// package file `ppt/notesSlides/notesSlide[1-9][0-9]*.xml`.
#[kit::pyclass(
    name = "NotesSlidePart",
    module = "rusty_pptx.parts.slide",
    extends = BaseSlidePart,
    subclass,
    frozen,
    weakref
)]
pub struct NotesSlidePart;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.parts.slide.NotesSlidePart", gc)]
impl NotesSlidePart {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        init_base_slide_part().add_subclass(NotesSlidePart)
    }

    /// Return new |NotesSlidePart| for the slide in `slide_part`.
    ///
    /// The new notes-slide part is based on the (singleton) notes master and related to both the
    /// notes-master part and `slide_part`. If no notes-master is present, one is created based on
    /// the default template.
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    #[allow(clippy::new_ret_no_self)]
    fn new<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [package, slide_part] =
            kit::bind!("pptx.parts.slide.NotesSlidePart.new", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        let notes_master_part = package
            .getattr("presentation_part")?
            .getattr("notes_master_part")?;
        let notes_slide_part = cls.call_method1(
            "_add_notes_slide_part",
            (&package, &slide_part, &notes_master_part),
        )?;
        let notes_slide = notes_slide_part.getattr("notes_slide")?;
        let clone = notes_slide.getattr("clone_master_placeholders")?;
        clone.call1((notes_master_part.getattr("notes_master")?,))?;
        Ok(notes_slide_part)
    }

    /// Create and return a new notes-slide part.
    ///
    /// The return part is fully related, but has no shape content (i.e. placeholders not cloned).
    #[classmethod]
    #[pyo3(signature = (*args, **kwargs))]
    fn _add_notes_slide_part<'py>(
        cls: &Bound<'py, PyType>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let [package, slide_part, notes_master_part] = kit::bind!(
            "pptx.parts.slide.NotesSlidePart._add_notes_slide_part",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        let partname =
            package.call_method1("next_partname", ("/ppt/notesSlides/notesSlide%d.xml",))?;
        let notes_slide_part = py.get_type::<NotesSlidePart>().call1((
            partname,
            ct::PML_NOTES_SLIDE,
            &package,
            slide_global(py, "CT_NotesSlide")?.call_method0("new")?,
        ))?;
        notes_slide_part.call_method1("relate_to", (notes_master_part, rt::NOTES_MASTER))?;
        notes_slide_part.call_method1("relate_to", (slide_part, rt::SLIDE))?;
        Ok(notes_slide_part)
    }
}

/// The |NotesMaster| object this notes slide inherits from.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.slide.NotesSlidePart.notes_master")]
fn notes_slide_part_notes_master<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.call_method1("part_related_by", (rt::NOTES_MASTER,))?
        .getattr("notes_master")
}

/// The |NotesSlide| object that proxies this notes slide part.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.slide.NotesSlidePart.notes_slide")]
fn notes_slide_part_notes_slide<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.py()
        .get_type::<NotesSlide>()
        .call1((slf.getattr("_element")?, slf))
}

// ----------------------------------------------------------------------------- SlidePart members

/// `True` if this slide has a notes slide, `False` otherwise.
pub(crate) fn slide_part_has_notes_slide(slf: &Bound<'_, PyAny>) -> PyResult<bool> {
    Ok(part_related_by(slf, rt::NOTES_SLIDE)?.is_ok())
}

/// A newly created |NotesSlidePart| object related to this slide part.
///
/// Caller is responsible for ensuring this slide doesn't already have a notes slide part.
pub(crate) fn slide_part_add_notes_slide_part<'py>(
    slf: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let notes_slide_part = py
        .get_type::<NotesSlidePart>()
        .call_method1("new", (slf.getattr("package")?, slf))?;
    slf.call_method1("relate_to", (&notes_slide_part, rt::NOTES_SLIDE))?;
    Ok(notes_slide_part)
}

/// The |NotesSlide| instance associated with this slide.
///
/// If the slide does not have a notes slide, a new one is created. The same single instance is
/// returned on each call.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.slide.SlidePart.notes_slide")]
fn slide_part_notes_slide<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let notes_slide_part = match part_related_by(slf, rt::NOTES_SLIDE)? {
        Ok(found) => found,
        Err(caught) => handled(py, caught, || slf.call_method0("_add_notes_slide_part"))?,
    };
    notes_slide_part.getattr("notes_slide")
}

// ----------------------------------------------------------------------------- PresentationPart members

/// The |NotesMaster| object for this presentation.
///
/// If the presentation does not have a notes master, one is created from a default template. The
/// same single instance is returned on each call.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.presentation.PresentationPart.notes_master")]
fn presentation_part_notes_master<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("notes_master_part")?.getattr("notes_master")
}

/// The |NotesMasterPart| object for this presentation.
///
/// If the presentation does not have a notes master, one is created from a default template. The
/// same single instance is returned on each call.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.parts.presentation.PresentationPart.notes_master_part")]
fn presentation_part_notes_master_part<'py>(
    slf: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    match part_related_by(slf, rt::NOTES_MASTER)? {
        Ok(found) => Ok(found),
        Err(caught) => handled(py, caught, || {
            let module = py.import("rusty_pptx.parts.presentation")?;
            let notes_master_part = kit::source::resolve_global(&module, "NotesMasterPart")?
                .call_method1("create_default", (slf.getattr("package")?,))?;
            slf.call_method1("relate_to", (&notes_master_part, rt::NOTES_MASTER))?;
            Ok(notes_master_part)
        }),
    }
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
        NotesMaster,
        NotesSlide,
        NotesSlideShapes,
        NotesSlidePlaceholders,
        NotesMasterPart,
        NotesSlidePart,
    );
    kit::register_function(m, notes_slide_shape_factory_entry_kit)?;
    kit::register_function_as(m, "_notes_slide_placeholders", notes_slide_placeholders_kit)?;
    kit::register_function_as(m, "_notes_slide_shapes", notes_slide_shapes_kit)?;
    kit::register_function_as(
        m,
        "_notes_master_part_notes_master",
        notes_master_part_notes_master_kit,
    )?;
    kit::register_function_as(
        m,
        "_notes_slide_part_notes_master",
        notes_slide_part_notes_master_kit,
    )?;
    kit::register_function_as(
        m,
        "_notes_slide_part_notes_slide",
        notes_slide_part_notes_slide_kit,
    )?;
    kit::register_function_as(m, "_slide_part_notes_slide", slide_part_notes_slide_kit)?;
    kit::register_function_as(
        m,
        "_presentation_part_notes_master",
        presentation_part_notes_master_kit,
    )?;
    kit::register_function_as(
        m,
        "_presentation_part_notes_master_part",
        presentation_part_notes_master_part_kit,
    )?;
    Ok(())
}
