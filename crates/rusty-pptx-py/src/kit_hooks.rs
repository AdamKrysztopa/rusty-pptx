//! Test hooks of the binding kit, compiled only with `--features test-hooks`: a generator over a
//! Python callable, a class whose fields hold Python objects behind each kind of field the walk
//! knows, a recursion-charged walk over nested lists, and the table of classes the kit added.

use parking_lot::Mutex;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::pyclass::CompareOp;
use pyo3::types::{PyDict, PyIterator, PyList, PyString, PyTuple, PyType};

use crate::kit::iter::{Body, Held, Hold, IterCore};
use crate::kit::recursion::{FrameStack, Hops};
use crate::kit::{self, GcRefs};
use crate::shapes::Shape;

#[derive(GcRefs)]
struct CallbackBody {
    step: Py<PyAny>,
    sentinel: Py<PyAny>,
}

impl Body for CallbackBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let value = self.step.bind(py).call0()?;
        if value.is(self.sentinel.bind(py)) {
            Ok(None)
        } else {
            Ok(Some(value.unbind()))
        }
    }
}

#[kit::pyclass(name = "_KitGenerator", module = "rusty_pptx._native", frozen, weakref)]
pub struct KitGenerator {
    core: IterCore,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl KitGenerator {}

/// `def gen(step, sentinel): while (v := step()) is not sentinel: yield v`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_iter(step: Py<PyAny>, sentinel: Py<PyAny>) -> KitGenerator {
    KitGenerator {
        core: IterCore::new(CallbackBody { step, sentinel }),
    }
}

/// `_kit_iter` of a generator that has the names of upstream's generator function.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_named_iter(
    step: Py<PyAny>,
    sentinel: Py<PyAny>,
    name: &str,
    qualname: &str,
) -> KitGenerator {
    KitGenerator {
        core: IterCore::named(CallbackBody { step, sentinel }, name, qualname),
    }
}

/// `def level(n, inner): for x in inner: hook(); yield (n, x)`, over a chain of levels held by one
/// native walk: the levels outside the one whose code runs are executing, the ones inside are
/// suspended, and each held level is one virtual frame.
#[derive(GcRefs)]
struct MapBody {
    source: kit::gc::Link<PyAny>,
    level: usize,
    hook: Option<Py<PyAny>>,
}

impl MapBody {
    fn apply(&self, py: Python<'_>, item: Py<PyAny>, position: usize) -> PyResult<Py<PyAny>> {
        if let Some(hook) = &self.hook {
            kit::recursion::with_extra(position, || hook.bind(py).call0())?;
        }
        Ok(PyTuple::new(
            py,
            [
                self.level.into_pyobject(py)?.into_any(),
                item.into_bound(py),
            ],
        )?
        .into_any()
        .unbind())
    }
}

impl Body for MapBody {
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let mut scope = kit::recursion::RecursionScope::new(py)?;
        scope.enter(1)?;
        let mut held: Vec<(Held<MapBody>, usize)> = Vec::new();
        let mut cursor = self.source.clone_ref(py);
        let mut exhausted = false;
        loop {
            let next = match cursor.bind(py).cast::<KitMap>() {
                Ok(inner) => match inner.get().core.hold::<MapBody>() {
                    Ok(mut level) => {
                        let position = held.len() + 2;
                        scope.enter(position)?;
                        let next = level.body_mut().source.clone_ref(py);
                        held.push((level, position));
                        next
                    }
                    Err(Hold::Busy) => {
                        return Err(pyo3::exceptions::PyValueError::new_err(
                            "generator already executing",
                        ));
                    }
                    Err(Hold::Finished) => {
                        exhausted = true;
                        break;
                    }
                    Err(Hold::Other) => break,
                },
                Err(_) => break,
            };
            cursor = next;
        }
        let mut pending: Option<Py<PyAny>> = if exhausted {
            None
        } else {
            let mut source = cursor.bind(py).clone().cast_into::<PyIterator>()?;
            source.next().transpose()?.map(Bound::unbind)
        };
        while let Some((mut level, position)) = held.pop() {
            match pending.take() {
                None => level.finish(),
                Some(item) => match level.body_mut().apply(py, item, position) {
                    Ok(out) => {
                        level.suspend();
                        pending = Some(out);
                    }
                    Err(error) => {
                        level.finish();
                        return Err(error);
                    }
                },
            }
        }
        pending.map(|item| self.apply(py, item, 1)).transpose()
    }
}

#[kit::pyclass(name = "_KitMap", module = "rusty_pptx._native", frozen, weakref)]
pub struct KitMap {
    core: IterCore,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc, generator)]
impl KitMap {}

/// A level of the chain: `_kit_map(inner, n, hook)` is `level(n, inner)` with `hook` called after each item.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
#[pyo3(signature = (source, level, hook=None))]
fn _kit_map(source: &Bound<'_, PyAny>, level: usize, hook: Option<Py<PyAny>>) -> PyResult<KitMap> {
    Ok(KitMap {
        core: IterCore::new(MapBody {
            source: kit::gc::Link::new(source.try_iter()?.into_any().unbind()),
            level,
            hook,
        }),
    })
}

/// What `kit::bind!` makes of a private classmethod row (`NotesMasterPart._new_theme_part(package)`,
/// which has no `cls` in the ledger): the number of arguments it bound.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
#[pyo3(signature = (*args, **kwargs))]
fn _kit_bind_private_classmethod(
    args: &Bound<'_, pyo3::types::PyTuple>,
    kwargs: Option<&Bound<'_, pyo3::types::PyDict>>,
) -> PyResult<usize> {
    let [package] = kit::bind!(
        "pptx.parts.slide.NotesMasterPart._new_theme_part",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| pyo3::exceptions::PyRuntimeError::new_err("the binder gave another count"))?;
    let _ = package;
    Ok(1)
}

/// What `kit::bind!` makes of a classmethod row with defaults (`CT_Table.new_tbl(rows, cols, width,
/// height, tableStyleId=None)`): the argument each parameter got, `None` for one not given.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
#[pyo3(signature = (*args, **kwargs))]
fn _kit_bind_classmethod_defaults(
    args: &Bound<'_, pyo3::types::PyTuple>,
    kwargs: Option<&Bound<'_, pyo3::types::PyDict>>,
) -> PyResult<Vec<Option<Py<PyAny>>>> {
    Ok(
        kit::bind!("pptx.oxml.table.CT_Table.new_tbl", args, kwargs)?
            .into_iter()
            .map(|given| given.map(Bound::unbind))
            .collect(),
    )
}

#[derive(GcRefs)]
struct PanicBody;

impl Body for PanicBody {
    fn resume(&mut self, _py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        panic!("planted panic in a body")
    }
}

/// A generator whose body panics: the generator is finished, not left executing.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_panic_iter() -> KitGenerator {
    KitGenerator {
        core: IterCore::new(PanicBody),
    }
}

#[derive(Default, GcRefs)]
struct Nested {
    left: Option<Py<PyAny>>,
    pairs: Vec<(Py<PyAny>, u8)>,
}

/// The shape of text.rs's `State`: a node and its pin until Python asks for the element, then the
/// element. Both core types are `NoRefs`; the enum is walked by the derive.
#[derive(Default, GcRefs)]
#[allow(dead_code)]
enum KitState {
    #[default]
    Empty,
    Native(
        #[gc(skip)] crate::kit::gc::StoredId,
        #[gc(skip)] Option<rusty_pptx_core::xml::PinGuard>,
    ),
    Py(Py<PyAny>),
}

#[kit::pyclass(name = "_KitHolder", module = "rusty_pptx._native", frozen, weakref)]
pub struct KitHolder {
    plain: Py<PyAny>,
    shared: Mutex<Option<Py<PyAny>>>,
    many: Mutex<Vec<Py<PyAny>>>,
    nested: Mutex<Nested>,
    parent: Mutex<Option<kit::gc::Link<PyAny>>>,
    state: Mutex<KitState>,
    #[gc(skip)]
    label: String,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl KitHolder {
    #[new]
    fn new(plain: Py<PyAny>, label: String) -> Self {
        KitHolder {
            plain,
            shared: Mutex::new(None),
            many: Mutex::new(Vec::new()),
            nested: Mutex::new(Nested::default()),
            parent: Mutex::new(None),
            state: Mutex::new(KitState::Empty),
            label,
        }
    }

    fn set_shared(&self, value: Py<PyAny>) {
        let old = self.shared.lock().replace(value);
        drop(old);
    }

    fn push_many(&self, value: Py<PyAny>) {
        self.many.lock().push(value);
    }

    fn set_left(&self, value: Py<PyAny>) {
        let old = self.nested.lock().left.replace(value);
        drop(old);
    }

    fn push_pair(&self, value: Py<PyAny>, n: u8) {
        self.nested.lock().pairs.push((value, n));
    }

    fn set_state(&self, value: Py<PyAny>) {
        let old = std::mem::replace(&mut *self.state.lock(), KitState::Py(value));
        drop(old);
    }

    fn set_parent(&self, value: Py<PyAny>) {
        let old = self.parent.lock().replace(kit::gc::Link::new(value));
        drop(old);
    }

    /// Holds the lock of `many` for `seconds` with the GIL released.
    fn hold_many(&self, py: Python<'_>, seconds: f64) {
        let guard = self.many.lock();
        py.detach(|| std::thread::sleep(std::time::Duration::from_secs_f64(seconds)));
        drop(guard);
    }

    /// What `__clear__` does, on demand.
    fn clear_now(&self) {
        let mut dropped = kit::gc::Dropped::default();
        <Self as kit::gc::Refs>::clear(self, &mut dropped);
        drop(dropped);
    }

    fn held(&self, py: Python<'_>) -> (Py<PyAny>, bool, usize, usize, String) {
        (
            self.plain.clone_ref(py),
            self.shared.lock().is_some(),
            self.many.lock().len(),
            self.nested.lock().pairs.len(),
            self.label.clone(),
        )
    }
}

#[derive(Default, GcRefs)]
struct ArcState {
    items: Mutex<Vec<Py<PyAny>>>,
}

/// A class whose state sits behind an `Arc` that another instance can share.
#[kit::pyclass(name = "_KitArc", module = "rusty_pptx._native", frozen, weakref)]
pub struct KitArc {
    state: std::sync::Arc<ArcState>,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl KitArc {
    #[new]
    #[pyo3(signature = (other))]
    fn new(other: Option<&Bound<'_, KitArc>>) -> Self {
        KitArc {
            state: match other {
                Some(other) => other.get().state.clone(),
                None => std::sync::Arc::new(ArcState::default()),
            },
        }
    }

    fn push(&self, value: Py<PyAny>) {
        self.state.items.lock().push(value);
    }
}

/// A native class whose `__init__` does what `KitFreeform`'s does: the depth a mixin forwarder is
/// compared with.
#[kit::pyclass(
    name = "_KitNativeFreeform",
    module = "rusty_pptx._native",
    subclass,
    dict,
    weakref
)]
pub struct KitNativeFreeform;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.freeform.FreeformBuilder", gc)]
impl KitNativeFreeform {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn new(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        KitNativeFreeform
    }

    fn __init__(
        slf: &Bound<'_, Self>,
        shapes: &Bound<'_, PyAny>,
        start_x: &Bound<'_, PyAny>,
        start_y: &Bound<'_, PyAny>,
        x_scale: &Bound<'_, PyAny>,
        y_scale: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        slf.setattr("_shapes", shapes)?;
        slf.setattr("_start_x", start_x)?;
        slf.setattr("_start_y", start_y)?;
        slf.setattr("_x_scale", x_scale)?;
        slf.setattr("_y_scale", y_scale)?;
        slf.setattr("_items", PyList::empty(slf.py()))
    }
}

/// A mixin of properties and functions, with the members and the order of python-pptx's
/// `_InheritsDimensions`; its bodies keep their state in `self._probe`.
pub struct KitInheritsDimensions;

///
/// Mixin class that provides inherited dimension behavior.
///
#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder._InheritsDimensions",
    export = "_KitInheritsDimensions"
)]
impl KitInheritsDimensions {
    #[getter]
    fn height(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        probe_get(slf, "height")
    }

    #[setter]
    fn set_height(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        probe_set(slf, "height", value)
    }

    #[getter]
    fn left(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        probe_get(slf, "left")
    }

    #[setter]
    fn set_left(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        probe_set(slf, "left", value)
    }

    #[getter]
    fn shape_type(slf: &Bound<'_, PyAny>) -> Py<PyAny> {
        "shape".into_pyobject(slf.py()).unwrap().into_any().unbind()
    }

    #[getter]
    fn top(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        probe_get(slf, "top")
    }

    #[setter]
    fn set_top(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        probe_set(slf, "top", value)
    }

    #[getter]
    fn width(slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        probe_get(slf, "width")
    }

    #[setter]
    fn set_width(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        probe_set(slf, "width", value)
    }

    #[getter]
    fn _base_placeholder(_slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        Err(pyo3::exceptions::PyNotImplementedError::new_err("planted"))
    }

    fn _effective_value<'py>(
        slf: &Bound<'py, PyAny>,
        attr_name: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyTuple::new(slf.py(), [slf, attr_name])?.into_any())
    }

    fn _inherited_value<'py>(
        slf: &Bound<'py, PyAny>,
        attr_name: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let tag = PyString::new(py, "inherited");
        Ok(PyTuple::new(py, [slf, tag.as_any(), attr_name])?.into_any())
    }
}

/// A class with two native-layout bases, as python-pptx's `_BaseSlidePlaceholder`: the mixin
/// above and the native `BaseShape`, with members of its own.
pub struct KitTwoBases;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder._BaseSlidePlaceholder",
    bases = [KitInheritsDimensions, crate::shapes::BaseShape],
    export = "_KitTwoBases"
)]
impl KitTwoBases {
    #[getter]
    fn is_placeholder(_slf: &Bound<'_, PyAny>) -> bool {
        true
    }

    #[getter]
    fn shape_type(slf: &Bound<'_, PyAny>) -> Py<PyAny> {
        PyString::new(slf.py(), "own").into_any().unbind()
    }

    fn _replace_placeholder_with<'py>(
        slf: &Bound<'py, PyAny>,
        element: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyTuple::new(slf.py(), [slf, element])?.into_any())
    }
}

/// Plain functions installed on the existing `_KitHolder`, with the rows of `SlidePlaceholders`.
pub struct KitInstall;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.shapes.shapetree.SlidePlaceholders", onto = KitHolder)]
impl KitInstall {
    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        idx: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyTuple::new(slf.py(), [PyString::new(slf.py(), "item").as_any(), idx])?.into_any())
    }

    fn __iter__<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        py.import("builtins")?
            .getattr("iter")?
            .call1((PyList::new(py, ["a", "b"])?,))
    }
}

/// A private classmethod whose row has no `cls`: `CorePropertiesPart._new`.
pub struct KitCoreNew;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.parts.coreprops.CorePropertiesPart", export = "_KitCoreNew")]
impl KitCoreNew {
    #[classmethod]
    fn _new<'py>(
        cls: &Bound<'py, PyAny>,
        package: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyTuple::new(cls.py(), [cls, package])?.into_any())
    }
}

/// A mixin that is never registered, and a class that names it as a base.
pub struct KitLateBase;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.shapes.placeholder.LayoutPlaceholder", export = "_KitLateBase")]
impl KitLateBase {
    #[getter]
    fn _base_placeholder(_slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        Err(pyo3::exceptions::PyNotImplementedError::new_err("late"))
    }
}

pub struct KitNeedsLate;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.placeholder.NotesSlidePlaceholder",
    bases = [KitLateBase],
    export = "_KitNeedsLate"
)]
impl KitNeedsLate {
    #[getter]
    fn _base_placeholder(_slf: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        Err(pyo3::exceptions::PyNotImplementedError::new_err("needs"))
    }
}

/// `_GradientStops` of python-pptx: a mixin over `__len__` alone, whose repr is `object`'s.
pub struct KitStops;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.dml.fill._GradientStops", export = "_KitStops", repr = object)]
impl KitStops {
    #[replaces(1)]
    fn __len__(slf: &Bound<'_, PyAny>) -> PyResult<usize> {
        slf.getattr("_gsLst")?.len()
    }
}

/// The getter of a `lazyproperty` upstream writes: a kit function over a row whose receiver is `self`.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.shapes.freeform.FreeformBuilder._drawing_operations")]
fn _kit_drawing_operations<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_probe")
}

/// `_kit_drawing_operations` without the row: the native function a registered getter forwards to,
/// with the guard of a direct entry. The depth a registered getter is compared with.
#[guard_macros::guarded]
#[kit::pyfunction]
fn _kit_drawing_operations_direct<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_probe")
}

/// The function object the kit hands out for the marker of a row with a `self` receiver.
#[guard_macros::guarded]
#[kit::pyfunction]
fn _kit_drawing_operations_object(py: Python<'_>) -> PyResult<Bound<'_, pyo3::types::PyCFunction>> {
    kit::function_object(py, None, _kit_drawing_operations_kit)
}

/// Registers a class before the mixin it names as a base: an error that names the base.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_register_out_of_order(py: Python<'_>) -> PyResult<()> {
    let module = py.import("rusty_pptx._native")?.cast_into::<PyModule>()?;
    kit::register_mixin::<KitNeedsLate>(&module)
}

/// A mixin of what a freeform builder is: a `Sequence` over a list in its dict.
pub struct KitFreeform;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.shapes.freeform.FreeformBuilder",
    py_bases = ["typing.Sequence[builtins.int]"],
    export = "_KitFreeform"
)]
impl KitFreeform {
    fn __init__(
        slf: &Bound<'_, PyAny>,
        shapes: &Bound<'_, PyAny>,
        start_x: &Bound<'_, PyAny>,
        start_y: &Bound<'_, PyAny>,
        x_scale: &Bound<'_, PyAny>,
        y_scale: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        slf.setattr("_shapes", shapes)?;
        slf.setattr("_start_x", start_x)?;
        slf.setattr("_start_y", start_y)?;
        slf.setattr("_x_scale", x_scale)?;
        slf.setattr("_y_scale", y_scale)?;
        slf.setattr("_items", PyList::empty(py))
    }

    #[classmethod]
    fn new<'py>(
        cls: &Bound<'py, PyAny>,
        shapes: &Bound<'py, PyAny>,
        start_x: &Bound<'py, PyAny>,
        start_y: &Bound<'py, PyAny>,
        x_scale: &Bound<'py, PyAny>,
        y_scale: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        cls.call1((shapes, start_x, start_y, x_scale, y_scale))
    }

    /// What the native body receives for the defaults: the objects, not their text.
    fn convert_to_shape<'py>(
        slf: &Bound<'py, PyAny>,
        origin_x: &Bound<'py, PyAny>,
        origin_y: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyTuple::new(slf.py(), [origin_x, origin_y])?.into_any())
    }

    fn __len__(slf: &Bound<'_, PyAny>) -> PyResult<usize> {
        slf.getattr("_items")?.len()
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        idx: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_items")?.get_item(idx)
    }

    /// An iterator handed out by a mixin function: a generator class of the kit.
    fn __iter__(slf: &Bound<'_, PyAny>) -> PyResult<Py<KitGenerator>> {
        let py = slf.py();
        let items = slf.getattr("_items")?;
        let sentinel = py.import("builtins")?.getattr("object")?.call0()?;
        let next = py.import("builtins")?.getattr("next")?;
        let step = py.import("functools")?.getattr("partial")?.call1((
            next,
            items.try_iter()?,
            &sentinel,
        ))?;
        Ok(kit::new(
            py,
            KitGenerator {
                core: IterCore::new(CallbackBody {
                    step: step.unbind(),
                    sentinel: sentinel.unbind(),
                }),
            },
        )?
        .unbind())
    }
}

fn probe_get(slf: &Bound<'_, PyAny>, key: &str) -> PyResult<Py<PyAny>> {
    Ok(slf.getattr("_probe")?.get_item(key)?.unbind())
}

fn probe_set(slf: &Bound<'_, PyAny>, key: &str, value: &Bound<'_, PyAny>) -> PyResult<()> {
    slf.getattr("_probe")?.set_item(key, value)
}

/// The depth of nested lists, by an explicit stack charged against the interpreter's recursion
/// accounting one level per list: `def depth(x): d = 0; for c in x: if list: d = max(d, depth(c));
/// return d + 1`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_depth(py: Python<'_>, root: &Bound<'_, PyList>) -> PyResult<usize> {
    let mut stack: FrameStack<(Py<PyList>, usize, usize)> = FrameStack::new(py)?;
    stack.push((root.clone().unbind(), 0, 0))?;
    let mut result = 0;
    while let Some(top) = stack.last_mut() {
        let list = top.0.bind(py).clone();
        if top.1 < list.len() {
            let child = list.get_item(top.1)?;
            top.1 += 1;
            if let Ok(inner) = child.cast::<PyList>() {
                stack.push((inner.clone().unbind(), 0, 0))?;
            }
        } else if let Some((_, _, below)) = stack.pop() {
            let depth = below + 1;
            match stack.last_mut() {
                Some(parent) => parent.2 = parent.2.max(depth),
                None => result = depth,
            }
        }
    }
    Ok(result)
}

/// A native object that stands for a Python frame upstream and forwards each operation to the object
/// it was given, which user Python can make another `_KitReenter`, or a subclass answering through
/// `super()`: the cycle `kit::recursion::Reentry` has to bound.
/// A native level that spends stack like an accessor with big locals does: 1.5 KiB the
/// interpreter's recursion counter knows nothing about.
#[inline(never)]
fn fat<R>(f: impl FnOnce() -> R) -> R {
    let mut pad = [0u8; 1536];
    std::hint::black_box(&mut pad);
    let out = f();
    std::hint::black_box(&mut pad);
    out
}

/// Native members of a ledger class: `crop_left` (a read-write property whose setter names its
/// parameter `value`), `ln` (read-only) and the method `get_or_add_ln`; their bodies keep their
/// state in `target._probe`.
#[kit::pyclass(
    name = "_KitPictureish",
    module = "rusty_pptx._native",
    frozen,
    weakref
)]
pub struct KitPictureish {
    target: Py<PyAny>,
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.picture._BasePicture", gc)]
impl KitPictureish {
    #[new]
    fn new(target: Py<PyAny>) -> Self {
        KitPictureish { target }
    }

    #[getter]
    fn crop_left(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self
            .target
            .bind(py)
            .getattr(intern!(py, "_probe"))?
            .unbind())
    }

    #[setter]
    fn set_crop_left(&self, py: Python<'_>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        self.target.bind(py).setattr(intern!(py, "_probe"), value)
    }

    #[getter]
    fn ln(&self, py: Python<'_>) -> Py<PyAny> {
        PyString::new(py, "ln").into_any().unbind()
    }

    fn get_or_add_ln(&self, py: Python<'_>) -> Py<PyAny> {
        PyString::new(py, "added").into_any().unbind()
    }
}

/// A read-write property whose setter parameter is `member`, not `value`.
#[kit::pyclass(name = "_KitAuto", module = "rusty_pptx._native", frozen, weakref)]
pub struct KitAuto {
    cell: Mutex<Option<Py<PyAny>>>,
}

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.shapes.picture.Picture", gc)]
impl KitAuto {
    #[new]
    fn new() -> Self {
        KitAuto {
            cell: Mutex::new(None),
        }
    }

    #[getter]
    fn auto_shape_type(&self, py: Python<'_>) -> Py<PyAny> {
        match &*self.cell.lock() {
            Some(value) => value.clone_ref(py),
            None => py.None(),
        }
    }

    #[setter]
    fn set_auto_shape_type(&self, member: Py<PyAny>) {
        let old = self.cell.lock().replace(member);
        drop(old);
    }
}

#[kit::pyclass(name = "_KitReenter", module = "rusty_pptx._native", frozen, subclass)]
pub struct KitReenter {
    target: Py<PyAny>,
    #[gc(skip)]
    pub(crate) written: crate::kit::gc::Written,
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl KitReenter {
    #[new]
    fn new(target: Py<PyAny>) -> Self {
        KitReenter {
            written: crate::kit::gc::Written::new(),
            target,
        }
    }

    #[getter]
    fn value(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        fat(|| Ok(self.target.bind(py).getattr(intern!(py, "value"))?.unbind()))
    }

    #[setter]
    fn set_value(&self, py: Python<'_>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        fat(|| self.target.bind(py).setattr(intern!(py, "value"), value))
    }

    fn call(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        fat(|| {
            Ok(self
                .target
                .bind(py)
                .call_method0(intern!(py, "call"))?
                .unbind())
        })
    }

    #[replaces(1)]
    fn __len__(&self, py: Python<'_>) -> PyResult<usize> {
        fat(|| self.target.bind(py).len())
    }

    fn __eq__(&self, py: Python<'_>, other: &Bound<'_, PyAny>) -> PyResult<bool> {
        fat(|| {
            self.target
                .bind(py)
                .rich_compare(other, CompareOp::Eq)?
                .is_truthy()
        })
    }

    fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    fn __next__(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        fat(|| {
            let target = self.target.bind(py);
            // Upstream writes `next(self.target)`. CPython 3.11 specializes that call to the
            // slot, which counts nothing; a method call would count a unit no binding spends.
            if py.version_info() >= (3, 11) && py.version_info() < (3, 12) {
                let mut source = target.clone().cast_into::<PyIterator>()?;
                return match source.next() {
                    Some(item) => Ok(item?.unbind()),
                    None => Err(pyo3::exceptions::PyStopIteration::new_err(())),
                };
            }
            Ok(target.call_method0(intern!(py, "__next__"))?.unbind())
        })
    }
}

/// `_kit_depth` of a list, from inside a native entry that stands for one Python frame.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_walk_under(py: Python<'_>, root: &Bound<'_, PyList>) -> PyResult<usize> {
    kit::recursion::with_extra(kit::recursion::native_frames(), || _kit_depth(py, root))
}

/// The number of `_parent` links above `node`, walked in a loop that upstream writes as the
/// recursive property `top`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_chain(py: Python<'_>, node: &Bound<'_, PyAny>) -> PyResult<usize> {
    let mut reentry = Hops::begin();
    let mut current = node.clone();
    let mut links = 0;
    loop {
        let parent = current.getattr(intern!(py, "_parent"))?;
        if parent.is_none() {
            return Ok(links);
        }
        reentry.hop(py)?;
        links += 1;
        current = parent;
    }
}

/// Runs a panic inside `with_extra`; the PanicException that reaches Python leaves the depth as it was.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_panic_in_extra(n: usize) {
    kit::recursion::with_extra(n, || -> () { panic!("planted panic in with_extra") })
}

/// `kit::text::int_text`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_int_text(value: &Bound<'_, PyAny>) -> PyResult<String> {
    kit::text::int_text(value)
}

/// `kit::text::core_int_text` of the core integer written as `digits`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_core_int_text(py: Python<'_>, digits: &str) -> PyResult<String> {
    kit::text::core_int_text(py, &kit::text::core_int_from_decimal(digits))
}

/// `(module, name, tracked)` of every class registered through `kit::register`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_classes() -> Vec<(String, String, bool)> {
    kit::registered_classes()
}

/// The name of every function registered through `kit::register_function`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_functions() -> Vec<String> {
    kit::registered_functions()
}

/// Generator state locks taken by steps so far.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_iter_state_locks() -> u64 {
    crate::kit::iter::state_locks()
}

/// The `__init__` the kit left `class` with, for `Shape`, the one class the test asks about.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_init_descriptor<'py>(class: &Bound<'py, PyType>) -> Option<Bound<'py, PyAny>> {
    let py = class.py();
    class
        .is(py.get_type::<Shape>())
        .then(|| kit::surface::init_descriptor::<Shape>(py))
        .flatten()
}

/// `kit::construct::<Shape>` with the writer of `Shape.__init__`.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
fn _kit_construct_shape<'py>(
    class: &Bound<'py, PyAny>,
    element: &Bound<'py, PyAny>,
    parent: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    kit::construct::<Shape>(class, |made| {
        crate::shapes::write_shape(made, element, parent)
    })
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function(m, _kit_init_descriptor_kit)?;
    kit::register_function(m, _kit_construct_shape_kit)?;
    kit::register_function(m, _kit_iter_state_locks_kit)?;
    kit::register::<KitGenerator>(m)?;
    kit::register_mixin::<KitInheritsDimensions>(m)?;
    kit::register_mixin::<KitTwoBases>(m)?;
    kit::register_mixin::<KitFreeform>(m)?;
    kit::register_mixin::<KitStops>(m)?;
    kit::register::<KitNativeFreeform>(m)?;
    kit::register_function(m, _kit_drawing_operations_kit)?;
    kit::register_function(m, _kit_drawing_operations_direct_kit)?;
    kit::register_function(m, _kit_drawing_operations_object_kit)?;
    kit::register_function(m, _kit_register_out_of_order_kit)?;
    kit::register::<KitMap>(m)?;
    kit::register::<KitHolder>(m)?;
    kit::install::<KitInstall>(m)?;
    kit::register_mixin::<KitCoreNew>(m)?;
    kit::register::<KitReenter>(m)?;
    kit::register::<KitPictureish>(m)?;
    kit::register::<KitAuto>(m)?;
    kit::register::<KitArc>(m)?;
    kit::register_function(m, _kit_iter_kit)?;
    kit::register_function(m, _kit_map_kit)?;
    kit::register_function(m, _kit_panic_iter_kit)?;
    kit::register_function(m, _kit_bind_classmethod_defaults_kit)?;
    kit::register_function(m, _kit_bind_private_classmethod_kit)?;
    kit::register_function(m, _kit_named_iter_kit)?;
    kit::register_function(m, _kit_depth_kit)?;
    kit::register_function(m, _kit_panic_in_extra_kit)?;
    kit::register_function(m, _kit_walk_under_kit)?;
    kit::register_function(m, _kit_chain_kit)?;
    kit::register_function(m, _kit_classes_kit)?;
    kit::register_function(m, _kit_functions_kit)?;
    kit::register_function(m, _kit_int_text_kit)?;
    kit::register_function(m, _kit_core_int_text_kit)?;
    Ok(())
}
