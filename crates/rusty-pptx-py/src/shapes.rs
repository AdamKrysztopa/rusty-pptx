//! `pptx.shapes.base`, `pptx.shapes.autoshape.Shape`, `pptx.shapes.group`, `pptx.shapes.Subshape` and the
//! shape factories of `pptx.shapes.shapetree`. A shape holds its element and parent where upstream
//! does (`_element`, `_parent`); a property reads and writes the element's hand-written members through
//! core when the element is one of ours.

use crate::kit;
use parking_lot::Mutex;
use pyo3::exceptions::PyValueError;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyString, PySuper, PyTuple, PyType};
use rusty_pptx_core::oxml::engine;
use rusty_pptx_core::oxml::schema_generated::BASEOXMLELEMENT;
use rusty_pptx_core::slide::ShapeClass;

use crate::element::{generated, generated_py};
use crate::kit::args::bind_static;
use crate::kit::recursion::Hops;
use crate::locks::put;
use crate::shared::{ElementProxy, plain_name};
use crate::slide::ours;

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn unset(slf: &Bound<'_, PyAny>, name: &str) -> PyErr {
    let class = slf
        .get_type()
        .name()
        .map_or_else(|_| "object".to_owned(), |n| n.to_string());
    crate::missing(&class, name)
}

/// `getattr(element, member)` for a read-only member, through core when the element is ours.
pub(crate) fn read_member<'py>(
    element: &Bound<'py, PyAny>,
    member: &'static str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = element.py();
    match ours(element) {
        Some(el) => {
            let (loc, got) = el.get().read_at(py, move |doc, n| {
                rusty_pptx_core::shapes::registered(doc, n, member)?;
                let ret = engine::call_ref(doc, n, BASEOXMLELEMENT, member)?;
                generated(doc, ret)
            })?;
            generated_py(py, loc, got)
        }
        None => element.getattr(member),
    }
}

/// `setattr(element, member, value)` for a settable hand member.
pub(crate) fn write_member(
    element: &Bound<'_, PyAny>,
    member: &'static str,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    match ours(element) {
        Some(el) => crate::oxml_shapes::engine_set(&el, member, value),
        None => element.setattr(member, value),
    }
}

// -------------------------------------------------------------------------------------- BaseShape

/// Base class for shape objects.
///
/// Subclasses include |Shape|, |Picture|, and |GraphicFrame|.
#[kit::pyclass(
    name = "BaseShape",
    module = "rusty_pptx.shapes.base",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct BaseShape;

impl BaseShape {
    pub(crate) fn blank() -> BaseShape {
        BaseShape
    }
}

pub(crate) fn base_chain() -> PyClassInitializer<BaseShape> {
    PyClassInitializer::from(BaseShape::blank())
}

// The bodies of the shape classes' `__init__`, which a walk of a shape tree also writes into the
// proxies it makes without calling the class.

pub(crate) fn write_base_shape(
    slf: &Bound<'_, PyAny>,
    shape_elm: &Bound<'_, PyAny>,
    parent: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = slf.py();
    slf.setattr(intern!(py, "_element"), shape_elm)?;
    slf.setattr(intern!(py, "_parent"), parent)
}

pub(crate) fn write_shape(
    slf: &Bound<'_, PyAny>,
    sp: &Bound<'_, PyAny>,
    parent: &Bound<'_, PyAny>,
) -> PyResult<()> {
    write_base_shape(slf, sp, parent)?;
    slf.setattr(intern!(slf.py(), "_sp"), sp)
}

fn write_group_shape(
    slf: &Bound<'_, PyAny>,
    grp_sp: &Bound<'_, PyAny>,
    parent: &Bound<'_, PyAny>,
) -> PyResult<()> {
    write_base_shape(slf, grp_sp, parent)?;
    slf.setattr(intern!(slf.py(), "_grpSp"), grp_sp)
}

fn write_graphic_frame(
    slf: &Bound<'_, PyAny>,
    graphic_frame: &Bound<'_, PyAny>,
    parent: &Bound<'_, PyAny>,
) -> PyResult<()> {
    write_base_shape(slf, graphic_frame, parent)?;
    slf.setattr(intern!(slf.py(), "_graphicFrame"), graphic_frame)
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.base.BaseShape", gc)]
impl BaseShape {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        BaseShape::blank()
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [shape_elm, parent] = kit::bind!("pptx.shapes.base.BaseShape.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        write_base_shape(slf.as_any(), &shape_elm, &parent)
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        crate::shared::proxy_state(slf.as_any())
    }

    /// |True| if this shape object proxies the same element as *other*.
    ///
    /// Equality for proxy objects is defined as referring to the same XML element, whether or not
    /// they are the same proxy object instance.
    #[pyo3(signature = (*args, **kwargs))]
    fn __eq__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<bool> {
        let [other] = kit::bind!("pptx.shapes.base.BaseShape.__eq__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        if !other.is_instance(&slf.py().get_type::<BaseShape>())? {
            return Ok(false);
        }
        Ok(slf.getattr("_element")?.is(&other.getattr("_element")?))
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __ne__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<bool> {
        let [other] = kit::bind!("pptx.shapes.base.BaseShape.__ne__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        if !other.is_instance(&slf.py().get_type::<BaseShape>())? {
            return Ok(true);
        }
        Ok(!slf.getattr("_element")?.is(&other.getattr("_element")?))
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        crate::convert::default_object_repr(slf.as_any())
    }

    /// `lxml` element for this shape, e.g. a CT_Shape instance.
    ///
    /// Note that manipulating this element improperly can produce an invalid presentation file.
    /// Make sure you know what you're doing if you use this to change the underlying XML.
    #[getter]
    fn element(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        Ok(slf.getattr("_element")?.unbind())
    }

    /// |True| if this shape is a graphic frame containing a chart object.
    #[getter]
    fn has_chart(&self) -> bool {
        false
    }

    /// |True| if this shape is a graphic frame containing a table object.
    #[getter]
    fn has_table(&self) -> bool {
        false
    }

    /// |True| if this shape can contain text.
    #[getter]
    fn has_text_frame(&self) -> bool {
        false
    }

    /// Read/write. Integer distance between top and bottom extents of shape in EMUs.
    #[getter]
    fn height<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&slf.getattr("_element")?, "cy")
    }

    #[setter(height)]
    fn set_height(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&slf.getattr("_element")?, "cy", value)
    }

    /// True if this shape is a placeholder.
    ///
    /// A shape is a placeholder if it has a <p:ph> element.
    #[getter]
    fn is_placeholder<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&slf.getattr("_element")?, "has_ph_elm")
    }

    /// Integer distance of the left edge of this shape from the left edge of the slide.
    ///
    /// Read/write. Expressed in English Metric Units (EMU)
    #[getter]
    fn left<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&slf.getattr("_element")?, "x")
    }

    #[setter(left)]
    fn set_left(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&slf.getattr("_element")?, "x", value)
    }

    /// Name of this shape, e.g. 'Picture 7'.
    #[getter]
    fn name<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&slf.getattr("_element")?, "shape_name")
    }

    #[setter(name)]
    fn set_name(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let element = slf.getattr("_element")?;
        match ours(&element) {
            Some(el) => crate::element::run_taking_text(
                value,
                |taken| crate::element::val_deferred(value, taken),
                |v, asked| {
                    let asked = asked.clone();
                    el.get().write(slf.py(), move |doc, n| {
                        rusty_pptx_core::shapes::set_shape_name(doc, n, &v)
                            .map_err(|e| asked.note(e))
                    })
                },
            ),
            None => element
                .getattr("_nvXxPr")?
                .getattr("cNvPr")?
                .setattr("name", value),
        }
    }

    /// The package part containing this shape.
    ///
    /// A |BaseSlidePart| subclass in this case. Access to a slide part should only be required if
    /// you are extending the behavior of |pp| API objects.
    #[getter]
    fn part<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        part_of(slf.as_any(), true)
    }

    /// Provides access to placeholder-specific properties such as placeholder type.
    ///
    /// Raises |ValueError| on access if the shape is not a placeholder.
    #[getter]
    fn placeholder_format<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let ph = read_member(&slf.getattr("_element")?, "ph")?;
        if ph.is_none() {
            return Err(PyValueError::new_err("shape is not a placeholder"));
        }
        py.import("rusty_pptx.shapes.base")?
            .getattr("_PlaceholderFormat")?
            .call1((ph,))
    }

    /// Degrees of clockwise rotation.
    ///
    /// Read/write float. Negative values can be assigned to indicate counter-clockwise rotation,
    /// e.g. assigning -45.0 will change setting to 315.0.
    #[getter]
    fn rotation<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        slf.getattr(intern!(py, "_element"))?
            .getattr(intern!(py, "rot"))
    }

    #[setter(rotation)]
    fn set_rotation(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let element = slf.getattr("_element")?;
        match ours(&element) {
            Some(el) => crate::oxml_shapes::set_rotation(&el, value),
            None => element.setattr("rot", value),
        }
    }

    /// Read-only positive integer identifying this shape.
    ///
    /// The id of a shape is unique among all shapes on a slide.
    #[getter]
    fn shape_id<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&slf.getattr("_element")?, "shape_id")
    }

    /// A member of MSO_SHAPE_TYPE classifying this shape by type.
    ///
    /// Like ``MSO_SHAPE_TYPE.CHART``. Must be implemented by subclasses.
    #[getter]
    fn shape_type(slf: &Bound<'_, Self>) -> PyResult<()> {
        let name = slf
            .get_type()
            .name()
            .map_or_else(|_| "object".to_owned(), |n| n.to_string());
        Err(pyo3::exceptions::PyNotImplementedError::new_err(format!(
            "{name} does not implement `.shape_type`"
        )))
    }

    /// Distance from the top edge of the slide to the top edge of this shape.
    ///
    /// Read/write. Expressed in English Metric Units (EMU)
    #[getter]
    fn top<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&slf.getattr("_element")?, "y")
    }

    #[setter(top)]
    fn set_top(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&slf.getattr("_element")?, "y", value)
    }

    /// Distance between left and right extents of this shape.
    ///
    /// Read/write. Expressed in English Metric Units (EMU).
    #[getter]
    fn width<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&slf.getattr("_element")?, "cx")
    }

    #[setter(width)]
    fn set_width(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        write_member(&slf.getattr("_element")?, "cx", value)
    }
}

// ----------------------------------------------------------------------------- subclasses

macro_rules! shape_class {
    (
        $(#[$meta:meta])*
        $rust:ident, $name:literal, $module:literal, $base:ident, $chain:expr
    ) => {
        $(#[$meta])*
        #[kit::pyclass(
            name = $name,
            module = $module,
            extends = $base,
            subclass,
            frozen,
            weakref
        )]
        pub struct $rust;
    };
}

shape_class!(
    /// A shape that can appear on a slide.
    Shape, "Shape", "rusty_pptx.shapes.autoshape", BaseShape, base_chain
);
shape_class!(
    /// A shape that acts as a container for other shapes.
    GroupShape, "GroupShape", "rusty_pptx.shapes.group", BaseShape, base_chain
);
shape_class!(
    /// Connector (line) shape.
    ///
    /// A connector is a linear shape having end-points that can be connected to
    /// other objects (but not to other connectors). A connector can be straight,
    /// have elbows, or can be curved.
    Connector, "Connector", "rusty_pptx.shapes.connector", BaseShape, base_chain
);
shape_class!(
    /// A graphic frame (bound by the graphic-frame task).
    GraphicFrame, "GraphicFrame", "rusty_pptx.shapes.graphfrm", BaseShape, base_chain
);
shape_class!(
    /// Base class of picture shapes (bound by the picture task).
    BasePicture, "_BasePicture", "rusty_pptx.shapes.picture", BaseShape, base_chain
);

pub(crate) fn picture_chain() -> PyClassInitializer<BasePicture> {
    base_chain().add_subclass(BasePicture)
}

pub(crate) fn graphic_frame_chain() -> PyClassInitializer<GraphicFrame> {
    base_chain().add_subclass(GraphicFrame)
}

shape_class!(
    /// A picture shape (bound by the picture task).
    Picture, "Picture", "rusty_pptx.shapes.picture", BasePicture, picture_chain
);
shape_class!(
    /// A movie shape, one that places a video on a slide.
    ///
    /// Like |Picture|, a movie shape is based on the `p:pic` element. A movie is composed of a
    /// video and a *poster frame*, the placeholder image that represents the video before it is
    /// played.
    Movie, "Movie", "rusty_pptx.shapes.picture", BasePicture, picture_chain
);
shape_class!(
    /// Placeholder graphic frame (bound by the placeholder task).
    PlaceholderGraphicFrame, "PlaceholderGraphicFrame", "rusty_pptx.shapes.placeholder", GraphicFrame, graphic_frame_chain
);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.graphfrm.GraphicFrame", gc)]
impl GraphicFrame {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        base_chain().add_subclass(GraphicFrame)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [graphic_frame, parent] =
            kit::bind!("pptx.shapes.graphfrm.GraphicFrame.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
        write_graphic_frame(slf.as_any(), &graphic_frame, &parent)
    }

    /// The |Chart| object containing the chart in this graphic frame.
    ///
    /// Raises |ValueError| if this graphic frame does not contain a chart.
    #[getter]
    fn chart<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::table::frame_chart(slf.as_any())
    }

    /// The |ChartPart| object containing the chart in this graphic frame.
    #[getter]
    fn chart_part<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let r_id = crate::dml::eget(&slf.getattr("_graphicFrame")?, "chart_rId")?;
        if r_id.is_none() {
            return Err(pyo3::exceptions::PyValueError::new_err(
                "this graphic frame does not contain a chart",
            ));
        }
        slf.getattr("part")?.call_method1("related_part", (r_id,))
    }

    /// |True| if this graphic frame contains a chart object. |False| otherwise.
    ///
    /// When |True|, the chart object can be accessed using the `.chart` property.
    #[getter]
    fn has_chart<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::table::frame_has(slf.as_any(), rusty_pptx_core::table::GRAPHIC_DATA_URI_CHART)
    }

    /// |True| if this graphic frame contains a table object, |False| otherwise.
    ///
    /// When |True|, the table object can be accessed using the `.table` property.
    #[getter]
    fn has_table<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::table::frame_has(slf.as_any(), rusty_pptx_core::table::GRAPHIC_DATA_URI_TABLE)
    }

    /// _OleFormat object for this graphic-frame shape.
    ///
    /// Raises `ValueError` on a GraphicFrame instance that does not contain an OLE object.
    ///
    /// An shape that contains an OLE object will have `.shape_type` of either
    /// `EMBEDDED_OLE_OBJECT` or `LINKED_OLE_OBJECT`.
    #[getter]
    fn ole_format<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::ole::graphic_frame_ole_format(slf.as_any())
    }

    /// Optional member of `MSO_SHAPE_TYPE` identifying the type of this shape.
    ///
    /// Possible values are `MSO_SHAPE_TYPE.CHART`, `MSO_SHAPE_TYPE.TABLE`,
    /// `MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT`, `MSO_SHAPE_TYPE.LINKED_OLE_OBJECT`.
    ///
    /// This value is `None` when none of these four types apply, for example when the shape
    /// contains SmartArt.
    #[getter]
    fn shape_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::table::frame_shape_type(slf.as_any())
    }

    /// The |Table| object contained in this graphic frame.
    ///
    /// Raises |ValueError| if this graphic frame does not contain a table.
    #[getter]
    fn table<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::table::frame_table(slf.as_any())
    }
}
#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.placeholder.PlaceholderGraphicFrame", gc)]
impl PlaceholderGraphicFrame {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        graphic_frame_chain().add_subclass(PlaceholderGraphicFrame)
    }

    /// Boolean indicating whether this shape is a placeholder. Unconditionally |True| in this case.
    #[getter]
    fn is_placeholder(&self) -> bool {
        true
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.autoshape.Shape", gc)]
impl Shape {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        base_chain().add_subclass(Shape)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [sp, parent] = kit::bind!("pptx.shapes.autoshape.Shape.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        write_shape(slf.as_any(), &sp, &parent)
    }

    /// Read-only reference to |AdjustmentCollection| instance for this shape.
    fn adjustments<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let prst_geom = slf.getattr("_sp")?.getattr("prstGeom")?;
        py.import("rusty_pptx.shapes.autoshape")?
            .getattr("AdjustmentCollection")?
            .call1((prst_geom,))
    }

    /// Enumeration value identifying the type of this auto shape.
    ///
    /// Like `MSO_SHAPE.ROUNDED_RECTANGLE`. Raises |ValueError| if this shape is not an auto shape.
    #[getter]
    fn auto_shape_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let sp = slf.getattr("_sp")?;
        if !read_member(&sp, "is_autoshape")?.is_truthy()? {
            return Err(PyValueError::new_err("shape is not an auto shape"));
        }
        sp.getattr("prst")
    }

    /// The `a:ln` element containing the line format properties such as line color and width.
    #[getter]
    fn ln<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::dml::shape_ln_of(slf.as_any())
    }

    /// Return the `a:ln` element containing the line format properties XML for this shape.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_or_add_ln<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        kit::bind!("pptx.shapes.autoshape.Shape.get_or_add_ln", args, kwargs)?;
        crate::dml::shape_get_or_add_ln(slf.as_any())
    }

    /// |True| if this shape can contain text. Always |True| for an AutoShape.
    #[getter]
    fn has_text_frame(&self) -> bool {
        true
    }

    /// |TextFrame| instance for this shape.
    ///
    /// Contains the text of the shape and provides access to text formatting properties.
    #[getter]
    fn text_frame<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::text::shape_text_frame(slf.as_any())
    }

    /// Read/write. Unicode string containing all text in this shape.
    #[getter]
    fn text<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        crate::text::shape_text(slf.as_any())
    }

    #[setter]
    fn set_text(slf: &Bound<'_, Self>, text: &Bound<'_, PyAny>) -> PyResult<()> {
        crate::text::shape_set_text(slf.as_any(), text)
    }

    /// Unique integer identifying the type of this shape, like `MSO_SHAPE_TYPE.TEXT_BOX`.
    #[getter]
    fn shape_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let members = py
            .import("rusty_pptx.enum.shapes")?
            .getattr("MSO_SHAPE_TYPE")?;
        if slf.getattr("is_placeholder")?.is_truthy()? {
            return members.getattr("PLACEHOLDER");
        }
        let sp = slf.getattr("_sp")?;
        if read_member(&sp, "has_custom_geometry")?.is_truthy()? {
            return members.getattr("FREEFORM");
        }
        if read_member(&sp, "is_autoshape")?.is_truthy()? {
            return members.getattr("AUTO_SHAPE");
        }
        if read_member(&sp, "is_textbox")?.is_truthy()? {
            return members.getattr("TEXT_BOX");
        }
        Err(pyo3::exceptions::PyNotImplementedError::new_err(
            "Shape instance of unrecognized shape type",
        ))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.group.GroupShape", gc)]
impl GroupShape {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        base_chain().add_subclass(GroupShape)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [grp_sp, parent] = kit::bind!("pptx.shapes.group.GroupShape.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        write_group_shape(slf.as_any(), &grp_sp, &parent)
    }

    /// Unconditionally |False|.
    ///
    /// A group shape does not have a textframe and cannot itself contain text. This does not
    /// impact the ability of shapes contained by the group to each have their own text.
    #[getter]
    fn has_text_frame(&self) -> bool {
        false
    }

    /// Member of :ref:`MsoShapeType` identifying the type of this shape.
    ///
    /// Unconditionally `MSO_SHAPE_TYPE.GROUP` in this case
    #[getter]
    fn shape_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.py()
            .import("rusty_pptx.enum.shapes")?
            .getattr("MSO_SHAPE_TYPE")?
            .getattr("GROUP")
    }

    /// |GroupShapes| object for this group.
    ///
    /// The |GroupShapes| object provides access to the group's member shapes and provides methods
    /// for adding new ones.
    fn shapes<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        py.import("rusty_pptx.shapes.shapetree")?
            .getattr("GroupShapes")?
            .call1((slf.getattr("_element")?, slf))
    }
}

// ------------------------------------------------------------------------- _PlaceholderFormat

/// Provides properties specific to placeholders, such as the placeholder type.
///
/// Accessed via the :attr:`~.BaseShape.placeholder_format` property of a placeholder shape,
#[kit::pyclass(
    name = "_PlaceholderFormat",
    module = "rusty_pptx.shapes.base",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct PlaceholderFormat;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.base._PlaceholderFormat", gc)]
impl PlaceholderFormat {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(crate::shared::ElementProxy::blank())
            .add_subclass(PlaceholderFormat)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [element] = kit::bind!("pptx.shapes.base._PlaceholderFormat.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_element", &element)?;
        slf.setattr("_ph", element)
    }

    /// The `p:ph` element proxied by this object.
    #[getter]
    fn element<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_ph")
    }

    /// Integer placeholder 'idx' attribute.
    #[getter]
    fn idx<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&slf.getattr("_ph")?, "idx")
    }

    /// Placeholder type.
    ///
    /// A member of the :ref:`PpPlaceholderType` enumeration, e.g. PP_PLACEHOLDER.CHART
    #[getter]
    fn r#type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        read_member(&slf.getattr("_ph")?, "type")
    }
}

// --------------------------------------------------------------------------------- Subshape

/// Provides access to the containing part for objects within a shape such as TextFrame.
#[kit::pyclass(
    name = "Subshape",
    module = "rusty_pptx.shapes",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Subshape {
    parent: Mutex<Option<Py<PyAny>>>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

impl Drop for Subshape {
    fn drop(&mut self) {
        if let Some(parent) = self.parent.get_mut().take() {
            crate::kit::gc::release(parent);
        }
    }
}

impl Subshape {
    pub(crate) fn blank() -> Subshape {
        Subshape {
            written: crate::kit::gc::Written::new(),
            parent: Mutex::new(None),
        }
    }

    pub(crate) fn with_parent(parent: Py<PyAny>) -> Subshape {
        Subshape {
            written: crate::kit::gc::Written::new(),
            parent: Mutex::new(Some(parent)),
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.Subshape", gc)]
impl Subshape {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        Subshape {
            written: crate::kit::gc::Written::new(),
            parent: Mutex::new(None),
        }
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [parent] = kit::bind!("pptx.shapes.Subshape.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        if !slf.is_exact_instance_of::<Self>() {
            PySuper::new(&slf.py().get_type::<Self>(), slf.as_any())?.call_method0("__init__")?;
        }
        slf.setattr("_parent", parent)
    }

    fn __getstate__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        crate::shared::proxy_state(slf.as_any())
    }

    #[getter]
    #[frameless]
    fn _parent(slf: &Bound<'_, Self>) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        slf.get()
            .parent
            .lock()
            .as_ref()
            .map(|p| p.clone_ref(py))
            .ok_or_else(|| unset(slf.as_any(), "_parent"))
    }

    #[setter(_parent)]
    #[frameless]
    fn replace_parent(slf: &Bound<'_, Self>, value: Py<PyAny>) -> PyResult<()> {
        drop(put(&slf.get().parent, Some(value)));
        Ok(())
    }

    /// The package part containing this object.
    #[getter]
    fn part<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        part_of(slf.as_any(), false)
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        crate::convert::default_object_repr(slf.as_any())
    }
}

// --------------------------------------------------------------------------------- factories

fn tag_of(element: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
    match ours(element) {
        Some(el) => {
            let name = el.get().read(element.py(), engine::nsptag)?;
            Ok(name)
        }
        None => {
            let tag = element.getattr("tag")?;
            let tag = tag.cast::<PyString>()?.to_cow()?.into_owned();
            Ok(clark_to_prefixed(&tag))
        }
    }
}

fn clark_to_prefixed(clark: &str) -> Option<String> {
    let (uri, local) = clark.strip_prefix('{')?.split_once('}')?;
    let prefix = rusty_pptx_core::xml::ns::prefix_for_uri(uri)?;
    Some(format!("{prefix}:{local}"))
}

static STOCK_PART: PyOnceLock<[Py<PyAny>; 3]> = PyOnceLock::new();

/// Position of `BaseShape.part` in [`STOCK_PART`]: upstream's calls `typing.cast` on what it read,
/// which is one more frame below the deepest link of a chain that has one.
const BASE_SHAPE: usize = 0;

/// The `part` properties of `BaseShape`, `Subshape` and `ParentedElementProxy` as shipped, each
/// of which reads `self._parent.part`.
fn stock_part<'py>(py: Python<'py>) -> PyResult<&'py [Py<PyAny>; 3]> {
    STOCK_PART.get_or_try_init(py, || {
        let native = py.import("rusty_pptx")?.getattr("_native")?;
        let part = |class: &str| -> PyResult<Py<PyAny>> {
            Ok(native.getattr(class)?.getattr("part")?.unbind())
        };
        Ok([
            part("BaseShape")?,
            part("Subshape")?,
            part("ParentedElementProxy")?,
        ])
    })
}

fn stock_part_kind(parent: &Bound<'_, PyAny>) -> PyResult<Option<usize>> {
    let py = parent.py();
    let Ok(found) = parent.get_type().getattr(intern!(py, "part")) else {
        return Ok(None);
    };
    Ok(stock_part(py)?.iter().position(|stock| found.is(stock)))
}

/// `self._parent.part` of a shape, subshape or proxy; `cast` is whether `slf` is a `BaseShape`.
/// Upstream's property calls the same property on the parent, a frame for each link of the chain;
/// the links that are the shipped property are walked in a loop, so a chain of any depth never grows
/// the C stack. It raises `RecursionError` at the depth upstream's frames do, found exactly when the
/// Python stack is within 16 frames of the limit and by a single probe of the stack otherwise.
pub(crate) fn part_of<'py>(slf: &Bound<'py, PyAny>, cast: bool) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let mut reentry = Hops::begin();
    let mut current = slf.clone();
    let mut cast_at = cast.then_some(0);
    loop {
        let parent = current.getattr(intern!(py, "_parent"))?;
        let Some(kind) = stock_part_kind(&parent)? else {
            let getter = parent
                .get_type()
                .getattr(intern!(py, "part"))
                .is_ok_and(|found| found.hasattr(intern!(py, "__get__")).unwrap_or(false));
            if getter {
                reentry.reach(py, reentry.count() + 1)?;
            }
            let part = parent.getattr(intern!(py, "part"))?;
            if let Some(depth) = cast_at {
                reentry.reach(py, depth + 1)?;
            }
            return Ok(part);
        };
        reentry.hop(py)?;
        if kind == BASE_SHAPE {
            cast_at = Some(reentry.count());
        }
        current = parent;
    }
}

pub(crate) fn construct<'py>(
    class: Bound<'py, PyType>,
    shape_elm: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    class.call1((shape_elm, parent))
}

/// Whether `xpath` finds a video file under a picture element.
fn has_video_file(shape_elm: &Bound<'_, PyAny>) -> PyResult<bool> {
    match ours(shape_elm) {
        Some(el) => el
            .get()
            .read(shape_elm.py(), rusty_pptx_core::shapes::has_video_file),
        None => Ok(!shape_elm
            .call_method1("xpath", ("./p:nvPicPr/p:nvPr/a:videoFile",))?
            .is_empty()?),
    }
}

/// Return an instance of the appropriate shape proxy class for `shape_elm`.
pub fn base_shape_factory<'py>(
    shape_elm: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = shape_elm.py();
    let tag = tag_of(shape_elm)?;
    let class = match tag.as_deref() {
        Some("p:pic") => {
            if has_video_file(shape_elm)? {
                py.get_type::<Movie>()
            } else {
                py.get_type::<Picture>()
            }
        }
        Some("p:cxnSp") => py.get_type::<Connector>(),
        Some("p:grpSp") => py.get_type::<GroupShape>(),
        Some("p:sp") => py.get_type::<Shape>(),
        Some("p:graphicFrame") => py.get_type::<GraphicFrame>(),
        _ => py.get_type::<BaseShape>(),
    };
    construct(class, shape_elm, parent)
}

/// A class of `pptx.shapes.placeholder`, which a declaration module builds over several bases.
pub(crate) fn placeholder_type<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyType>> {
    Ok(py
        .import("rusty_pptx.shapes.placeholder")?
        .getattr(name)?
        .cast_into::<PyType>()?)
}

pub(crate) fn is_placeholder_sp(shape_elm: &Bound<'_, PyAny>) -> PyResult<bool> {
    Ok(tag_of(shape_elm)?.as_deref() == Some("p:sp")
        && read_member(shape_elm, "has_ph_elm")?.is_truthy()?)
}

/// Return appropriate shape object for `shape_elm` on a slide layout.
pub fn layout_shape_factory<'py>(
    shape_elm: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    if is_placeholder_sp(shape_elm)? {
        return construct(
            placeholder_type(shape_elm.py(), "LayoutPlaceholder")?,
            shape_elm,
            parent,
        );
    }
    base_shape_factory(shape_elm, parent)
}

/// Return appropriate shape object for `shape_elm` on a slide master.
pub fn master_shape_factory<'py>(
    shape_elm: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    if is_placeholder_sp(shape_elm)? {
        return construct(
            placeholder_type(shape_elm.py(), "MasterPlaceholder")?,
            shape_elm,
            parent,
        );
    }
    base_shape_factory(shape_elm, parent)
}

/// Return a placeholder shape of the appropriate type for `shape_elm`.
pub fn slide_placeholder_factory<'py>(
    shape_elm: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = shape_elm.py();
    let class = match tag_of(shape_elm)?.as_deref() {
        Some("p:sp") => {
            let ph_type = read_member(shape_elm, "ph_type")?;
            let members = py
                .import("rusty_pptx.enum.shapes")?
                .getattr("PP_PLACEHOLDER")?;
            let is = |name: &str| -> PyResult<bool> { ph_type.eq(members.getattr(name)?) };
            if is("BITMAP")? || is("PICTURE")? {
                placeholder_type(py, "PicturePlaceholder")?
            } else if is("CHART")? {
                placeholder_type(py, "ChartPlaceholder")?
            } else if is("TABLE")? {
                placeholder_type(py, "TablePlaceholder")?
            } else {
                placeholder_type(py, "SlidePlaceholder")?
            }
        }
        Some("p:graphicFrame") => py.get_type::<PlaceholderGraphicFrame>(),
        Some("p:pic") => placeholder_type(py, "PlaceholderPicture")?,
        _ => return base_shape_factory(shape_elm, parent),
    };
    construct(class, shape_elm, parent)
}

/// `class(shape_elm, parent)` as the factories call it for `kind`, made without the call: `None`
/// when a program changed what the call runs.
pub(crate) fn construct_member<'py>(
    kind: ShapeClass,
    shape_elm: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    use ShapeClass as K;
    let py = shape_elm.py();
    let base = |made: &Bound<'py, PyAny>| write_base_shape(made, shape_elm, parent);
    let shape = |made: &Bound<'py, PyAny>| write_shape(made, shape_elm, parent);
    let frame = |made: &Bound<'py, PyAny>| write_graphic_frame(made, shape_elm, parent);
    let picture =
        |made: &Bound<'py, PyAny>| crate::picture::write_base_picture(made, shape_elm, parent);
    let placeholder = |name: &Bound<'py, PyString>| placeholder_module(py)?.getattr(name);
    match kind {
        K::BaseShape => kit::construct::<BaseShape>(&py.get_type::<BaseShape>(), base),
        K::Shape => kit::construct::<Shape>(&py.get_type::<Shape>(), shape),
        K::GroupShape => kit::construct::<GroupShape>(&py.get_type::<GroupShape>(), |made| {
            write_group_shape(made, shape_elm, parent)
        }),
        K::GraphicFrame => kit::construct::<GraphicFrame>(&py.get_type::<GraphicFrame>(), frame),
        K::Connector => kit::construct::<Connector>(&py.get_type::<Connector>(), base),
        K::Picture => kit::construct::<Picture>(&py.get_type::<Picture>(), picture),
        K::Movie => kit::construct::<Movie>(&py.get_type::<Movie>(), picture),
        K::PlaceholderGraphicFrame => kit::construct::<PlaceholderGraphicFrame>(
            &py.get_type::<PlaceholderGraphicFrame>(),
            frame,
        ),
        K::SlidePlaceholder => {
            kit::construct::<Shape>(&placeholder(intern!(py, "SlidePlaceholder"))?, shape)
        }
        K::PicturePlaceholder => {
            kit::construct::<Shape>(&placeholder(intern!(py, "PicturePlaceholder"))?, shape)
        }
        K::ChartPlaceholder => {
            kit::construct::<Shape>(&placeholder(intern!(py, "ChartPlaceholder"))?, shape)
        }
        K::TablePlaceholder => {
            kit::construct::<Shape>(&placeholder(intern!(py, "TablePlaceholder"))?, shape)
        }
        K::PlaceholderPicture => {
            kit::construct::<Picture>(&placeholder(intern!(py, "PlaceholderPicture"))?, picture)
        }
    }
}

static PLACEHOLDERS: PyOnceLock<Py<PyModule>> = PyOnceLock::new();

/// `rusty_pptx.shapes.placeholder`, imported once; its classes are looked up on each use, as
/// [`placeholder_type`] does, so a replaced one is the one made.
fn placeholder_module(py: Python<'_>) -> PyResult<&Bound<'_, PyModule>> {
    Ok(PLACEHOLDERS
        .get_or_try_init(py, || {
            py.import("rusty_pptx.shapes.placeholder")
                .map(Bound::unbind)
        })?
        .bind(py))
}

/// Return appropriate shape object for `shape_elm` on a slide.
pub fn slide_shape_factory<'py>(
    shape_elm: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    if read_member(shape_elm, "has_ph_elm")?.is_truthy()? {
        return slide_placeholder_factory(shape_elm, parent);
    }
    base_shape_factory(shape_elm, parent)
}

macro_rules! factory_entry {
    ($entry:ident, $inner:ident, $name:literal, $doc:literal) => {
        #[doc = $doc]
        #[guard_macros::guarded]
        #[kit::pyfunction]
        #[pyo3(name = $name, signature = (*args, **kwargs))]
        fn $entry<'py>(
            args: &Bound<'py, PyTuple>,
            kwargs: Option<&Bound<'py, PyDict>>,
        ) -> PyResult<Bound<'py, PyAny>> {
            let [shape_elm, parent] = bind_static($name, &["shape_elm", "parent"], args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
            $inner(&shape_elm, &parent)
        }
    };
    ($entry:ident, $inner:ident, $name:literal, $id:literal, $doc:literal) => {
        #[doc = $doc]
        #[guard_macros::guarded]
        #[kit::pyfunction($id)]
        #[pyo3(name = $name, signature = (*args, **kwargs))]
        fn $entry<'py>(
            args: &Bound<'py, PyTuple>,
            kwargs: Option<&Bound<'py, PyDict>>,
        ) -> PyResult<Bound<'py, PyAny>> {
            let [shape_elm, parent] = kit::bind!($id, args, kwargs)?
                .try_into()
                .map_err(|_| wrong_count())?;
            $inner(&shape_elm, &parent)
        }
    };
}

factory_entry!(
    base_shape_factory_entry,
    base_shape_factory,
    "BaseShapeFactory",
    "pptx.shapes.shapetree.BaseShapeFactory",
    "Return an instance of the appropriate shape proxy class for `shape_elm`."
);
factory_entry!(
    layout_shape_factory_entry,
    layout_shape_factory,
    "_LayoutShapeFactory",
    "Return appropriate shape object for `shape_elm` on a slide layout."
);
factory_entry!(
    master_shape_factory_entry,
    master_shape_factory,
    "_MasterShapeFactory",
    "Return appropriate shape object for `shape_elm` on a slide master."
);
factory_entry!(
    slide_placeholder_factory_entry,
    slide_placeholder_factory,
    "_SlidePlaceholderFactory",
    "Return a placeholder shape of the appropriate type for `shape_elm`."
);
factory_entry!(
    slide_shape_factory_entry,
    slide_shape_factory,
    "SlideShapeFactory",
    "pptx.shapes.shapetree.SlideShapeFactory",
    "Return appropriate shape object for `shape_elm` on a slide."
);

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    macro_rules! classes {
        ($($c:ident),* $(,)?) => {$(
            kit::register::<$c>(m)?;
            plain_name(&py.get_type::<$c>())?;
        )*};
    }
    classes!(
        BaseShape,
        Shape,
        GroupShape,
        GraphicFrame,
        PlaceholderGraphicFrame,
        PlaceholderFormat,
        Subshape,
    );
    py.get_type::<BaseShape>().setattr("__hash__", py.None())?;
    kit::register_function(m, base_shape_factory_entry_kit)?;
    kit::register_function(m, layout_shape_factory_entry_kit)?;
    kit::register_function(m, master_shape_factory_entry_kit)?;
    kit::register_function(m, slide_placeholder_factory_entry_kit)?;
    kit::register_function(m, slide_shape_factory_entry_kit)?;
    Ok(())
}
