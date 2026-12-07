//! `pptx.slide`: slides, slide layouts and slide masters, the collections over their id lists, and the
//! `Presentation` members that build them. State lives where upstream keeps it (`_element`,
//! `_part`, `_parent`, `_sldIdLst`...) and is read with Python attribute access, so a stand-in
//! object behaves as it does upstream.

use crate::kit::gc::NativeFn;
use crate::kit::iter::{Body, IterCore};
use crate::kit::recursion::{CUnits, Reentry};
use crate::kit::{self, GcRefs};
use pyo3::exceptions::{PyBaseException, PyIndexError, PyStopIteration, PyTypeError, PyValueError};
use pyo3::ffi;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyIterator, PyList, PyString, PyTuple};
use rusty_pptx_core::error::{Error, Result as CoreResult};
use rusty_pptx_core::oxml::PyVal;
use rusty_pptx_core::oxml::schema_generated::{
    ct_presentation, ct_slide_id, ct_slide_id_list, ct_slide_layout_id_list,
    ct_slide_layout_id_list_entry, ct_slide_master, ct_slide_master_id_list,
    ct_slide_master_id_list_entry,
};
use rusty_pptx_core::slide::{self as core, ShapeClass, ShapeFactory};
use rusty_pptx_core::xml::{Document, NodeId};
use std::ptr;

use crate::convert::{percent_format, validate_string};
use crate::element::{Element, val_to_py, wrap, wrap_from_pin, wrap_list};
use crate::errors::to_py_err;
use crate::kit::args::wrong_count;
use crate::shared::{ElementProxy, ParentedElementProxy, PartElementProxy, plain_name};

// ----------------------------------------------------------------------------- helpers

/// `read_only` for a class named by the caller (an element's upstream class).
pub(crate) fn read_only_named(py: Python<'_>, class: &str, attr: &str) -> PyErr {
    to_py_err(
        py,
        Error::NoSetter {
            attr: attr.into(),
            class: class.to_owned(),
        },
    )
}

/// The native element behind `obj`, when it is one of ours.
pub(crate) fn ours<'py>(obj: &Bound<'py, PyAny>) -> Option<Bound<'py, Element>> {
    obj.clone().cast_into::<Element>().ok()
}

pub(crate) fn element_attr<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_element")
}

/// `new` raised by the interpreter while `context` is the exception being handled, so that
/// CPython sets the context and breaks the cycles in it as it does for a `raise` in an `except`.
pub(crate) fn with_context(py: Python<'_>, new: PyErr, context: PyErr) -> PyErr {
    let context = context.into_value(py);
    let new = new.into_value(py);
    with_handled_exception(context.bind(py), || {
        // SAFETY: `new` and its type are live on this attached thread.
        unsafe { ffi::PyErr_SetObject(ffi::Py_TYPE(new.as_ptr()).cast(), new.as_ptr()) };
    });
    PyErr::fetch(py)
}

/// Run a body with the same handled-exception state as Python's `except` block.
pub(crate) fn with_handled_exception<T>(
    context: &Bound<'_, PyBaseException>,
    body: impl FnOnce() -> T,
) -> T {
    struct RestoreExcInfo {
        kind: *mut ffi::PyObject,
        value: *mut ffi::PyObject,
        traceback: *mut ffi::PyObject,
    }

    impl Drop for RestoreExcInfo {
        fn drop(&mut self) {
            // SAFETY: on the same attached thread, return the owned references from GetExcInfo.
            unsafe { ffi::PyErr_SetExcInfo(self.kind, self.value, self.traceback) };
        }
    }

    let mut previous = RestoreExcInfo {
        kind: ptr::null_mut(),
        value: ptr::null_mut(),
        traceback: ptr::null_mut(),
    };
    // SAFETY: `context` is live on this attached thread and SetExcInfo takes owned references.
    unsafe {
        ffi::PyErr_GetExcInfo(
            &mut previous.kind,
            &mut previous.value,
            &mut previous.traceback,
        );
        let c = context.as_ptr();
        let kind_of_c = ffi::Py_TYPE(c).cast::<ffi::PyObject>();
        ffi::Py_IncRef(kind_of_c);
        ffi::Py_IncRef(c);
        ffi::PyErr_SetExcInfo(kind_of_c, c, ffi::PyException_GetTraceback(c));
    }
    body()
}

/// The indexed id element, with the collection's message on `IndexError`.
fn related_id_element<'py>(
    owner: &Bound<'py, PyAny>,
    lst_attr: &str,
    list_name: &str,
    idx: &Bound<'py, PyAny>,
    out_of_range: &str,
    nodes: fn(&Document, NodeId) -> CoreResult<Vec<NodeId>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = owner.py();
    let lst = owner.getattr(lst_attr)?;
    match ours(&lst) {
        Some(el) => {
            let found = el.get().read(py, nodes)?;
            let loc = el.get().loc();
            if idx.get_type().is(py.get_type::<pyo3::types::PyInt>())
                && let Ok(i) = idx.extract::<i64>()
            {
                let len = found.len() as i64;
                let at = if i < 0 { i + len } else { i };
                if at < 0 || at >= len {
                    return Err(with_context(
                        py,
                        PyIndexError::new_err(out_of_range.to_owned()),
                        PyIndexError::new_err("list index out of range"),
                    ));
                }
                wrap(py, &loc, found[at as usize])
            } else {
                let items = wrap_list(py, &loc, found)?;
                index_list(&items.into_any(), idx, out_of_range)
            }
        }
        None => index_list(&lst.getattr(list_name)?, idx, out_of_range),
    }
}

fn call_related<'py>(
    owner: &Bound<'py, PyAny>,
    item: &Bound<'py, PyAny>,
    relate: &str,
    rid: fn(&Document, NodeId) -> CoreResult<PyVal>,
) -> PyResult<Bound<'py, PyAny>> {
    let method = owner.getattr("part")?.getattr(relate)?;
    method.call1((rid_of(item, rid)?,))
}

pub(crate) fn index_list<'py>(
    items: &Bound<'py, PyAny>,
    idx: &Bound<'py, PyAny>,
    out_of_range: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = items.py();
    match items.get_item(idx) {
        Ok(v) => Ok(v),
        Err(e) if e.is_instance_of::<PyIndexError>(py) => Err(with_context(
            py,
            PyIndexError::new_err(out_of_range.to_owned()),
            e,
        )),
        Err(e) => Err(e),
    }
}

pub(crate) fn rid_of<'py>(
    item: &Bound<'py, PyAny>,
    rid: fn(&Document, NodeId) -> CoreResult<PyVal>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = item.py();
    if let Some(el) = ours(item)
        && let Some(val) = el.get().read(py, |doc, n| {
            if rusty_pptx_core::oxml::engine::class_of(doc, n)?.is_some_and(|c| {
                matches!(
                    rusty_pptx_core::oxml::schema_generated::CLASSES[c].name,
                    "CT_SlideId" | "CT_SlideLayoutIdListEntry" | "CT_SlideMasterIdListEntry"
                )
            }) {
                rid(doc, n).map(Some)
            } else {
                Ok(None)
            }
        })?
    {
        return val_to_py(py, val);
    }
    item.getattr("rId")
}

/// `len(self.<lst_attr>)`.
fn child_count(owner: &Bound<'_, PyAny>, lst_attr: &str) -> PyResult<usize> {
    owner.getattr(lst_attr)?.len()
}

pub(crate) type RidFn = fn(&Document, NodeId) -> CoreResult<PyVal>;

/// What a [LazyIter] walks.
#[derive(Clone, Copy, kit::NoRefs)]
pub(crate) enum Walk {
    /// The related objects of an id list: each `rId` is resolved through the owner's part as
    /// its item is produced.
    Related {
        lst_attr: &'static str,
        list_name: &'static str,
        rid: NativeFn<RidFn>,
        relate: &'static str,
    },
    /// `SlideLayout.iter_cloneable_placeholders`: the layout's placeholders but the latent ones.
    Cloneable,
    /// The shape (or placeholder) children of a shape tree: the elements themselves when the
    /// owner is the tree element (`iter_shape_elms`), else `owner._shape_factory(element)` for
    /// each member of a shape collection.
    Members { ph_only: bool, factory: bool },
    /// `_BaseShapes.__iter__` of a collection that has its own `_iter_member_elms` or
    /// `_is_member_elm`: `self._shape_factory(e)` for each `e` of `self._iter_member_elms()`.
    Elements,
    /// `_BaseShapes._iter_member_elms` of a collection that has its own `_is_member_elm`: the
    /// children of `self._spTree.iter_shape_elms()` that `self._is_member_elm` accepts.
    Filtered,
}

impl Walk {
    pub(crate) fn members(ph_only: bool, factory: bool) -> Walk {
        Walk::Members { ph_only, factory }
    }

    /// `__name__` and `__qualname__` of the generator function upstream runs for this walk.
    fn generator_names(&self) -> (&'static str, &'static str) {
        match self {
            Walk::Related { lst_attr, .. } => match *lst_attr {
                "_sldIdLst" => ("__iter__", "Slides.__iter__"),
                "_sldLayoutIdLst" => ("__iter__", "SlideLayouts.__iter__"),
                _ => ("__iter__", "SlideMasters.__iter__"),
            },
            Walk::Cloneable => (
                "iter_cloneable_placeholders",
                "SlideLayout.iter_cloneable_placeholders",
            ),
            Walk::Members { factory: true, .. } => ("__iter__", "_BaseShapes.__iter__"),
            Walk::Members { factory: false, .. } | Walk::Filtered => {
                ("_iter_member_elms", "_BaseShapes._iter_member_elms")
            }
            Walk::Elements => ("__iter__", "_BaseShapes.__iter__"),
        }
    }
}

#[derive(GcRefs)]
struct Walking {
    inner: Option<Py<PyAny>>,
    /// The shape tree a live walk has not entered yet.
    tree: Option<Py<PyAny>>,
    /// The next shape in a live tree walk, or the current ID in a related walk.
    cursor: Option<Py<PyAny>>,
}

/// The generator's frame: what it walks and how far it has got.
#[derive(GcRefs)]
struct LazyBody {
    owner: Py<PyAny>,
    #[gc(skip)]
    walk: Walk,
    walking: Option<Walking>,
}

/// The iterator upstream makes with a generator function: nothing is read until the first item
/// is asked for, and once an item raises, or the items run out, every later call raises
/// `StopIteration`.
#[kit::pyclass(name = "_LazyIter", module = "rusty_pptx.slide", frozen, weakref)]
pub struct LazyIter {
    core: IterCore,
}

impl LazyIter {
    pub(crate) fn new(owner: &Bound<'_, PyAny>, walk: Walk) -> LazyIter {
        let (name, qualname) = walk.generator_names();
        LazyIter::named(owner, walk, name, qualname)
    }

    /// An iterator for a walk that more than one upstream generator function runs: `name` and
    /// `qualname` are those of the function the caller stands for.
    pub(crate) fn named(
        owner: &Bound<'_, PyAny>,
        walk: Walk,
        name: &'static str,
        qualname: &'static str,
    ) -> LazyIter {
        LazyIter {
            core: IterCore::named(
                LazyBody {
                    owner: owner.clone().unbind(),
                    walk,
                    walking: None,
                },
                name,
                qualname,
            ),
        }
    }
}

impl Body for LazyBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        Ok(self.step(py)?.map(Bound::unbind))
    }
}

impl LazyBody {
    fn start(&self, py: Python<'_>) -> PyResult<Walking> {
        let owner = self.owner.bind(py);
        let mut walking = Walking {
            inner: None,
            tree: None,
            cursor: None,
        };
        match self.walk {
            Walk::Related {
                lst_attr,
                list_name,
                ..
            } => {
                walking.inner = Some(
                    owner
                        .getattr(lst_attr)?
                        .getattr(list_name)?
                        .try_iter()?
                        .into_any()
                        .unbind(),
                );
            }
            Walk::Cloneable => {
                walking.inner = Some(
                    owner
                        .getattr("placeholders")?
                        .try_iter()?
                        .into_any()
                        .unbind(),
                );
            }
            Walk::Elements => {
                walking.inner = Some(
                    owner
                        .call_method0("_iter_member_elms")?
                        .try_iter()?
                        .into_any()
                        .unbind(),
                );
            }
            Walk::Filtered => {
                walking.inner = Some(
                    owner
                        .getattr("_spTree")?
                        .call_method0("iter_shape_elms")?
                        .try_iter()?
                        .into_any()
                        .unbind(),
                );
            }
            Walk::Members { factory, .. } => {
                let sp_tree = if factory {
                    owner.getattr("_spTree")?
                } else {
                    owner.clone()
                };
                if ours(&sp_tree).is_some() {
                    walking.tree = Some(sp_tree.unbind());
                } else {
                    walking.inner = Some(
                        sp_tree
                            .call_method0("iter_shape_elms")?
                            .try_iter()?
                            .into_any()
                            .unbind(),
                    );
                }
            }
        }
        Ok(walking)
    }

    fn step<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        if self.walking.is_none() {
            self.walking = Some(self.start(py)?);
        }
        let owner = self.owner.bind(py).clone();
        match self.walk {
            Walk::Related { rid, relate, .. } => {
                let walking = self.walking.as_mut().expect("started above");
                let inner = walking
                    .inner
                    .as_ref()
                    .expect("related walk has an iterator")
                    .bind(py);
                let mut iterator = inner.cast::<PyIterator>()?.clone();
                let Some(item) = iterator.next().transpose()? else {
                    return Ok(None);
                };
                let current = walking.cursor.insert(item.unbind()).bind(py);
                call_related(&owner, current, relate, rid.0).map(Some)
            }
            Walk::Members { ph_only, factory } => {
                let inner = self
                    .walking
                    .as_ref()
                    .and_then(|w| w.inner.as_ref().map(|i| i.clone_ref(py)));
                let factory_kind = match factory {
                    true => crate::shapetree::stock_collection(&owner)?,
                    false => None,
                };
                let (element, class) = match inner {
                    Some(inner) => match inner.bind(py).call_method0("__next__") {
                        Ok(e) => (e, None),
                        Err(e) if e.is_instance_of::<PyStopIteration>(py) => return Ok(None),
                        Err(e) => return Err(e),
                    },
                    None => match self.member(py, ph_only, factory_kind)? {
                        Some(found) => found,
                        None => return Ok(None),
                    },
                };
                if !factory {
                    return Ok(Some(element));
                }
                if let Some(class) = class
                    && crate::shapetree::factory_unchanged(&owner)?
                {
                    // The frame upstream's `_shape_factory` takes, which this call stands for.
                    let _factory = Reentry::enter(py)?;
                    let _call = CUnits::enter(py, FACTORY_CALL_UNITS)?;
                    if let Some(made) = crate::shapes::construct_member(class, &element, &owner)? {
                        return Ok(Some(made));
                    }
                }
                owner
                    .call_method1(intern!(py, "_shape_factory"), (element,))
                    .map(Some)
            }
            Walk::Elements | Walk::Filtered => {
                let inner = self
                    .walking
                    .as_ref()
                    .and_then(|w| w.inner.as_ref().map(|i| i.clone_ref(py)));
                let Some(inner) = inner else { return Ok(None) };
                let mut inner = inner.into_bound(py).cast_into::<PyIterator>()?;
                loop {
                    let Some(element) = inner.next().transpose()? else {
                        return Ok(None);
                    };
                    match self.walk {
                        Walk::Elements => {
                            return owner
                                .call_method1(intern!(py, "_shape_factory"), (element,))
                                .map(Some);
                        }
                        _ => {
                            let wanted =
                                owner.call_method1(intern!(py, "_is_member_elm"), (&element,))?;
                            if wanted.is_truthy()? {
                                return Ok(Some(element));
                            }
                        }
                    }
                }
            }
            Walk::Cloneable => {
                let inner = self
                    .walking
                    .as_ref()
                    .and_then(|w| w.inner.as_ref().map(|i| i.clone_ref(py)));
                let Some(inner) = inner else { return Ok(None) };
                loop {
                    let ph = match inner.bind(py).call_method0("__next__") {
                        Ok(ph) => ph,
                        Err(e) if e.is_instance_of::<PyStopIteration>(py) => return Ok(None),
                        Err(e) => return Err(e),
                    };
                    if !is_latent(&ph.getattr("element")?)? {
                        return Ok(Some(ph));
                    }
                }
            }
        }
    }
}

/// C units of the interpreter's counter that calling `_shape_factory` takes and a walk that
/// makes the proxy itself does not.
const FACTORY_CALL_UNITS: usize = 1;

/// A member of a shape tree, with the class its factory makes of it when the walk asked.
type Member<'py> = (Bound<'py, PyAny>, Option<ShapeClass>);

impl LazyBody {
    /// The next member of a native shape tree: one entry of the package lock moves over the
    /// elements that are no members, reads what the factory reads and pins what is to be wrapped,
    /// the member and the element after it, which the walk holds as upstream's `iterchildren`
    /// holds the element it takes next.
    fn member<'py>(
        &mut self,
        py: Python<'py>,
        ph_only: bool,
        factory: Option<ShapeFactory>,
    ) -> PyResult<Option<Member<'py>>> {
        let Some(walking) = self.walking.as_mut() else {
            return Ok(None);
        };
        let (from, entering) = match walking.tree.take() {
            Some(tree) => (tree, true),
            None => match walking.cursor.take() {
                Some(cursor) => (cursor, false),
                None => return Ok(None),
            },
        };
        let from = from.into_bound(py);
        let Some(el) = ours(&from) else {
            return Ok(None);
        };
        let (loc, found) = el.get().read_plain_at(py, move |doc, at| {
            let first = match entering {
                true => core::first_element_child(doc, at)?,
                false => Some(at),
            };
            let Some(first) = first else {
                return Ok(None);
            };
            let Some(step) = core::walk_step(doc, first, ph_only, factory)? else {
                return Ok(None);
            };
            // The member the walk stood on already has its element.
            let member = (entering || step.member != at)
                .then(|| doc.pin_reuse(step.member))
                .transpose()?;
            let next = step.next.map(|n| doc.pin_reuse(n)).transpose()?;
            Ok(Some((member, next, step.class)))
        })?;
        let Some((member, next, class)) = found else {
            return Ok(None);
        };
        let (next_loc, member_loc) = match (&next, &member) {
            (Some(_), Some(_)) => (Some(loc.clone()), Some(loc)),
            (Some(_), None) => (Some(loc), None),
            (None, Some(_)) => (None, Some(loc)),
            (None, None) => (None, None),
        };
        if let (Some((pin, reused)), Some(next_loc)) = (next, next_loc) {
            let next = wrap_from_pin(py, next_loc, pin, reused)?;
            if let Some(walking) = self.walking.as_mut() {
                walking.cursor = Some(next.unbind());
            }
        }
        let member = match (member, member_loc) {
            (None, _) => Some(from),
            (Some((pin, reused)), Some(member_loc)) => {
                Some(wrap_from_pin(py, member_loc, pin, reused)?)
            }
            (Some(_), None) => unreachable!("member_loc is Some when member is Some"),
        };
        Ok(member.map(|m| (m, class)))
    }
}

/// `ph.element.ph_type in (DATE, FOOTER, SLIDE_NUMBER)`: only the type attribute is read.
fn is_latent(element: &Bound<'_, PyAny>) -> PyResult<bool> {
    let py = element.py();
    let latent = ["DATE", "FOOTER", "SLIDE_NUMBER"];
    Ok(match ours(element) {
        Some(el) => {
            let ty = el.get().read(py, core::ph_type)?;
            matches!(&ty, PyVal::Enum { member, .. } if latent.contains(&member.name))
        }
        None => {
            let ty = element.getattr("ph_type")?;
            let members = py
                .import("rusty_pptx.enum.shapes")?
                .getattr("PP_PLACEHOLDER")?;
            for name in latent {
                let member = members.getattr(name)?;
                if member.is(&ty) || member.eq(&ty)? {
                    return Ok(true);
                }
            }
            false
        }
    })
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl LazyIter {}

pub(crate) fn related_iter(
    owner: &Bound<'_, PyAny>,
    lst_attr: &'static str,
    list_name: &'static str,
    rid: fn(&Document, NodeId) -> CoreResult<PyVal>,
    relate: &'static str,
) -> LazyIter {
    LazyIter::new(
        owner,
        Walk::Related {
            lst_attr,
            list_name,
            rid: NativeFn(rid),
            relate,
        },
    )
}

// ----------------------------------------------------------------------------- _BaseSlide

/// Base class for slide objects, including masters, layouts and notes.
#[kit::pyclass(
    name = "_BaseSlide",
    module = "rusty_pptx.slide",
    extends = PartElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct BaseSlide;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide._BaseSlide", gc)]
impl BaseSlide {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(PartElementProxy::blank())
            .add_subclass(BaseSlide)
    }

    /// String representing the internal name of this slide.
    ///
    /// Returns an empty string (`''`) if no name is assigned. Assigning an empty string or |None|
    /// to this property causes any name to be removed.
    #[getter]
    fn name<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        match ours(&element) {
            Some(el) => val_to_py(py, el.get().read(py, core::slide_name)?),
            None => element.getattr("cSld")?.getattr("name"),
        }
    }

    #[setter(name)]
    fn set_name(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let element = element_attr(slf.as_any())?;
        let new_value = if value.is_none() {
            PyString::new(py, "").into_any()
        } else {
            value.clone()
        };
        match ours(&element) {
            Some(el) => {
                let text = validate_string(&new_value)?.to_cow()?.into_owned();
                el.get().write(py, move |doc, n| {
                    core::set_slide_name(doc, n, &PyVal::Str(text))
                })
            }
            None => element.getattr("cSld")?.setattr("name", new_value),
        }
    }
}

/// Base class for master objects such as |SlideMaster| and |NotesMaster|.
#[kit::pyclass(
    name = "_BaseMaster",
    module = "rusty_pptx.slide",
    extends = BaseSlide,
    subclass,
    frozen,
    weakref
)]
pub struct BaseMaster;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide._BaseMaster", gc)]
impl BaseMaster {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(PartElementProxy::blank())
            .add_subclass(BaseSlide)
            .add_subclass(BaseMaster)
    }
}

/// Slide object. Provides access to shapes and slide-level properties.
#[kit::pyclass(
    name = "Slide",
    module = "rusty_pptx.slide",
    extends = BaseSlide,
    subclass,
    frozen,
    weakref
)]
pub struct Slide;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide.Slide", gc)]
impl Slide {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(PartElementProxy::blank())
            .add_subclass(BaseSlide)
            .add_subclass(Slide)
    }

    /// |True| if this slide inherits the slide master background.
    #[getter]
    fn follow_master_background(slf: &Bound<'_, Self>) -> PyResult<bool> {
        crate::dml::slide_follow_master_background_of(slf.as_any())
    }

    /// Integer value that uniquely identifies this slide within this presentation.
    ///
    /// The slide id does not change if the position of this slide in the slide sequence is changed
    /// by adding, rearranging, or deleting slides.
    #[getter]
    fn slide_id<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("part")?.getattr("slide_id")
    }

    /// |SlideLayout| object this slide inherits appearance from.
    #[getter]
    fn slide_layout<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("part")?.getattr("slide_layout")
    }

    /// `True` if this slide has a notes slide, `False` otherwise.
    ///
    /// A notes slide is created by :attr:`.notes_slide` when one doesn't exist; use this property
    /// to test for a notes slide without the possible side effect of creating one.
    #[getter]
    fn has_notes_slide<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("part")?.getattr("has_notes_slide")
    }

    /// The |NotesSlide| instance for this slide.
    ///
    /// If the slide does not have a notes slide, one is created. The same single instance is
    /// returned on each call.
    #[getter]
    fn notes_slide<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("part")?.getattr("notes_slide")
    }
}

/// Slide layout object.
///
/// Provides access to placeholders, regular shapes, and slide layout-level properties.
#[kit::pyclass(
    name = "SlideLayout",
    module = "rusty_pptx.slide",
    extends = BaseSlide,
    subclass,
    frozen,
    weakref
)]
pub struct SlideLayout;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide.SlideLayout", gc)]
impl SlideLayout {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(PartElementProxy::blank())
            .add_subclass(BaseSlide)
            .add_subclass(SlideLayout)
    }

    /// Generate layout-placeholders on this slide-layout that should be cloned to a new slide.
    ///
    /// Used when creating a new slide from this slide-layout.
    fn iter_cloneable_placeholders(slf: &Bound<'_, Self>) -> LazyIter {
        LazyIter::new(slf.as_any(), Walk::Cloneable)
    }

    /// Slide master from which this slide-layout inherits properties.
    #[getter]
    fn slide_master<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("part")?.getattr("slide_master")
    }

    /// Tuple of slide objects based on this slide layout.
    #[getter]
    fn used_by_slides<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let slides = slf
            .getattr("part")?
            .getattr("package")?
            .getattr("presentation_part")?
            .getattr("presentation")?
            .getattr("slides")?;
        let mut used = Vec::new();
        for s in slides.try_iter()? {
            let s = s?;
            if s.getattr("slide_layout")?.eq(slf)? {
                used.push(s);
            }
        }
        PyTuple::new(py, used)
    }
}

/// Slide master object.
///
/// Provides access to slide layouts. Access to placeholders, regular shapes, and slide master-level
/// properties is inherited from |_BaseMaster|.
#[kit::pyclass(
    name = "SlideMaster",
    module = "rusty_pptx.slide",
    extends = BaseMaster,
    subclass,
    frozen,
    weakref
)]
pub struct SlideMaster;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide.SlideMaster", gc)]
impl SlideMaster {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(PartElementProxy::blank())
            .add_subclass(BaseSlide)
            .add_subclass(BaseMaster)
            .add_subclass(SlideMaster)
    }
}

/// |SlideLayouts| object providing access to this slide-master's layouts.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.slide.SlideMaster.slide_layouts")]
fn master_slide_layouts<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    let lst = match ours(&element) {
        Some(el) => {
            let node = el.get().write(py, |doc, n| {
                ct_slide_master::get_or_add_sldLayoutIdLst(doc, n)
            })?;
            wrap(py, &el.get().loc(), node)?
        }
        None => element.call_method0("get_or_add_sldLayoutIdLst")?,
    };
    py.get_type::<SlideLayouts>().call1((lst, slf))
}

// ----------------------------------------------------------------------------- collections

#[doc = "Sequence of slides belonging to an instance of |Presentation|."]
#[kit::pyclass(
    name = "Slides",
    module = "rusty_pptx.slide",
    extends = ParentedElementProxy,
    subclass,
    frozen,
    weakref,
    sequence
)]
pub struct Slides;

#[doc = "Sequence of slide layouts belonging to a slide-master."]
#[kit::pyclass(
    name = "SlideLayouts",
    module = "rusty_pptx.slide",
    extends = ParentedElementProxy,
    subclass,
    frozen,
    weakref,
    sequence
)]
pub struct SlideLayouts;

#[doc = "Sequence of |SlideMaster| objects belonging to a presentation."]
#[kit::pyclass(
    name = "SlideMasters",
    module = "rusty_pptx.slide",
    extends = ParentedElementProxy,
    subclass,
    frozen,
    weakref,
    sequence
)]
pub struct SlideMasters;

fn collection_init(
    slf: &Bound<'_, PyAny>,
    bound: Vec<Bound<'_, PyAny>>,
    lst_attr: &str,
) -> PyResult<()> {
    let [element, parent] = bound
        .try_into()
        .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
    slf.setattr("_element", &element)?;
    slf.setattr("_parent", parent)?;
    slf.setattr(lst_attr, element)
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide.Slides", gc)]
impl Slides {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(ParentedElementProxy::blank())
            .add_subclass(Slides)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        collection_init(
            slf.as_any(),
            kit::bind!("pptx.slide.Slides.__init__", args, kwargs)?,
            "_sldIdLst",
        )
    }

    /// Provide indexed access, (e.g. 'slides[0]').
    #[pyo3(signature = (*args, **kwargs))]
    fn __getitem__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [idx] = kit::bind!("pptx.slide.Slides.__getitem__", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let idx = &idx;
        let item = related_id_element(
            slf.as_any(),
            "_sldIdLst",
            "sldId_lst",
            idx,
            "slide index out of range",
            ct_slide_id_list::sldId_lst,
        )?;
        call_related(slf.as_any(), &item, "related_slide", ct_slide_id::rId)
    }

    /// Support iteration, e.g. `for slide in slides:`.
    fn __iter__(slf: &Bound<'_, Self>) -> PyResult<LazyIter> {
        Ok(related_iter(
            slf.as_any(),
            "_sldIdLst",
            "sldId_lst",
            ct_slide_id::rId,
            "related_slide",
        ))
    }

    /// Support len() built-in function, e.g. `len(slides) == 4`.
    #[replaces(1)]
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        child_count(slf.as_any(), "_sldIdLst")
    }

    /// Return a newly added slide that inherits layout from `slide_layout`.
    #[pyo3(signature = (*args, **kwargs))]
    fn add_slide<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let [slide_layout] = kit::bind!("pptx.slide.Slides.add_slide", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let slide_layout = &slide_layout;
        let added = slf
            .getattr("part")?
            .call_method1("add_slide", (slide_layout,))?;
        let (r_id, slide) = crate::kit::args::unpack2(&added)?;
        slide
            .getattr("shapes")?
            .call_method1("clone_layout_placeholders", (slide_layout,))?;
        let lst = slf.getattr("_sldIdLst")?;
        match ours(&lst) {
            Some(el) => {
                crate::oxml_hand::add_sld_id(&el, &PyTuple::new(py, [r_id])?, None)?;
            }
            None => {
                lst.call_method1("add_sldId", (r_id,))?;
            }
        }
        Ok(slide)
    }

    /// Return the slide identified by int `slide_id` in this presentation.
    ///
    /// Returns `default` if not found.
    #[pyo3(signature = (*args, **kwargs))]
    fn get<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let given = kit::bind!("pptx.slide.Slides.get", args, kwargs)?;
        let [Some(slide_id), default] = &given[..] else {
            return Err(wrong_count());
        };
        let slide = slf
            .getattr("part")?
            .call_method1("get_slide", (slide_id,))?;
        if slide.is_none() {
            return Ok(default
                .as_ref()
                .map_or_else(|| py.None(), |d| d.clone().unbind()));
        }
        Ok(slide.unbind())
    }

    /// Map `slide` to its zero-based position in this slide sequence.
    ///
    /// Raises |ValueError| on *slide* not present.
    #[pyo3(signature = (*args, **kwargs))]
    fn index<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<usize> {
        let py = slf.py();
        let [slide] = kit::bind!("pptx.slide.Slides.index", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        for (idx, this_slide) in slf.try_iter()?.enumerate() {
            if this_slide?.eq(&slide)? {
                return Ok(idx);
            }
        }
        let msg = percent_format(py, "%s is not in slide collection", &slide)?;
        Err(PyValueError::new_err((msg.unbind(),)))
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide.SlideLayouts", gc)]
impl SlideLayouts {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(ParentedElementProxy::blank())
            .add_subclass(SlideLayouts)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        collection_init(
            slf.as_any(),
            kit::bind!("pptx.slide.SlideLayouts.__init__", args, kwargs)?,
            "_sldLayoutIdLst",
        )
    }

    /// Provides indexed access, e.g. `slide_layouts[2]`.
    #[pyo3(signature = (*args, **kwargs))]
    fn __getitem__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [idx] = kit::bind!("pptx.slide.SlideLayouts.__getitem__", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let idx = &idx;
        let item = related_id_element(
            slf.as_any(),
            "_sldLayoutIdLst",
            "sldLayoutId_lst",
            idx,
            "slide layout index out of range",
            ct_slide_layout_id_list::sldLayoutId_lst,
        )?;
        call_related(
            slf.as_any(),
            &item,
            "related_slide_layout",
            ct_slide_layout_id_list_entry::rId,
        )
    }

    /// Generate each |SlideLayout| in the collection, in sequence.
    fn __iter__(slf: &Bound<'_, Self>) -> PyResult<LazyIter> {
        Ok(related_iter(
            slf.as_any(),
            "_sldLayoutIdLst",
            "sldLayoutId_lst",
            ct_slide_layout_id_list_entry::rId,
            "related_slide_layout",
        ))
    }

    /// Support len() built-in function, e.g. `len(slides) == 4`.
    #[replaces(1)]
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        child_count(slf.as_any(), "_sldLayoutIdLst")
    }

    /// Return SlideLayout object having `name`, or `default` if not found.
    #[pyo3(signature = (*args, **kwargs))]
    fn get_by_name<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let given = kit::bind!("pptx.slide.SlideLayouts.get_by_name", args, kwargs)?;
        let [Some(name), default] = &given[..] else {
            return Err(wrong_count());
        };
        for slide_layout in slf.try_iter()? {
            let slide_layout = slide_layout?;
            if slide_layout.getattr("name")?.eq(name)? {
                return Ok(slide_layout.unbind());
            }
        }
        Ok(default
            .as_ref()
            .map_or_else(|| py.None(), |d| d.clone().unbind()))
    }

    /// Return zero-based index of `slide_layout` in this collection.
    ///
    /// Raises `ValueError` if `slide_layout` is not present in this collection.
    fn index(slf: &Bound<'_, Self>, slide_layout: &Bound<'_, PyAny>) -> PyResult<usize> {
        for (idx, this_layout) in slf.try_iter()?.enumerate() {
            if slide_layout.eq(this_layout?)? {
                return Ok(idx);
            }
        }
        Err(PyValueError::new_err(
            "layout not in this SlideLayouts collection",
        ))
    }

    /// Remove `slide_layout` from the collection.
    ///
    /// Raises ValueError when `slide_layout` is in use; a slide layout which is the basis for one
    /// or more slides cannot be removed.
    fn remove(slf: &Bound<'_, Self>, slide_layout: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        if slide_layout.getattr("used_by_slides")?.is_truthy()? {
            return Err(PyValueError::new_err(
                "cannot remove slide-layout in use by one or more slides",
            ));
        }
        let target_idx = slf.call_method1("index", (slide_layout,))?;
        let lst = slf.getattr("_sldLayoutIdLst")?;
        let target = match ours(&lst) {
            Some(el) => {
                let found = el.get().read(py, |doc, n| {
                    ct_slide_layout_id_list::sldLayoutId_lst(doc, n)
                })?;
                let loc = el.get().loc();
                wrap_list(py, &loc, found)?
                    .into_any()
                    .get_item(&target_idx)?
            }
            None => lst.getattr("sldLayoutId_lst")?.get_item(&target_idx)?,
        };
        slf.getattr("_sldLayoutIdLst")?
            .call_method1("remove", (&target,))?;
        let drop_rel = slide_layout
            .getattr("slide_master")?
            .getattr("part")?
            .getattr("drop_rel")?;
        drop_rel.call1((rid_of(&target, ct_slide_layout_id_list_entry::rId)?,))?;
        Ok(())
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide.SlideMasters", gc)]
impl SlideMasters {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank())
            .add_subclass(ParentedElementProxy::blank())
            .add_subclass(SlideMasters)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        collection_init(
            slf.as_any(),
            kit::bind!("pptx.slide.SlideMasters.__init__", args, kwargs)?,
            "_sldMasterIdLst",
        )
    }

    /// Provides indexed access, e.g. `slide_masters[2]`.
    #[pyo3(signature = (*args, **kwargs))]
    fn __getitem__<'py>(
        slf: &Bound<'py, Self>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let [idx] = kit::bind!("pptx.slide.SlideMasters.__getitem__", args, kwargs)?
            .try_into()
            .map_err(|_| PyTypeError::new_err("argument binding returned the wrong count"))?;
        let idx = &idx;
        let item = related_id_element(
            slf.as_any(),
            "_sldMasterIdLst",
            "sldMasterId_lst",
            idx,
            "slide master index out of range",
            ct_slide_master_id_list::sldMasterId_lst,
        )?;
        call_related(
            slf.as_any(),
            &item,
            "related_slide_master",
            ct_slide_master_id_list_entry::rId,
        )
    }

    /// Generate each |SlideMaster| instance in the collection, in sequence.
    fn __iter__(slf: &Bound<'_, Self>) -> PyResult<LazyIter> {
        Ok(related_iter(
            slf.as_any(),
            "_sldMasterIdLst",
            "sldMasterId_lst",
            ct_slide_master_id_list_entry::rId,
            "related_slide_master",
        ))
    }

    /// Support len() built-in function, e.g. `len(slide_masters) == 4`.
    #[replaces(1)]
    fn __len__(slf: &Bound<'_, Self>) -> PyResult<usize> {
        child_count(slf.as_any(), "_sldMasterIdLst")
    }
}

// ----------------------------------------------------------------------------- Presentation

/// |SlideMasters| collection of slide-masters belonging to this presentation.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.presentation.Presentation.slide_masters")]
fn presentation_slide_masters<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    let lst = match ours(&element) {
        Some(el) => {
            let node = el.get().write(py, |doc, n| {
                ct_presentation::get_or_add_sldMasterIdLst(doc, n)
            })?;
            wrap(py, &el.get().loc(), node)?
        }
        None => element.call_method0("get_or_add_sldMasterIdLst")?,
    };
    py.get_type::<SlideMasters>().call1((lst, slf))
}

/// |Slides| object containing the slides in this presentation.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.presentation.Presentation.slides")]
fn presentation_slides<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = element_attr(slf)?;
    let lst = match ours(&element) {
        Some(el) => {
            let node = el.get().write(py, ct_presentation::get_or_add_sldIdLst)?;
            wrap(py, &el.get().loc(), node)?
        }
        None => element.call_method0("get_or_add_sldIdLst")?,
    };
    let mut r_ids = Vec::new();
    for sld_id in lst.try_iter()? {
        r_ids.push(sld_id?.getattr("rId")?);
    }
    slf.getattr("part")?
        .call_method1("rename_slide_parts", (PyList::new(py, r_ids)?,))?;
    py.get_type::<Slides>().call1((lst, slf))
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
        BaseSlide,
        BaseMaster,
        Slide,
        SlideLayout,
        SlideMaster,
        Slides,
        SlideLayouts,
        SlideMasters,
    );
    kit::register::<LazyIter>(m)?;
    kit::register_function_as(m, "_master_slide_layouts", master_slide_layouts_kit)?;
    kit::register_function_as(
        m,
        "_presentation_slide_masters",
        presentation_slide_masters_kit,
    )?;
    kit::register_function_as(m, "_presentation_slides", presentation_slides_kit)?;
    Ok(())
}
