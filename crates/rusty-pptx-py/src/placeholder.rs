//! `pptx.shapes.placeholder`: the dimension-inheriting mixin, the placeholder base-lookups and the
//! picture-placeholder insertion. The placeholder classes themselves are declared in Python over
//! `_InheritsDimensions` and the shape classes, as upstream builds them from several bases.

use pyo3::exceptions::PyNotImplementedError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple, PyType};

use crate::kit;
use crate::shapes::{read_member, write_member};

fn shape_types<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
    py.import("rusty_pptx.enum.shapes")?
        .getattr("MSO_SHAPE_TYPE")
}

fn ph_types<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
    py.import("rusty_pptx.enum.shapes")?
        .getattr("PP_PLACEHOLDER")
}

fn placeholder_class<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import("rusty_pptx.shapes.placeholder")?.getattr(name)
}

/// `getattr(target, name)` for a name that may be any object: the interpreter words a name that
/// is not a string.
fn getattr_named<'py>(
    target: &Bound<'py, PyAny>,
    name: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    match name.cast::<PyString>() {
        Ok(text) => target.getattr(text),
        Err(_) => name
            .py()
            .import("builtins")?
            .getattr("getattr")?
            .call1((target, name)),
    }
}

/// Mixin class that provides inherited dimension behavior.
///
/// Specifically, left, top, width, and height report the value from the layout placeholder where
/// they would have otherwise reported |None|. This behavior is distinctive to placeholders.
/// :meth:`_base_placeholder` must be overridden by all subclasses to provide lookup of the
/// appropriate base placeholder to inherit from.
pub struct InheritsDimensions;

/// The first entry for `name` in the dictionaries of `cls` and its bases: `inspect.getattr_static`
/// on a class.
fn static_attr<'py>(cls: &Bound<'py, PyType>, name: &str) -> PyResult<Option<Bound<'py, PyAny>>> {
    for base in cls.getattr("__mro__")?.try_iter()? {
        let dict = base?.getattr("__dict__")?;
        if dict.contains(name)? {
            return dict.get_item(name).map(Some);
        }
    }
    Ok(None)
}

/// Whether the instance dictionary of `obj` holds `name`: a function assigned there is what
/// `obj.name(...)` calls, ahead of the class's.
fn instance_has(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<bool> {
    match obj.getattr("__dict__") {
        Ok(dict) => dict.contains(name),
        Err(_) => Ok(false),
    }
}

/// Whether `super(mixin, obj).name`, for an `obj` of `cls`, is answered by one of this library's
/// classes, whose upstream reads the value through the Shape and oxml accessors, and not by a plain
/// attribute of the user's.
fn reads_through_accessor(
    cls: &Bound<'_, PyType>,
    mixin: &Bound<'_, PyAny>,
    name: &str,
) -> PyResult<bool> {
    let mut past = false;
    for base in cls.getattr("__mro__")?.try_iter()? {
        let base = base?;
        if past && base.getattr("__dict__")?.contains(name)? {
            let module = base.getattr("__module__")?;
            return Ok(module.extract::<String>()?.starts_with("rusty_pptx"));
        }
        past |= base.is(mixin);
    }
    Ok(false)
}

/// Python frames upstream holds for each placeholder it passes through when it inherits a value:
/// the property, `_effective_value` and `_inherited_value`.
const FRAMES_PER_LEVEL: usize = 3;
/// On CPython 3.9 and 3.10 the builtin `getattr` of each lap of upstream's chain counts as well.
const FRAMES_PER_LEVEL_BEFORE_3_11: usize = 4;
/// What the end of upstream's chain, a read through python-pptx's own accessors, holds deeper than
/// the native read that replaces it, on 3.9 and 3.10 (`tests/test_t20c_binding.py`). A chain that
/// ends in a plain attribute holds one more than its laps on every interpreter before 3.12
/// (`tests/test_recursion_legacy_walks.py`).
const LEAF_BEFORE_3_11: usize = 8;
/// The same on CPython 3.11, where upstream's builtin calls count until they specialize.
const LEAF_3_11: usize = 14;
/// C units a lap holds on CPython 3.12, whose C counter upstream's recursion fills before a raised
/// frame limit does: at limit 100000 python-pptx first fails at 4996 links, this at 4993
/// (`tests/test_recursion_py312.py`).
const UNITS_PER_LEVEL_3_12: usize = 2;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder._InheritsDimensions",
    export = "_InheritsDimensions",
    repr = object
)]
impl InheritsDimensions {
    /// The effective height of this placeholder shape; its directly-applied height if it has one, otherwise the height of its parent layout placeholder.
    #[getter]
    fn height<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.call_method1("_effective_value", ("height",))
    }

    #[setter(height)]
    fn set_height(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&slf.getattr("_element")?, "cy", value)
    }

    /// The effective left of this placeholder shape; its directly-applied left if it has one, otherwise the left of its parent layout placeholder.
    #[getter]
    fn left<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.call_method1("_effective_value", ("left",))
    }

    #[setter(left)]
    fn set_left(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&slf.getattr("_element")?, "x", value)
    }

    /// Member of :ref:`MsoShapeType` specifying the type of this shape.
    ///
    /// Unconditionally ``MSO_SHAPE_TYPE.PLACEHOLDER`` in this case. Read-only.
    #[getter]
    fn shape_type<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        shape_types(slf.py())?.getattr("PLACEHOLDER")
    }

    /// The effective top of this placeholder shape; its directly-applied top if it has one, otherwise the top of its parent layout placeholder.
    #[getter]
    fn top<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.call_method1("_effective_value", ("top",))
    }

    #[setter(top)]
    fn set_top(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&slf.getattr("_element")?, "y", value)
    }

    /// The effective width of this placeholder shape; its directly-applied width if it has one, otherwise the width of its parent layout placeholder.
    #[getter]
    fn width<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.call_method1("_effective_value", ("width",))
    }

    #[setter(width)]
    fn set_width(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&slf.getattr("_element")?, "cx", value)
    }

    /// Return the layout or master placeholder shape this placeholder inherits from.
    ///
    /// Not to be confused with an instance of |BasePlaceholder| (necessarily).
    #[getter]
    fn _base_placeholder(_slf: &Bound<'_, PyAny>) -> PyResult<()> {
        Err(PyNotImplementedError::new_err(
            "Must be implemented by all subclasses.",
        ))
    }

    /// The effective value of *attr_name* on this placeholder shape.
    ///
    /// Its directly-applied value if it has one, otherwise the value on the layout placeholder it
    /// inherits from. Upstream recurses once for each placeholder in the chain (the property of the
    /// base calls its `_effective_value`); here the chain is walked in a loop while the base takes
    /// that same path, and the recursion accounting charges the frames upstream's calls would hold.
    fn _effective_value<'py>(
        slf: &Bound<'py, PyAny>,
        attr_name: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let text = attr_name
            .cast::<PyString>()
            .ok()
            .map(|n| n.to_cow().map(|t| t.into_owned()))
            .transpose()?;
        let mixin = placeholder_class(py, "_InheritsDimensions")?.cast_into::<PyType>()?;
        let own = mixin.getattr("__dict__")?;
        let (own_effective, own_inherited) = (
            own.get_item("_effective_value")?,
            own.get_item("_inherited_value")?,
        );
        let own_property = text.as_deref().and_then(|t| own.get_item(t).ok());
        let same = |found: Option<Bound<'py, PyAny>>, want: &Bound<'py, PyAny>| {
            found.is_some_and(|f| f.is(want))
        };
        let mut frames = kit::recursion::RecursionScope::keeping_entry_frame(py)?;
        let mut current = slf.clone();
        let mut level = 0usize;
        loop {
            let directly_applied = getattr_named(
                pyo3::types::PySuper::new(&mixin, &current)?.as_any(),
                attr_name,
            )?;
            if !directly_applied.is_none() {
                return Ok(directly_applied);
            }
            let current_type = current.get_type();
            if !same(
                static_attr(&current_type, "_inherited_value")?,
                &own_inherited,
            ) || instance_has(&current, "_inherited_value")?
            {
                return current.call_method1("_inherited_value", (attr_name,));
            }
            let base = current.getattr("_base_placeholder")?;
            if base.is_none() {
                return Ok(base);
            }
            let base_type = base.get_type();
            let recurses = match (&own_property, &text) {
                (Some(property), Some(text)) => {
                    same(static_attr(&base_type, text)?, property)
                        && same(static_attr(&base_type, "_effective_value")?, &own_effective)
                        && same(static_attr(&base_type, "_inherited_value")?, &own_inherited)
                        && !instance_has(&base, "_effective_value")?
                        && !instance_has(&base, "_inherited_value")?
                }
                _ => false,
            };
            if !recurses {
                return getattr_named(&base, attr_name);
            }
            level += 1;
            let leaf = match &text {
                Some(text) if kit::recursion::is_legacy() => {
                    if reads_through_accessor(&base_type, mixin.as_any(), text)? {
                        kit::recursion::per_interpreter(0, LEAF_3_11, LEAF_BEFORE_3_11)
                    } else {
                        kit::recursion::per_interpreter(0, 1, 1)
                    }
                }
                _ => 0,
            };
            let lap = kit::recursion::per_interpreter(
                FRAMES_PER_LEVEL,
                FRAMES_PER_LEVEL,
                FRAMES_PER_LEVEL_BEFORE_3_11,
            );
            frames.enter(lap * level + leaf)?;
            if py.version_info() >= (3, 12) && py.version_info() < (3, 13) {
                frames.units(UNITS_PER_LEVEL_3_12)?;
            }
            current = base;
        }
    }

    /// Return the attribute value, e.g. 'width' of the base placeholder this placeholder inherits from.
    fn _inherited_value<'py>(
        slf: &Bound<'py, PyAny>,
        attr_name: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let base_placeholder = slf.getattr("_base_placeholder")?;
        if base_placeholder.is_none() {
            return Ok(base_placeholder);
        }
        getattr_named(&base_placeholder, attr_name)
    }
}

// ----------------------------------------------------------------------------- base lookups

/// `layout.placeholders.get(idx=idx)` for a slide-side placeholder.
fn slide_base_placeholder<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let part = slf.getattr("part")?;
    let layout = part.getattr("slide_layout")?;
    let idx = read_member(&slf.getattr("_element")?, "ph_idx")?;
    let kwargs = PyDict::new(slf.py());
    kwargs.set_item("idx", idx)?;
    layout
        .getattr("placeholders")?
        .call_method("get", (), Some(&kwargs))
}

/// The master placeholder a layout placeholder inherits from.
fn layout_base_placeholder<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let members = ph_types(py)?;
    let table = PyDict::new(py);
    for (key, value) in [
        ("BODY", "BODY"),
        ("CHART", "BODY"),
        ("BITMAP", "BODY"),
        ("CENTER_TITLE", "TITLE"),
        ("ORG_CHART", "BODY"),
        ("DATE", "DATE"),
        ("FOOTER", "FOOTER"),
        ("MEDIA_CLIP", "BODY"),
        ("OBJECT", "BODY"),
        ("PICTURE", "BODY"),
        ("SLIDE_NUMBER", "SLIDE_NUMBER"),
        ("SUBTITLE", "BODY"),
        ("TABLE", "BODY"),
        ("TITLE", "TITLE"),
    ] {
        table.set_item(members.getattr(key)?, members.getattr(value)?)?;
    }
    let base_ph_type = table
        .as_any()
        .get_item(read_member(&slf.getattr("_element")?, "ph_type")?)?;
    let slide_master = slf.getattr("part")?.getattr("slide_master")?;
    slide_master
        .getattr("placeholders")?
        .call_method1("get", (base_ph_type, py.None()))
}

/// The notes master placeholder a notes slide placeholder inherits from.
fn notes_base_placeholder<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let notes_master = slf.getattr("part")?.getattr("notes_master")?;
    let ph_type = read_member(&slf.getattr("element")?, "ph_type")?;
    let kwargs = PyDict::new(slf.py());
    kwargs.set_item("ph_type", ph_type)?;
    notes_master
        .getattr("placeholders")?
        .call_method("get", (), Some(&kwargs))
}

fn sp_member<'py>(slf: &Bound<'py, PyAny>, member: &'static str) -> PyResult<Bound<'py, PyAny>> {
    read_member(&slf.getattr("_sp")?, member)
}

/// `nv_pr._insert_ph(ph)`: add `ph` as the child `p:ph` of an `nvPr` element, in sequence.
fn insert_ph(nv_pr: &Bound<'_, PyAny>, ph: &Bound<'_, PyAny>) -> PyResult<()> {
    let successors = rusty_pptx_core::oxml::class_by_name("CT_ApplicationNonVisualDrawingProps")
        .and_then(|class| {
            rusty_pptx_core::oxml::CLASSES[class]
                .children
                .iter()
                .find(|child| child.prop == "ph")
        })
        .map(|child| child.successors)
        .ok_or_else(|| {
            pyo3::exceptions::PyRuntimeError::new_err("the schema has no p:ph child declaration")
        })?;
    let mut args = vec![ph.clone()];
    args.extend(
        successors
            .iter()
            .map(|t| PyString::new(ph.py(), t).into_any()),
    );
    nv_pr
        .call_method1("insert_element_before", PyTuple::new(ph.py(), args)?)
        .map(drop)
}

/// Base class for placeholders on slides.
///
/// Provides common behaviors such as inherited dimensions.
pub struct BaseSlidePlaceholder;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder._BaseSlidePlaceholder",
    bases = [InheritsDimensions, crate::shapes::Shape],
    export = "_BaseSlidePlaceholder"
)]
impl BaseSlidePlaceholder {
    /// Boolean indicating whether this shape is a placeholder. Unconditionally |True| in this case.
    #[getter]
    fn is_placeholder(_slf: &Bound<'_, PyAny>) -> bool {
        true
    }

    /// Member of :ref:`MsoShapeType` specifying the type of this shape.
    ///
    /// Unconditionally ``MSO_SHAPE_TYPE.PLACEHOLDER`` in this case. Read-only.
    #[getter]
    fn shape_type<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        shape_types(slf.py())?.getattr("PLACEHOLDER")
    }

    /// Return the layout placeholder this slide placeholder inherits from.
    /// Not to be confused with an instance of |BasePlaceholder| (necessarily).
    #[getter]
    fn _base_placeholder<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slide_base_placeholder(slf)
    }

    /// Substitute *element* for this placeholder element in the shapetree.
    ///
    /// This placeholder's `._element` attribute is set to |None| and its original element is free for
    /// garbage collection. Any attribute access (including a method call) on this placeholder after
    /// this call raises |AttributeError|.
    fn _replace_placeholder_with<'py>(
        slf: &Bound<'py, PyAny>,
        element: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let current = slf.getattr("_element")?;
        let nv_pr = read_member(&element.getattr("_nvXxPr")?, "nvPr")?;
        insert_ph(&nv_pr, &read_member(&current, "ph")?)?;
        current.call_method1("addprevious", (element,))?;
        current
            .call_method0("getparent")?
            .call_method1("remove", (&current,))?;
        slf.setattr("_element", py.None())?;
        Ok(py.None().into_bound(py))
    }
}

/// Base class for placeholder subclasses that differentiate the varying behaviors of
/// placeholders on a master, layout, and slide.
pub struct BasePlaceholder;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder.BasePlaceholder",
    bases = [crate::shapes::Shape],
    export = "BasePlaceholder"
)]
impl BasePlaceholder {
    /// Integer placeholder 'idx' attribute, e.g. 0
    #[getter]
    fn idx<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        sp_member(slf, "ph_idx")
    }

    /// Placeholder orientation, e.g. ST_Direction.HORZ
    #[getter]
    fn orient<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        sp_member(slf, "ph_orient")
    }

    /// Placeholder type, e.g. PP_PLACEHOLDER.CENTER_TITLE
    #[getter]
    fn ph_type<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        sp_member(slf, "ph_type")
    }

    /// Placeholder 'sz' attribute, e.g. ST_PlaceholderSize.FULL
    #[getter]
    fn sz<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        sp_member(slf, "ph_sz")
    }
}

/// Placeholder shape on a slide layout.
///
/// Provides differentiated behavior for slide layout placeholders, in particular, inheriting
/// shape properties from the master placeholder having the same type, when a matching one exists.
pub struct LayoutPlaceholder;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder.LayoutPlaceholder",
    bases = [InheritsDimensions, crate::shapes::Shape],
    export = "LayoutPlaceholder"
)]
impl LayoutPlaceholder {
    /// Return the master placeholder this layout placeholder inherits from.
    #[getter]
    fn _base_placeholder<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        layout_base_placeholder(slf)
    }
}

/// Placeholder shape on a notes slide.
///
/// Inherits shape properties from the placeholder on the notes master that has the same type
/// (e.g. 'body').
pub struct NotesSlidePlaceholder;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder.NotesSlidePlaceholder",
    bases = [InheritsDimensions, crate::shapes::Shape],
    export = "NotesSlidePlaceholder"
)]
impl NotesSlidePlaceholder {
    /// Return the notes master placeholder this notes slide placeholder inherits from, or |None| if
    /// no placeholder of the matching type is present.
    #[getter]
    fn _base_placeholder<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        notes_base_placeholder(slf)
    }
}

/// Placeholder shape that can only accept a chart.
pub struct ChartPlaceholder;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder.ChartPlaceholder",
    bases = [BaseSlidePlaceholder],
    export = "ChartPlaceholder"
)]
impl ChartPlaceholder {
    /// Return a |PlaceholderGraphicFrame| object containing a new chart of `chart_type` depicting
    /// `chart_data` and having the same position and size as this placeholder. `chart_type` is one
    /// of the :ref:`XlChartType` enumeration values. `chart_data` is a |ChartData| object populated
    /// with the categories and series values for the chart. Note that the new |Chart| object is not
    /// returned directly. The chart object may be accessed using the
    /// :attr:`~.PlaceholderGraphicFrame.chart` property of the returned |PlaceholderGraphicFrame|
    /// object.
    fn insert_chart<'py>(
        slf: &Bound<'py, PyAny>,
        chart_type: &Bound<'py, PyAny>,
        chart_data: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let r_id = slf
            .getattr("part")?
            .call_method1("add_chart_part", (chart_type, chart_data))?;
        let graphic_frame = slf.call_method1(
            "_new_chart_graphicFrame",
            (
                r_id,
                slf.getattr("left")?,
                slf.getattr("top")?,
                slf.getattr("width")?,
                slf.getattr("height")?,
            ),
        )?;
        slf.call_method1("_replace_placeholder_with", (&graphic_frame,))?;
        placeholder_class(py, "PlaceholderGraphicFrame")?
            .call1((graphic_frame, slf.getattr("_parent")?))
    }

    /// Return a newly created `p:graphicFrame` element having the specified position and size and
    /// containing the chart identified by `rId`.
    #[allow(non_snake_case)]
    fn _new_chart_graphicFrame<'py>(
        slf: &Bound<'py, PyAny>,
        rId: &Bound<'py, PyAny>,
        x: &Bound<'py, PyAny>,
        y: &Bound<'py, PyAny>,
        cx: &Bound<'py, PyAny>,
        cy: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let (id_, name) = (slf.getattr("shape_id")?, slf.getattr("name")?);
        py.import("rusty_pptx.oxml.shapes.graphfrm")?
            .getattr("CT_GraphicalObjectFrame")?
            .call_method1("new_chart_graphicFrame", (id_, name, rId, x, y, cx, cy))
    }
}

/// Placeholder shape that can only accept a picture.
pub struct PicturePlaceholder;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder.PicturePlaceholder",
    bases = [BaseSlidePlaceholder],
    export = "PicturePlaceholder"
)]
impl PicturePlaceholder {
    /// Return a |PlaceholderPicture| object depicting the image in `image_file`.
    ///
    /// `image_file` may be either a path (string) or a file-like object. The image is cropped to fill
    /// the entire space of the placeholder. A |PlaceholderPicture| object has all the properties and
    /// methods of a |Picture| shape except that the value of its
    /// :attr:`~._BaseSlidePlaceholder.shape_type` property is `MSO_SHAPE_TYPE.PLACEHOLDER` instead of
    /// `MSO_SHAPE_TYPE.PICTURE`.
    fn insert_picture<'py>(
        slf: &Bound<'py, PyAny>,
        image_file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let pic = slf.call_method1("_new_placeholder_pic", (image_file,))?;
        slf.call_method1("_replace_placeholder_with", (&pic,))?;
        placeholder_class(py, "PlaceholderPicture")?.call1((pic, slf.getattr("_parent")?))
    }

    /// Return a new `p:pic` element depicting the image in *image_file*, suitable for use as a
    /// placeholder. In particular this means not having an `a:xfrm` element, allowing its extents to
    /// be inherited from its layout placeholder.
    fn _new_placeholder_pic<'py>(
        slf: &Bound<'py, PyAny>,
        image_file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let got = slf.call_method1("_get_or_add_image", (image_file,))?;
        let (r_id, desc, image_size) = kit::args::unpack3(&got)?;
        let (shape_id, name) = (slf.getattr("shape_id")?, slf.getattr("name")?);
        let pic = py
            .import("rusty_pptx.oxml.shapes.picture")?
            .getattr("CT_Picture")?
            .call_method1("new_ph_pic", (shape_id, name, desc, r_id))?;
        let view_size = PyTuple::new(py, [slf.getattr("width")?, slf.getattr("height")?])?;
        pic.call_method1("crop_to_fit", (image_size, view_size))?;
        Ok(pic)
    }

    /// Return an (rId, description, image_size) 3-tuple identifying the related image part
    /// containing *image_file* and describing the image.
    fn _get_or_add_image<'py>(
        slf: &Bound<'py, PyAny>,
        image_file: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let got = slf
            .getattr("part")?
            .call_method1("get_or_add_image_part", (image_file,))?;
        let (image_part, r_id) = kit::args::unpack2(&got)?;
        let desc = image_part.getattr("desc")?;
        let image_size = image_part.getattr("_px_size")?;
        Ok(PyTuple::new(py, [r_id, desc, image_size])?.into_any())
    }
}

/// Placeholder shape that can only accept a table.
pub struct TablePlaceholder;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder.TablePlaceholder",
    bases = [BaseSlidePlaceholder],
    export = "TablePlaceholder"
)]
impl TablePlaceholder {
    /// Return a |PlaceholderGraphicFrame| object containing a `rows` by `cols` table.
    ///
    /// The position and width of the table are those of the placeholder and its height is proportional
    /// to the number of rows. The |PlaceholderGraphicFrame| object has all the properties and methods
    /// of a |GraphicFrame| shape except that the value of its :attr:`~._BaseSlidePlaceholder.shape_type`
    /// property is `MSO_SHAPE_TYPE.PLACEHOLDER` instead of `MSO_SHAPE_TYPE.TABLE`.
    fn insert_table<'py>(
        slf: &Bound<'py, PyAny>,
        rows: &Bound<'py, PyAny>,
        cols: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let graphic_frame = slf.call_method1("_new_placeholder_table", (rows, cols))?;
        slf.call_method1("_replace_placeholder_with", (&graphic_frame,))?;
        placeholder_class(py, "PlaceholderGraphicFrame")?
            .call1((graphic_frame, slf.getattr("_parent")?))
    }

    /// Return a newly created `p:graphicFrame` element containing an empty table with `rows` rows
    /// and `cols` columns, at the location and width of this placeholder.
    fn _new_placeholder_table<'py>(
        slf: &Bound<'py, PyAny>,
        rows: &Bound<'py, PyAny>,
        cols: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let shape_id = slf.getattr("shape_id")?;
        let name = slf.getattr("name")?;
        let height = py
            .import("rusty_pptx.util")?
            .getattr("Emu")?
            .call1((rows.mul(370840)?,))?;
        py.import("rusty_pptx.oxml.shapes.graphfrm")?
            .getattr("CT_GraphicalObjectFrame")?
            .call_method1(
                "new_table_graphicFrame",
                (
                    shape_id,
                    name,
                    rows,
                    cols,
                    slf.getattr("left")?,
                    slf.getattr("top")?,
                    slf.getattr("width")?,
                    height,
                ),
            )
    }
}

/// Placeholder shape populated with a picture.
pub struct PlaceholderPicture;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder.PlaceholderPicture",
    bases = [InheritsDimensions, crate::shapes::Picture],
    export = "PlaceholderPicture"
)]
impl PlaceholderPicture {
    /// Return the layout placeholder this picture placeholder inherits from.
    #[getter]
    fn _base_placeholder<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slide_base_placeholder(slf)
    }
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_mixin::<InheritsDimensions>(m)?;
    kit::register_mixin::<BaseSlidePlaceholder>(m)?;
    kit::register_mixin::<BasePlaceholder>(m)?;
    kit::register_mixin::<LayoutPlaceholder>(m)?;
    kit::register_mixin::<NotesSlidePlaceholder>(m)?;
    kit::register_mixin::<PicturePlaceholder>(m)?;
    kit::register_mixin::<TablePlaceholder>(m)?;
    kit::register_mixin::<PlaceholderPicture>(m)?;
    kit::register_mixin::<ChartPlaceholder>(m)
}
