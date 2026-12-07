//! `pptx.shapes.shapetree`: the shape collections of a slide, layout or master. Only what
//! `add_slide` needs is here (placeholder cloning); the rest of the shape tree belongs to the shapes
//! task.

use crate::kit::iter::{Body, IterCore};
use crate::kit::surface::class_entries;
use crate::kit::{self, GcRefs};
use pyo3::exceptions::{PyRuntimeError, PyTypeError};
use pyo3::ffi;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyList, PyString, PyTuple, PyType};
use rusty_pptx_core::oxml::PyVal;
use rusty_pptx_core::slide::{self as core, ShapeFactory};

use crate::convert::percent_format;

use crate::element::{val_to_py, wrap};
use crate::kit::args::wrong_count;
use crate::kit::text::int_to_py;
use crate::shared::{ElementProxy, ParentedElementProxy, plain_name};
use crate::slide::{LazyIter, Walk, element_attr, ours};

pub(crate) fn spec_enum<'py>(py: Python<'py>, value: &PyVal) -> PyResult<Bound<'py, PyAny>> {
    match value {
        PyVal::Enum { member, .. } => py
            .import("rusty_pptx.enum.shapes")?
            .getattr("PP_PLACEHOLDER")?
            .getattr(member.name),
        other => val_to_py(py, other.clone()),
    }
}

/// `self._element.spTree` of a slide-like object.
pub(crate) fn sp_tree<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    match ours(&element) {
        Some(el) => {
            let node = el.get().read(py, core::sp_tree)?;
            wrap(py, &el.get().loc(), node)
        }
        None => element.getattr("spTree"),
    }
}

pub(crate) fn shape_collection<'py>(
    slf: &Bound<'py, PyAny>,
    class: Bound<'py, PyType>,
) -> PyResult<Bound<'py, PyAny>> {
    class.call1((sp_tree(slf)?, slf))
}

macro_rules! lazy_shapes {
    ($fn:ident, $name:literal, $class:ident) => {
        #[guard_macros::guarded]
        #[kit::pyfunction]
        #[pyo3(name = $name)]
        fn $fn<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
            shape_collection(slf, slf.py().get_type::<$class>())
        }
    };
}

lazy_shapes!(slide_placeholders, "placeholders", SlidePlaceholders);
lazy_shapes!(slide_shapes, "shapes", SlideShapes);
lazy_shapes!(layout_placeholders, "placeholders", LayoutPlaceholders);
lazy_shapes!(layout_shapes, "shapes", LayoutShapes);
lazy_shapes!(master_placeholders, "placeholders", MasterPlaceholders);
lazy_shapes!(master_shapes, "shapes", MasterShapes);

// ----------------------------------------------------------------------------- shapes skeleton

/// Base class for a shape collection appearing in a slide-type object.
#[kit::pyclass(
    name = "_BaseShapes",
    module = "rusty_pptx.shapes.shapetree",
    extends = ParentedElementProxy,
    subclass,
    frozen,
    weakref,
    sequence
)]
pub struct BaseShapes;

pub(crate) fn shapes_chain() -> PyClassInitializer<BaseShapes> {
    PyClassInitializer::from(ElementProxy::blank())
        .add_subclass(ParentedElementProxy::blank())
        .add_subclass(BaseShapes)
}

/// A collection whose `_shape_factory` a walk can answer itself: the class, the factory the
/// kit installed on it, and which one that is.
struct Stock {
    class: Py<PyType>,
    factory: Py<PyAny>,
    kind: ShapeFactory,
}

static STOCK: PyOnceLock<[Stock; 2]> = PyOnceLock::new();
static PLACEHOLDER_GENERATOR_FACTORY: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

fn record_stock(py: Python<'_>) -> PyResult<()> {
    let stock = |class: Bound<'_, PyType>, kind| -> PyResult<Stock> {
        let [Some(factory)] = class_entries(&class, [intern!(py, "_shape_factory")])? else {
            return Err(PyRuntimeError::new_err(
                "a collection without _shape_factory",
            ));
        };
        Ok(Stock {
            factory: factory.unbind(),
            class: class.unbind(),
            kind,
        })
    };
    let made = [
        stock(py.get_type::<SlideShapes>(), ShapeFactory::Slide)?,
        stock(py.get_type::<GroupShapes>(), ShapeFactory::Base)?,
    ];
    let _ = STOCK.set(py, made);
    Ok(())
}

fn stock_of(owner: &Bound<'_, PyAny>) -> Option<&'static Stock> {
    let py = owner.py();
    let class = owner.get_type_ptr();
    STOCK
        .get(py)?
        .iter()
        .find(|s| s.class.as_ptr() == class.cast())
}

/// The factory of `owner` when it is exactly a `SlideShapes` or a `GroupShapes`.
pub(crate) fn stock_collection(owner: &Bound<'_, PyAny>) -> PyResult<Option<ShapeFactory>> {
    Ok(stock_of(owner).map(|s| s.kind))
}

/// Whether `owner._shape_factory` is still the factory the kit installed: attribute lookup on
/// the class is the generic one, the class dictionaries still resolve the name to that factory,
/// and the instance has no attribute of the name.
pub(crate) fn factory_unchanged(owner: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = owner.py();
    let Some(stock) = stock_of(owner) else {
        return Ok(false);
    };
    let class = stock.class.bind(py);
    // SAFETY: `class` is a live heap type; the slot is only compared.
    let lookup = unsafe { ffi::PyType_GetSlot(class.as_type_ptr(), ffi::Py_tp_getattro) };
    if !std::ptr::eq(
        lookup,
        ffi::PyObject_GenericGetAttr as *mut std::ffi::c_void,
    ) {
        return Ok(false);
    }
    let name = intern!(py, "_shape_factory");
    let [entry] = class_entries(class, [name])?;
    if !entry.is_some_and(|entry| entry.is(&stock.factory)) {
        return Ok(false);
    }
    let own = owner.getattr(intern!(py, "__dict__"))?;
    Ok(own
        .cast_exact::<PyDict>()
        .is_ok_and(|own| !own.contains(name).unwrap_or(true)))
}

/// The members the kit installs on the two classes that define them, which a walk may skip
/// calling while a collection still resolves its hooks to them.
struct Hooks {
    iter_member_elms: Py<PyAny>,
    is_member_elm: [Py<PyAny>; 2],
}

static HOOKS: PyOnceLock<Hooks> = PyOnceLock::new();

fn record_hooks(py: Python<'_>) -> PyResult<()> {
    let entry = |class: Bound<'_, PyType>, name: &Bound<'_, PyString>| -> PyResult<Py<PyAny>> {
        let [entry] = class_entries(&class, [name])?;
        entry
            .map(Bound::unbind)
            .ok_or_else(|| PyRuntimeError::new_err("a collection without its member hooks"))
    };
    let (iter, member) = (
        intern!(py, "_iter_member_elms"),
        intern!(py, "_is_member_elm"),
    );
    let hooks = Hooks {
        iter_member_elms: entry(py.get_type::<BaseShapes>(), iter)?,
        is_member_elm: [
            entry(py.get_type::<BaseShapes>(), member)?,
            entry(py.get_type::<BasePlaceholders>(), member)?,
        ],
    };
    let _ = HOOKS.set(py, hooks);
    Ok(())
}

/// Whether `owner` still resolves `_iter_member_elms` and `_is_member_elm` to the kit's: as a
/// class attribute along its MRO and not as an instance attribute. A walk answers for them only
/// then; otherwise the member it stands for is called, as upstream's generator calls it.
pub(crate) fn stock_hooks(owner: &Bound<'_, PyAny>) -> PyResult<(bool, bool)> {
    let py = owner.py();
    let Some(hooks) = HOOKS.get(py) else {
        return Ok((false, false));
    };
    let class = owner.get_type();
    if !class.get_type().is(py.get_type::<PyType>()) {
        return Ok((false, false));
    }
    // SAFETY: `class` is a live type; the slot is only compared.
    let lookup = unsafe { ffi::PyType_GetSlot(class.as_type_ptr(), ffi::Py_tp_getattro) };
    if !std::ptr::eq(
        lookup,
        ffi::PyObject_GenericGetAttr as *mut std::ffi::c_void,
    ) {
        return Ok((false, false));
    }
    let (iter, member) = (
        intern!(py, "_iter_member_elms"),
        intern!(py, "_is_member_elm"),
    );
    let [iter_entry, member_entry] = class_entries(&class, [iter, member])?;
    let own = owner.getattr(intern!(py, "__dict__")).ok();
    let own = own.as_ref().and_then(|d| d.cast_exact::<PyDict>().ok());
    let shadowed =
        |name: &Bound<'_, PyString>| own.is_none_or(|d| d.contains(name).unwrap_or(true));
    Ok((
        iter_entry.is_some_and(|e| e.is(&hooks.iter_member_elms)) && !shadowed(iter),
        member_entry.is_some_and(|e| hooks.is_member_elm.iter().any(|h| e.is(h)))
            && !shadowed(member),
    ))
}

/// The body of `_BaseShapes.__init__`.
fn write_shapes(
    slf: &Bound<'_, PyAny>,
    sp_tree: &Bound<'_, PyAny>,
    parent: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = slf.py();
    slf.setattr(intern!(py, "_element"), sp_tree)?;
    slf.setattr(intern!(py, "_parent"), parent)?;
    slf.setattr(intern!(py, "_spTree"), sp_tree)?;
    slf.setattr(intern!(py, "_cached_max_shape_id"), py.None())
}

fn ph_basename_table<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
    let members = py
        .import("rusty_pptx.enum.shapes")?
        .getattr("PP_PLACEHOLDER")?;
    let table = PyDict::new(py);
    for (name, text) in [
        ("BITMAP", "ClipArt Placeholder"),
        ("BODY", "Text Placeholder"),
        ("CENTER_TITLE", "Title"),
        ("CHART", "Chart Placeholder"),
        ("DATE", "Date Placeholder"),
        ("FOOTER", "Footer Placeholder"),
        ("HEADER", "Header Placeholder"),
        ("MEDIA_CLIP", "Media Placeholder"),
        ("OBJECT", "Content Placeholder"),
        ("ORG_CHART", "SmartArt Placeholder"),
        ("PICTURE", "Picture Placeholder"),
        ("SLIDE_NUMBER", "Slide Number Placeholder"),
        ("SUBTITLE", "Subtitle"),
        ("TABLE", "Table Placeholder"),
        ("TITLE", "Title"),
    ] {
        table.set_item(members.getattr(name)?, text)?;
    }
    Ok(table)
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.shapetree._BaseShapes", gc)]
impl BaseShapes {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        shapes_chain()
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [sp_tree, parent] =
            kit::bind!("pptx.shapes.shapetree._BaseShapes.__init__", args, kwargs)?
                .try_into()
                .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        write_shapes(slf.as_any(), &sp_tree, &parent)
    }

    /// Return shape at `idx` in sequence, e.g. `shapes[2]`.
    #[pyo3(signature = (*args, **kwargs))]
    fn __getitem__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [idx] = kit::bind!(
            "pptx.shapes.shapetree._BaseShapes.__getitem__",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let shape_elms = PyList::new(
            py,
            slf.call_method0("_iter_member_elms")?
                .try_iter()?
                .collect::<PyResult<Vec<_>>>()?,
        )?;
        let shape_elm = match shape_elms.as_any().get_item(idx) {
            Ok(e) => e,
            Err(e) if e.is_instance_of::<pyo3::exceptions::PyIndexError>(py) => {
                return Err(crate::slide::with_context(
                    py,
                    pyo3::exceptions::PyIndexError::new_err("shape index out of range"),
                    e,
                ));
            }
            Err(e) => return Err(e),
        };
        slf.call_method1("_shape_factory", (shape_elm,))
    }

    /// Generate a reference to each shape in the collection, in sequence.
    fn __iter__(slf: &Bound<'_, Self>) -> PyResult<LazyIter> {
        let walk = match stock_hooks(slf.as_any())? {
            (true, true) => Walk::members(slf.is_instance_of::<BasePlaceholders>(), true),
            _ => Walk::Elements,
        };
        Ok(LazyIter::new(slf.as_any(), walk))
    }

    /// Return count of shapes in this shape tree.
    ///
    /// A group shape contributes 1 to the total, without regard to the number of shapes contained
    /// in the group.
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        let shape_elms = slf.call_method0("_iter_member_elms")?;
        let mut count = 0;
        for item in shape_elms.try_iter()? {
            item?;
            count += 1;
        }
        Ok(count)
    }

    /// True if "turbo-add" mode is enabled. Read/Write.
    ///
    /// EXPERIMENTAL: This feature can radically improve performance when adding large numbers
    /// (hundreds of shapes) to a slide. It works by caching the last shape ID used and
    /// incrementing that value to assign the next shape id. This avoids repeatedly searching all
    /// shape ids in the slide each time a new ID is required.
    ///
    /// Performance is not noticeably improved for a slide with a relatively small number of
    /// shapes, but because the search time rises with the square of the shape count, this option
    /// can be useful for optimizing generation of a slide composed of many shapes.
    ///
    /// Shape-id collisions can occur (causing a repair error on load) if more than one |Slide|
    /// object is used to interact with the same slide in the presentation. Note that the |Slides|
    /// collection creates a new |Slide| object each time a slide is accessed (e.g. `slide =
    /// prs.slides[0]`, so you must be careful to limit use to a single |Slide| object.
    #[getter]
    fn turbo_add_enabled(slf: &Bound<'_, Self>) -> PyResult<bool> {
        Ok(!slf.getattr("_cached_max_shape_id")?.is_none())
    }

    #[setter(turbo_add_enabled)]
    fn set_turbo_add_enabled(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let enable = value.is_truthy()?;
        let cached = if enable {
            slf.getattr("_spTree")?.getattr("max_shape_id")?
        } else {
            slf.py().None().into_bound(slf.py())
        };
        slf.setattr("_cached_max_shape_id", cached)
    }

    /// Return true if `shape_elm` represents a member of this collection, False otherwise.
    #[staticmethod]
    #[pyo3(signature = (shape_elm))]
    fn _is_member_elm(shape_elm: &Bound<'_, PyAny>) -> bool {
        let _ = shape_elm;
        true
    }

    /// Generate each child of the `p:spTree` element that corresponds to a shape.
    ///
    /// Items appear in XML document order.
    fn _iter_member_elms<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        if !stock_hooks(slf.as_any())?.1 {
            return kit::new(slf.py(), LazyIter::new(slf.as_any(), Walk::Filtered))
                .map(Bound::into_any);
        }
        let sp_tree = slf.getattr("_spTree")?;
        kit::new(
            slf.py(),
            LazyIter::new(
                &sp_tree,
                Walk::members(slf.is_instance_of::<BasePlaceholders>(), false),
            ),
        )
        .map(Bound::into_any)
    }

    /// Return an instance of the appropriate shape proxy class for `shape_elm`.
    fn _shape_factory<'py>(
        slf: &Bound<'py, Self>,
        shape_elm: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        crate::shapes::base_shape_factory(shape_elm, slf.as_any())
    }

    /// Add a new placeholder shape based on `placeholder`.
    fn clone_placeholder(slf: &Bound<'_, Self>, placeholder: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let sp = placeholder.getattr("element")?;
        let sp_tree = slf.getattr("_spTree")?;
        let (Some(sp_el), Some(tree)) = (ours(&sp), ours(&sp_tree)) else {
            let (ph_type, orient, sz, idx) = (
                sp.getattr("ph_type")?,
                sp.getattr("ph_orient")?,
                sp.getattr("ph_sz")?,
                sp.getattr("ph_idx")?,
            );
            let id_ = slf.getattr("_next_shape_id")?;
            let name = slf.call_method1("_next_ph_name", (&ph_type, &id_, &orient))?;
            sp_tree.call_method1("add_placeholder", (id_, name, ph_type, orient, sz, idx))?;
            return Ok(());
        };
        let spec = sp_el.get().read(py, core::ph_spec)?;
        let id_ = slf.getattr("_next_shape_id")?;
        let ph_type = spec_enum(py, &spec.ty)?;
        let orient = val_to_py(py, spec.orient.clone())?;
        let name = slf.call_method1("_next_ph_name", (&ph_type, &id_, &orient))?;
        let id_text = crate::oxml_paths::formatted(&id_)?;
        let name = name.cast_into::<PyString>()?.to_cow()?.into_owned();
        tree.get().write(py, move |doc, n| {
            core::add_placeholder(doc, n, &id_text, &name, &spec).map(drop)
        })
    }

    /// Return the base name for a placeholder of `ph_type` in this shape collection.
    ///
    /// There is some variance between slide types, for example a notes slide uses a different
    /// name for the body placeholder, so this method can be overriden by subclasses.
    #[pyo3(signature = (*args, **kwargs))]
    fn ph_basename<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [ph_type] = kit::bind!(
            "pptx.shapes.shapetree._BaseShapes.ph_basename",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| wrong_count())?;
        ph_basename_table(slf.py())?.into_any().get_item(ph_type)
    }

    /// Next unique placeholder name for placeholder shape of type `ph_type`.
    fn _next_ph_name<'py>(
        slf: &Bound<'py, Self>,
        ph_type: &Bound<'py, PyAny>,
        id: &Bound<'py, PyAny>,
        orient: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let mut basename = slf.call_method1("ph_basename", (ph_type,))?;
        if orient.eq("vert")? {
            basename = percent_format(py, "Vertical %s", &basename)?;
        }
        let mut numpart = id.sub(1)?;
        let names = shape_names(&slf.getattr("_spTree")?)?;
        loop {
            let name = percent_format(py, "%s %d", (&basename, &numpart))?;
            if !names.contains(&name)? {
                return Ok(name);
            }
            numpart = increment_in_place(&numpart)?;
        }
    }

    #[getter]
    fn _next_shape_id<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        next_shape_id(slf)
    }
}

fn shape_names<'py>(sp_tree: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyList>> {
    let py = sp_tree.py();
    match ours(sp_tree) {
        Some(el) => {
            let names = el.get().read(py, |doc, _| core::shape_names(doc))?;
            PyList::new(py, names)
        }
        None => {
            let found = sp_tree.call_method1("xpath", ("//p:cNvPr/@name",))?;
            PyList::new(py, found.try_iter()?.collect::<PyResult<Vec<_>>>()?)
        }
    }
}

/// `value += 1` uses in-place addition and the interpreter's binary fallback.
fn increment_in_place<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = value.py();
    let one = 1_i32.into_pyobject(py)?;
    // SAFETY: both operands are live while attached and InPlaceAdd returns an owned reference.
    unsafe {
        Bound::from_owned_ptr_or_err(py, ffi::PyNumber_InPlaceAdd(value.as_ptr(), one.as_ptr()))
    }
}

/// `_BaseShapes._next_shape_id`: turbo mode counts up from the cached maximum.
fn next_shape_id<'py>(slf: &Bound<'py, BaseShapes>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    if !slf.getattr("_cached_max_shape_id")?.is_none() {
        let next = increment_in_place(&slf.getattr("_cached_max_shape_id")?)?;
        slf.setattr("_cached_max_shape_id", &next)?;
        return slf.getattr("_cached_max_shape_id");
    }
    let sp_tree = slf.getattr("_spTree")?;
    match ours(&sp_tree) {
        Some(el) => {
            let max = el.get().read(py, |doc, _| core::max_shape_id(doc))?;
            int_to_py(py, core::pyint_succ(&max))
        }
        None => sp_tree.getattr("max_shape_id")?.add(1),
    }
}

fn init_group_shapes() -> PyClassInitializer<BaseGroupShapes> {
    shapes_chain().add_subclass(BaseGroupShapes)
}

fn init_base_placeholders() -> PyClassInitializer<BasePlaceholders> {
    shapes_chain().add_subclass(BasePlaceholders)
}

fn init_parented() -> PyClassInitializer<ParentedElementProxy> {
    PyClassInitializer::from(ElementProxy::blank()).add_subclass(ParentedElementProxy::blank())
}

macro_rules! shapes_class {
    ($rust:ident, $name:literal, $base:ident, $init:path, $doc:literal) => {
        #[doc = $doc]
        #[kit::pyclass(
                                                            name = $name,
                                                            module = "rusty_pptx.shapes.shapetree",
                                                            extends = $base,
                                                            subclass,
                                                            frozen,
                                                            weakref
                                                        )]
        pub struct $rust;
    };
}

shapes_class!(
    BaseGroupShapes,
    "_BaseGroupShapes",
    BaseShapes,
    shapes_chain,
    "Base class for shape-trees that can add shapes."
);
shapes_class!(
    GroupShapes,
    "GroupShapes",
    BaseGroupShapes,
    init_group_shapes,
    "The sequence of child shapes belonging to a group shape."
);
shapes_class!(
    SlideShapes,
    "SlideShapes",
    BaseGroupShapes,
    init_group_shapes,
    "Sequence of shapes appearing on a slide."
);
shapes_class!(
    LayoutShapes,
    "LayoutShapes",
    BaseShapes,
    shapes_chain,
    "Sequence of shapes appearing on a slide layout."
);
shapes_class!(
    MasterShapes,
    "MasterShapes",
    BaseShapes,
    shapes_chain,
    "Sequence of shapes appearing on a slide master."
);
shapes_class!(
    BasePlaceholders,
    "BasePlaceholders",
    BaseShapes,
    shapes_chain,
    "Base class for placeholder collections."
);
shapes_class!(
    LayoutPlaceholders,
    "LayoutPlaceholders",
    BasePlaceholders,
    init_base_placeholders,
    "Sequence of |LayoutPlaceholder| instance for each placeholder shape on a slide layout."
);
shapes_class!(
    MasterPlaceholders,
    "MasterPlaceholders",
    BasePlaceholders,
    init_base_placeholders,
    "Sequence of MasterPlaceholder representing the placeholder shapes on a slide master."
);
shapes_class!(
    SlidePlaceholders,
    "SlidePlaceholders",
    ParentedElementProxy,
    init_parented,
    "Collection of placeholder shapes on a slide."
);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.shapetree._BaseGroupShapes", gc)]
impl BaseGroupShapes {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        shapes_chain().add_subclass(BaseGroupShapes)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [grp_sp, parent] = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes.__init__",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        write_shapes(slf.as_any(), &grp_sp, &parent)?;
        slf.setattr(intern!(slf.py(), "_grpSp"), grp_sp)
    }

    /// Add a newly created connector shape to the end of this shape tree.
    ///
    /// `connector_type` is a member of the :ref:`MsoConnectorType` enumeration and the end-point
    /// values are specified as EMU values. The returned connector is of type `connector_type` and
    /// has begin and end points as specified.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_connector<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [connector_type, begin_x, begin_y, end_x, end_y] = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes.add_connector",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let cxn_sp = slf.call_method1(
            "_add_cxnSp",
            (connector_type, begin_x, begin_y, end_x, end_y),
        )?;
        slf.call_method0("_recalculate_extents")?;
        slf.call_method1("_shape_factory", (cxn_sp,))
    }

    /// Add a new chart of `chart_type` to the slide.
    ///
    /// The chart is positioned at (`x`, `y`), has size (`cx`, `cy`), and depicts `chart_data`.
    /// `chart_type` is one of the :ref:`XlChartType` enumeration values. `chart_data` is a
    /// |ChartData| object populated with the categories and series values for the chart.
    ///
    /// Note that a |GraphicFrame| shape object is returned, not the |Chart| object contained in
    /// that graphic frame shape. The chart object may be accessed using the :attr:`chart`
    /// property of the returned |GraphicFrame| object.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_chart<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [chart_type, x, y, cx, cy, chart_data] = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes.add_chart",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let r_id = slf
            .getattr("part")?
            .call_method1("add_chart_part", (chart_type, chart_data))?;
        let graphic_frame = slf.call_method1("_add_chart_graphicFrame", (r_id, x, y, cx, cy))?;
        slf.call_method0("_recalculate_extents")?;
        slf.call_method1("_shape_factory", (graphic_frame,))
    }

    /// Return |FreeformBuilder| object to specify a freeform shape.
    ///
    /// The optional `start_x` and `start_y` arguments specify the starting pen position in local
    /// coordinates. They will be rounded to the nearest integer before use and each default to
    /// zero.
    ///
    /// The optional `scale` argument specifies the size of local coordinates proportional to
    /// slide coordinates (EMU). If the vertical scale is different than the horizontal scale
    /// (local coordinate units are "rectangular"), a pair of numeric values can be provided as
    /// the `scale` argument, e.g. `scale=(1.0, 2.0)`. In this case the first number is
    /// interpreted as the horizontal (X) scale and the second as the vertical (Y) scale.
    ///
    /// A convenient method for calculating scale is to divide a |Length| object by an equivalent
    /// count of local coordinate units, e.g. `scale = Inches(1)/1000` for 1000 local units per
    /// inch.
    #[pyo3(signature = (*args, **kwargs))]
    fn build_freeform<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [start_x, start_y, scale] = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes.build_freeform",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let start_x = match start_x {
            Some(v) => v,
            None => 0_i32.into_pyobject(py)?.into_any(),
        };
        let start_y = match start_y {
            Some(v) => v,
            None => 0_i32.into_pyobject(py)?.into_any(),
        };
        let scale = match scale {
            Some(v) => v,
            None => 1.0_f64.into_pyobject(py)?.into_any(),
        };
        let (x_scale, y_scale) = if scale.is_instance_of::<PyTuple>() {
            crate::kit::args::unpack2(&scale)?
        } else {
            (scale.clone(), scale)
        };
        py.import("rusty_pptx.shapes.freeform")?
            .getattr("FreeformBuilder")?
            .call_method1("new", (slf, start_x, start_y, x_scale, y_scale))
    }

    /// Return a |GroupShape| object newly appended to this shape tree.
    ///
    /// The group shape is empty and must be populated with shapes using methods on its shape
    /// tree, available on its `.shapes` property. The position and extents of the group shape are
    /// determined by the shapes it contains; its position and extents are recalculated each time
    /// a shape is added to it.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_group_shape<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let given = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes.add_group_shape",
            args,
            kwargs
        )?;
        let shapes = given.into_iter().next().flatten();
        let shapes: Bound<'py, PyAny> = match shapes.as_ref() {
            Some(s) => py.get_type::<PyTuple>().call1((s,))?,
            None => PyTuple::empty(py).into_any(),
        };
        let grp_sp = slf.getattr("_element")?.call_method0("add_grpSp")?;
        for shape in shapes.try_iter()? {
            grp_sp.call_method1(
                "insert_element_before",
                (shape?.getattr("_element")?, "p:extLst"),
            )?;
        }
        if shapes.is_truthy()? {
            grp_sp.call_method0("recalculate_extents")?;
        }
        slf.call_method1("_shape_factory", (grp_sp,))
    }

    /// Return new |Shape| object appended to this shape tree.
    ///
    /// `autoshape_type_id` is a member of :ref:`MsoAutoShapeType` e.g. `MSO_SHAPE.RECTANGLE`
    /// specifying the type of shape to be added. The remaining arguments specify the new shape's
    /// position and size.
    #[pyo3(
        signature = (*args, **kwargs)
    )]
    fn add_shape<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [autoshape_type_id, left, top, width, height] = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes.add_shape",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let autoshape_type = py
            .import("rusty_pptx.shapes.autoshape")?
            .getattr("AutoShapeType")?
            .call1((&autoshape_type_id,))?;
        let sp = slf.call_method1("_add_sp", (autoshape_type, left, top, width, height))?;
        slf.call_method0("_recalculate_extents")?;
        slf.call_method1("_shape_factory", (sp,))
    }

    /// Return newly added text box shape appended to this shape tree.
    ///
    /// The text box is of the specified size, located at the specified position on the slide.
    #[pyo3(
        signature = (*args, **kwargs)
    )]
    fn add_textbox<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [left, top, width, height] = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes.add_textbox",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let sp = slf.call_method1("_add_textbox_sp", (left, top, width, height))?;
        slf.call_method0("_recalculate_extents")?;
        slf.call_method1("_shape_factory", (sp,))
    }

    /// Add picture shape displaying image in `image_file`.
    ///
    /// `image_file` can be either a path to a file (a string) or a file-like object. The picture
    /// is positioned with its top-left corner at (`top`, `left`). If `width` and `height` are
    /// both |None|, the native size of the image is used. If only one of `width` or `height` is
    /// used, the unspecified dimension is calculated to preserve the aspect ratio of the image.
    /// If both are specified, the picture is stretched to fit, without regard to its native
    /// aspect ratio.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_picture<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let given = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes.add_picture",
            args,
            kwargs
        )?;
        let [Some(image_file), Some(left), Some(top), width, height] = &given[..] else {
            return Err(PyTypeError::new_err(
                "argument binding returned the wrong count",
            ));
        };
        let or_none =
            |v: &Option<Bound<'py, PyAny>>| v.clone().unwrap_or_else(|| py.None().into_bound(py));
        let got = slf
            .getattr("part")?
            .call_method1("get_or_add_image_part", (image_file,))?;
        let (image_part, r_id) = crate::kit::args::unpack2(&got)?;
        let pic = slf.call_method1(
            "_add_pic_from_image_part",
            (image_part, r_id, left, top, or_none(width), or_none(height)),
        )?;
        slf.call_method0("_recalculate_extents")?;
        slf.call_method1("_shape_factory", (pic,))
    }

    /// Return newly-created GraphicFrame shape embedding `object_file`.
    ///
    /// The returned graphic-frame shape contains `object_file` as an embedded OLE object. It is
    /// displayed as an icon at `left`, `top` with size `width`, `height`. `width` and `height`
    /// may be omitted when `prog_id` is a member of `PROG_ID`, in which case the default icon
    /// size is used. This is advised for best appearance where applicable because it avoids an
    /// icon with a "stretched" appearance.
    ///
    /// `object_file` may either be a str path to a file or file-like object (such as
    /// `io.BytesIO`) containing the bytes of the object to be embedded (such as an Excel file).
    ///
    /// `prog_id` can be either a member of `pptx.enum.shapes.PROG_ID` or a str value like
    /// `"Adobe.Exchange.7"` determined by inspecting the XML generated by PowerPoint for an
    /// object of the desired type.
    ///
    /// `icon_file` may either be a str path to an image file or a file-like object containing
    /// the image. The image provided will be displayed in lieu of the OLE object;
    /// double-clicking on the image opens the object (subject to operating-system limitations).
    /// The image file can be any supported image file. Those produced by PowerPoint itself are
    /// generally EMF and can be harvested from a PPTX package that embeds such an object. PNG
    /// and JPG also work fine.
    ///
    /// `icon_width` and `icon_height` are `Length` values (e.g. Emu() or Inches()) that
    /// describe the size of the icon image within the shape. These should be omitted unless a
    /// custom `icon_file` is provided. The dimensions must be discovered by inspecting the XML.
    /// Automatic resizing of the OLE-object shape can occur when the icon is double-clicked if
    /// these values are not as set by PowerPoint. This behavior may only manifest in the Windows
    /// version of PowerPoint.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_ole_object<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let given = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes.add_ole_object",
            args,
            kwargs
        )?;
        crate::ole::add_ole_object(slf.as_any(), &given)
    }

    /// Return the index of `shape` in this sequence.
    ///
    /// Raises |ValueError| if `shape` is not in the collection.
    #[pyo3(signature = (*args, **kwargs))]
    fn index<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [shape] = kit::bind!("pptx.shapes.shapetree._BaseGroupShapes.index", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let shape_elms = PyList::new(
            py,
            slf.getattr("_element")?
                .call_method0("iter_shape_elms")?
                .try_iter()?
                .collect::<PyResult<Vec<_>>>()?,
        )?;
        shape_elms.call_method1("index", (shape.getattr("element")?,))
    }

    /// Return a newly-added `p:cxnSp` element as specified.
    ///
    /// The `p:cxnSp` element is for a connector of `connector_type` beginning at (`begin_x`,
    /// `begin_y`) and extending to (`end_x`, `end_y`).
    #[pyo3(name = "_add_cxnSp", signature = (connector_type, begin_x, begin_y, end_x, end_y))]
    fn add_cxn_sp<'py>(
        slf: &Bound<'py, Self>,
        connector_type: &Bound<'py, PyAny>,
        begin_x: &Bound<'py, PyAny>,
        begin_y: &Bound<'py, PyAny>,
        end_x: &Bound<'py, PyAny>,
        end_y: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        use pyo3::basic::CompareOp;
        let py = slf.py();
        let id_ = slf.getattr("_next_shape_id")?;
        let name = percent_format(py, "Connector %d", (id_.sub(1)?,))?;
        let flip_h = begin_x.rich_compare(end_x, CompareOp::Gt)?;
        let flip_v = begin_y.rich_compare(end_y, CompareOp::Gt)?;
        let min = py.import("builtins")?.getattr("min")?;
        let x = min.call1((begin_x, end_x))?;
        let y = min.call1((begin_y, end_y))?;
        let cx = end_x.sub(begin_x)?.abs()?;
        let cy = end_y.sub(begin_y)?.abs()?;
        slf.getattr("_element")?.call_method1(
            "add_cxnSp",
            (id_, name, connector_type, x, y, cx, cy, flip_h, flip_v),
        )
    }

    /// Return newly-added `p:sp` element as specified.
    ///
    /// `p:sp` element is of `autoshape_type` at position (`x`, `y`) and of size (`cx`, `cy`).
    #[pyo3(signature = (autoshape_type, x, y, cx, cy))]
    fn _add_sp<'py>(
        slf: &Bound<'py, Self>,
        autoshape_type: &Bound<'py, PyAny>,
        x: &Bound<'py, PyAny>,
        y: &Bound<'py, PyAny>,
        cx: &Bound<'py, PyAny>,
        cy: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let id_ = slf.getattr("_next_shape_id")?;
        let name = percent_format(
            py,
            "%s %d",
            (autoshape_type.getattr("basename")?, id_.sub(1)?),
        )?;
        slf.getattr("_grpSp")?.call_method1(
            "add_autoshape",
            (id_, name, autoshape_type.getattr("prst")?, x, y, cx, cy),
        )
    }

    /// Return a newly appended `p:pic` element as specified.
    ///
    /// The `p:pic` element displays the image in `image_part` with size and position specified by
    /// `x`, `y`, `cx`, and `cy`. The element is appended to the shape tree, causing it to be
    /// displayed first in z-order on the slide.
    #[pyo3(signature = (*args, **kwargs))]
    #[allow(non_snake_case)]
    fn _add_pic_from_image_part<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [image_part, rId, x, y, cx, cy] = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes._add_pic_from_image_part",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let (image_part, x, y, cx, cy) = (&image_part, &x, &y, &cx, &cy);
        let py = slf.py();
        let id_ = slf.getattr("_next_shape_id")?;
        let scaled = image_part.call_method1("scale", (cx, cy))?;
        let (scaled_cx, scaled_cy) = crate::kit::args::unpack2(&scaled)?;
        let name = percent_format(py, "Picture %d", id_.sub(1)?)?;
        let desc = image_part.getattr("desc")?;
        slf.getattr("_grpSp")?.call_method1(
            "add_pic",
            (id_, name, desc, rId, x, y, scaled_cx, scaled_cy),
        )
    }

    /// Return new `p:graphicFrame` element appended to this shape tree.
    ///
    /// The `p:graphicFrame` element has the specified position and size and refers to the chart
    /// part identified by `rId`.
    #[pyo3(name = "_add_chart_graphicFrame", signature = (*args, **kwargs))]
    fn add_chart_graphic_frame<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [r_id, x, y, cx, cy] = kit::bind!(
            "pptx.shapes.shapetree._BaseGroupShapes._add_chart_graphicFrame",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let py = slf.py();
        let shape_id = slf.getattr("_next_shape_id")?;
        let name = percent_format(py, "Chart %d", (shape_id.sub(1)?,))?;
        let graphic_frame = py
            .import("rusty_pptx.oxml.shapes.graphfrm")?
            .getattr("CT_GraphicalObjectFrame")?
            .call_method1(
                "new_chart_graphicFrame",
                (shape_id, name, r_id, x, y, cx, cy),
            )?;
        slf.getattr("_spTree")?
            .call_method1("append", (&graphic_frame,))?;
        Ok(graphic_frame)
    }

    /// Return newly-appended textbox `p:sp` element.
    ///
    /// Element has position (`x`, `y`) and size (`cx`, `cy`).
    #[pyo3(signature = (x, y, cx, cy))]
    fn _add_textbox_sp<'py>(
        slf: &Bound<'py, Self>,
        x: &Bound<'py, PyAny>,
        y: &Bound<'py, PyAny>,
        cx: &Bound<'py, PyAny>,
        cy: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let id_ = slf.getattr("_next_shape_id")?;
        let name = percent_format(py, "TextBox %d", id_.sub(1)?)?;
        slf.getattr("_spTree")?
            .call_method1("add_textbox", (id_, name, x, y, cx, cy))
    }

    /// Adjust position and size to incorporate all contained shapes.
    ///
    /// This would typically be called when a contained shape is added, removed, or its position
    /// or size updated.
    fn _recalculate_extents(_slf: &Bound<'_, Self>) {}
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.shapetree.GroupShapes", gc)]
impl GroupShapes {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        init_group_shapes().add_subclass(GroupShapes)
    }

    /// Adjust position and size to incorporate all contained shapes.
    ///
    /// This would typically be called when a contained shape is added, removed, or its position
    /// or size updated.
    fn _recalculate_extents(slf: &Bound<'_, Self>) -> PyResult<()> {
        slf.getattr("_grpSp")?.call_method0("recalculate_extents")?;
        Ok(())
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.shapetree.SlideShapes", gc)]
impl SlideShapes {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        init_group_shapes().add_subclass(SlideShapes)
    }

    /// Add placeholder shapes based on those in `slide_layout`.
    ///
    /// Z-order of placeholders is preserved. Latent placeholders (date, slide number, and footer)
    /// are not cloned.
    fn clone_layout_placeholders(
        slf: &Bound<'_, Self>,
        slide_layout: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        for placeholder in slide_layout
            .call_method0("iter_cloneable_placeholders")?
            .try_iter()?
        {
            slf.call_method1("clone_placeholder", (placeholder?,))?;
        }
        Ok(())
    }

    /// Sequence of placeholder shapes in this slide.
    #[getter]
    fn placeholders<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("parent")?.getattr("placeholders")
    }

    /// Return newly added movie shape displaying video in `movie_file`.
    ///
    /// **EXPERIMENTAL.** This method has important limitations:
    ///
    /// * The size must be specified; no auto-scaling such as that provided by :meth:`add_picture`
    ///   is performed.
    /// * The MIME type of the video file should be specified, e.g. 'video/mp4'. The provided
    ///   video file is not interrogated for its type. The MIME type `video/unknown` is used by
    ///   default (and works fine in tests as of this writing).
    /// * A poster frame image must be provided, it cannot be automatically extracted from the
    ///   video file. If no poster frame is provided, the default "media loudspeaker" image will
    ///   be used.
    ///
    /// Return a newly added movie shape to the slide, positioned at (`left`, `top`), having size
    /// (`width`, `height`), and containing `movie_file`. Before the video is started,
    /// `poster_frame_image` is displayed as a placeholder for the video.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_movie<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let given = kit::bind!("pptx.shapes.shapetree.SlideShapes.add_movie", args, kwargs)?;
        crate::movie::add_movie(slf.as_any(), &given)
    }

    /// Add a `p:video` element under `p:sld/p:timing`.
    ///
    /// The element will refer to the specified `pic` element by its shape id, and cause the
    /// video play controls to appear for that video.
    #[pyo3(signature = (*args, **kwargs))]
    fn _add_video_timing<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<()> {
        let [pic] = kit::bind!(
            "pptx.shapes.shapetree.SlideShapes._add_video_timing",
            args,
            kwargs
        )?
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        crate::movie::add_video_timing(slf.as_any(), &pic)
    }

    /// Add a |GraphicFrame| object containing a table.
    ///
    /// The table has the specified number of `rows` and `cols` and the specified position and
    /// size. `width` is evenly distributed between the columns of the new table. Likewise,
    /// `height` is evenly distributed between the rows. Note that the `.table` property on the
    /// returned |GraphicFrame| shape must be used to access the enclosed |Table| object.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_table<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [rows, cols, left, top, width, height] =
            kit::bind!("pptx.shapes.shapetree.SlideShapes.add_table", args, kwargs)?
                .try_into()
                .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let graphic_frame = slf.call_method1(
            "_add_graphicFrame_containing_table",
            (rows, cols, left, top, width, height),
        )?;
        slf.call_method1("_shape_factory", (graphic_frame,))
    }

    /// Return a newly added `p:graphicFrame` element containing a table as specified.
    #[pyo3(signature = (rows, cols, x, y, cx, cy), name = "_add_graphicFrame_containing_table")]
    fn add_graphic_frame_containing_table<'py>(
        slf: &Bound<'py, Self>,
        rows: &Bound<'py, PyAny>,
        cols: &Bound<'py, PyAny>,
        x: &Bound<'py, PyAny>,
        y: &Bound<'py, PyAny>,
        cx: &Bound<'py, PyAny>,
        cy: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let id_ = slf.getattr("_next_shape_id")?;
        let name = percent_format(py, "Table %d", id_.sub(1)?)?;
        slf.getattr("_spTree")?
            .call_method1("add_table", (id_, name, rows, cols, x, y, cx, cy))
    }

    /// The title placeholder shape on the slide.
    ///
    /// |None| if the slide has no title placeholder.
    #[getter]
    fn title<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        for elm in slf
            .getattr("_spTree")?
            .call_method0("iter_ph_elms")?
            .try_iter()?
        {
            let elm = elm?;
            if elm.getattr("ph_idx")?.eq(0)? {
                return slf.call_method1("_shape_factory", (elm,));
            }
        }
        Ok(py.None().into_bound(py))
    }

    /// Return an instance of the appropriate shape proxy class for `shape_elm`.
    fn _shape_factory<'py>(
        slf: &Bound<'py, Self>,
        shape_elm: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        crate::shapes::slide_shape_factory(shape_elm, slf.as_any())
    }
}

macro_rules! factory_shapes_methods {
    ($rust:ident, $id:literal, $init:path, $factory:path, $arg:ident $(, { $($extra:tt)* })?) => {
        #[guard_macros::guarded_methods]
        #[kit::pymethods($id, gc)]
        impl $rust {
            $($($extra)*)?

            #[new]
            #[pyo3(signature = (*_args, **_kwargs))]
            fn __new__(
                _args: &Bound<'_, PyTuple>,
                _kwargs: Option<&Bound<'_, PyDict>>,
            ) -> PyClassInitializer<Self> {
                $init().add_subclass($rust)
            }

            /// Return an instance of the appropriate shape proxy class for `shape_elm`.
            fn _shape_factory<'py>(
                slf: &Bound<'py, Self>,
                $arg: &Bound<'py, PyAny>,
            ) -> PyResult<Bound<'py, PyAny>> {
                $factory($arg, slf.as_any())
            }
        }
    };
}

factory_shapes_methods!(
    LayoutShapes,
    "pptx.shapes.shapetree.LayoutShapes",
    shapes_chain,
    crate::shapes::layout_shape_factory,
    shape_elm
);
factory_shapes_methods!(
    MasterShapes,
    "pptx.shapes.shapetree.MasterShapes",
    shapes_chain,
    crate::shapes::master_shape_factory,
    shape_elm
);
factory_shapes_methods!(
    LayoutPlaceholders,
    "pptx.shapes.shapetree.LayoutPlaceholders",
    init_base_placeholders,
    crate::shapes::layout_shape_factory,
    shape_elm,
    {
        /// The first placeholder shape with matching `idx` value, or `default` if not found.
        #[pyo3(signature = (*args, **kwargs))]
        fn get<'py>(
            slf: &Bound<'py, Self>,
            args: &Bound<'py, PyTuple>,
            kwargs: Option<&Bound<'py, PyDict>>,
        ) -> PyResult<Bound<'py, PyAny>> {
            let py = slf.py();
            let given = kit::bind!("pptx.shapes.shapetree.LayoutPlaceholders.get", args, kwargs)?;
            let [Some(idx), default] = &given[..] else {
                return Err(PyTypeError::new_err(
                    "argument binding returned the wrong count",
                ));
            };
            for placeholder in slf.try_iter()? {
                let placeholder = placeholder?;
                let ph_idx =
                    crate::shapes::read_member(&placeholder.getattr("element")?, "ph_idx")?;
                if ph_idx.eq(idx)? {
                    return Ok(placeholder);
                }
            }
            Ok(default.clone().unwrap_or_else(|| py.None().into_bound(py)))
        }
    }
);
factory_shapes_methods!(
    MasterPlaceholders,
    "pptx.shapes.shapetree.MasterPlaceholders",
    init_base_placeholders,
    crate::shapes::master_shape_factory,
    placeholder_elm,
    {
        /// Return the first placeholder shape with type `ph_type` (e.g. 'body').
        ///
        /// Returns `default` if no such placeholder shape is present in the collection.
        #[pyo3(signature = (*args, **kwargs))]
        fn get<'py>(
            slf: &Bound<'py, Self>,
            args: &Bound<'py, PyTuple>,
            kwargs: Option<&Bound<'py, PyDict>>,
        ) -> PyResult<Bound<'py, PyAny>> {
            let py = slf.py();
            let given = kit::bind!("pptx.shapes.shapetree.MasterPlaceholders.get", args, kwargs)?;
            let [Some(ph_type), default] = &given[..] else {
                return Err(PyTypeError::new_err(
                    "argument binding returned the wrong count",
                ));
            };
            for placeholder in slf.try_iter()? {
                let placeholder = placeholder?;
                if placeholder.getattr("ph_type")?.eq(ph_type)? {
                    return Ok(placeholder);
                }
            }
            Ok(default.clone().unwrap_or_else(|| py.None().into_bound(py)))
        }
    }
);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.shapetree.BasePlaceholders", gc)]
impl BasePlaceholders {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        shapes_chain().add_subclass(BasePlaceholders)
    }

    /// True if `shape_elm` is a placeholder shape, False otherwise.
    #[staticmethod]
    #[pyo3(signature = (shape_elm))]
    fn _is_member_elm<'py>(shape_elm: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        crate::shapes::read_member(shape_elm, "has_ph_elm")
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.shapetree.SlidePlaceholders", gc)]
impl SlidePlaceholders {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        init_parented().add_subclass(SlidePlaceholders)
    }

    /// Return count of placeholder shapes.
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        let mut count = 0;
        for e in slf
            .getattr("_element")?
            .call_method0("iter_ph_elms")?
            .try_iter()?
        {
            e?;
            count += 1;
        }
        Ok(count)
    }
}

/// What `SlidePlaceholders.__iter__` runs: the placeholder elements, sorted by `idx` when `iter()`
/// was called, turned into shapes one at a time as upstream's generator expression does.
#[derive(GcRefs)]
struct PlaceholderBody {
    owner: Py<PyAny>,
    items: Vec<Py<PyAny>>,
    #[gc(skip)]
    pos: usize,
}

impl Body for PlaceholderBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let Some(item) = self.items.get(self.pos) else {
            return Ok(None);
        };
        let made = crate::shapes::slide_shape_factory(item.bind(py), self.owner.bind(py))?;
        self.pos += 1;
        Ok(Some(made.unbind()))
    }
}

#[kit::pyclass(
    name = "_PlaceholderIter",
    module = "rusty_pptx.shapes.shapetree",
    frozen,
    weakref
)]
pub struct PlaceholderIter {
    core: IterCore,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl PlaceholderIter {}

/// The `__getitem__` and `__iter__` of `SlidePlaceholders`: plain functions, as upstream's are.
pub struct SlidePlaceholdersMethods;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.shapes.shapetree.SlidePlaceholders", onto = SlidePlaceholders)]
impl SlidePlaceholdersMethods {
    /// Access placeholder shape having `idx`.
    ///
    /// Note that while this looks like list access, idx is actually a dictionary key and will
    /// raise |KeyError| if no placeholder with that idx value is in the collection.
    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        idx: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        for e in slf
            .getattr("_element")?
            .call_method0("iter_ph_elms")?
            .try_iter()?
        {
            let e = e?;
            if crate::shapes::read_member(&e, "ph_idx")?.eq(idx)? {
                return crate::shapes::slide_shape_factory(&e, slf);
            }
        }
        let message = percent_format(py, "no placeholder on this slide with idx == %d", idx)?;
        Err(pyo3::exceptions::PyKeyError::new_err(
            message.cast::<PyString>()?.to_cow()?.into_owned(),
        ))
    }

    /// Generate placeholder shapes in `idx` order.
    fn __iter__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let found = PyList::new(
            py,
            slf.getattr("_element")?
                .call_method0("iter_ph_elms")?
                .try_iter()?
                .collect::<PyResult<Vec<_>>>()?,
        )?;
        let key = py
            .import("operator")?
            .getattr("attrgetter")?
            .call1(("ph_idx",))?;
        let options = PyDict::new(py);
        options.set_item("key", key)?;
        let ph_elms = py
            .import("builtins")?
            .getattr("sorted")?
            .call((found,), Some(&options))?;
        let items = ph_elms
            .try_iter()?
            .map(|e| e.map(Bound::unbind))
            .collect::<PyResult<Vec<_>>>()?;
        let body = PlaceholderBody {
            owner: slf.clone().unbind(),
            items,
            pos: 0,
        };
        let source = kit::new(
            py,
            PlaceholderIter {
                written: crate::kit::gc::Written::new(),
                core: IterCore::named(
                    body,
                    "<genexpr>",
                    "SlidePlaceholders.__iter__.<locals>.<genexpr>",
                ),
            },
        )?;
        let factory = PLACEHOLDER_GENERATOR_FACTORY.get_or_try_init(py, || {
            let module = kit::source::module(
                py,
                c"def make(source):\n    return (item for item in source)\n",
                c"rusty_pptx_placeholder_iterator.py",
                c"rusty_pptx_placeholder_iterator",
            )?;
            Ok::<_, PyErr>(module.getattr("make")?.unbind())
        })?;
        let generator = factory.bind(py).call1((source,))?;
        generator.setattr(
            "__qualname__",
            "SlidePlaceholders.__iter__.<locals>.<genexpr>",
        )?;
        Ok(generator)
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
        BaseShapes,
        BaseGroupShapes,
        GroupShapes,
        SlideShapes,
        LayoutShapes,
        MasterShapes,
        BasePlaceholders,
        LayoutPlaceholders,
        MasterPlaceholders,
        SlidePlaceholders,
    );
    kit::register_function_as(m, "_slide_placeholders", slide_placeholders_kit)?;
    kit::register_function_as(m, "_slide_shapes", slide_shapes_kit)?;
    kit::register_function_as(m, "_layout_placeholders", layout_placeholders_kit)?;
    kit::register_function_as(m, "_layout_shapes", layout_shapes_kit)?;
    kit::register_function_as(m, "_master_placeholders", master_placeholders_kit)?;
    kit::register_function_as(m, "_master_shapes", master_shapes_kit)?;
    kit::register::<PlaceholderIter>(m)?;
    plain_name(&py.get_type::<PlaceholderIter>())?;
    kit::install::<SlidePlaceholdersMethods>(m)?;
    record_hooks(py)?;
    record_stock(py)
}
