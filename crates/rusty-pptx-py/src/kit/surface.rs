//! What a class looks like from Python, as the ledger records it: the descriptor kind of each
//! property, the name and parameters of each magic method, and `inspect.signature` of the class.
//!
//! `#[kit::pymethods]` generates the [`Members`] of a class; [`apply`] installs them once the
//! class exists. A property is a `property` over the hidden getter and setter methods. A magic
//! method upstream names (`__init__`, `__getitem__`) is a method descriptor of that name, carrying
//! the upstream text signature, that forwards to a hidden method: PyO3 refuses a text signature on
//! a magic method and a slot wrapper reports `(self, /, *args, **kwargs)`. `inspect.signature` of
//! the class itself needs a `__signature__` once `__init__` is a method descriptor, which `inspect`
//! cannot bind to a class; [`ClassSignature`] answers for the class and for a subclass that does
//! not override `__init__`, and raises `AttributeError` for anything else.
//!
//! An instance method with a row is wrapped in a [`KitMethod`]: a text signature marks the receiver
//! of a native method positional-only (`$self`), which `inspect` shows as `(self, /, parent)` for
//! the class's member and strips for a bound one; python-pptx's reads `(self, parent)` in both. The
//! wrapper answers `__signature__` for the class's member, hands out the native bound method for an
//! instance, and is named `method_descriptor` after what it wraps.

#![allow(clippy::disallowed_methods)]

use std::ffi::{CStr, CString};
use std::sync::Arc;
use std::sync::atomic::{AtomicPtr, Ordering};

use parking_lot::Mutex;
use pyo3::exceptions::{PyAttributeError, PyRuntimeError, PyValueError};
use pyo3::ffi;
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::type_object::PyTypeInfo;
use pyo3::types::{PyCFunction, PyDict, PyString, PySuper, PyTuple, PyType};
use rustc_hash::FxHashMap;

use super::docs;
use super::mixin;
use super::recursion::{CUnits, Reentry};

pub trait Surface {
    fn members() -> &'static Members;
}

pub struct Members {
    pub class_id: &'static str,
    pub renamed: &'static [Renamed],
    pub methods: &'static [&'static MethodSig],
    pub properties: &'static [Property],
    pub callables: &'static [ClassCallable],
    pub init_signature: Option<&'static [ParamSpec]>,
    /// The call signature the ledger gives the class, and its return annotation.
    pub class_signature: Option<(&'static [ParamSpec], Option<&'static str>)>,
}

/// A native `classmethod` or `staticmethod` forwarded through a generated Python function so
/// CPython words its argument errors on every supported interpreter (including 3.9 bare names).
pub struct ClassCallable {
    pub name: &'static str,
    pub hidden: &'static str,
    pub is_classmethod: bool,
    pub module: &'static str,
    pub qualname: &'static str,
    pub params: &'static [ParamSpec],
    pub ret: Option<&'static str>,
    pub has_doc: bool,
}

pub type Forward = unsafe extern "C" fn(
    *mut ffi::PyObject,
    *mut ffi::PyObject,
    *mut ffi::PyObject,
) -> *mut ffi::PyObject;

pub struct Renamed {
    pub name: &'static CStr,
    pub hidden: &'static CStr,
    /// `name(..)\n--\n\n`, which the docstring follows.
    pub signature: &'static CStr,
    pub forward: Forward,
    pub state: &'static HiddenName,
}

/// An instance method of a row: its parameters after `self`, and what a call of it needs of the
/// interpreter: the Python function of the row that words an argument error, and the native C
/// function behind a bound call.
pub struct MethodSig {
    pub name: &'static str,
    /// the ledger module of the class the row is defined on, `pptx.shapes.picture`.
    pub module: &'static str,
    /// the row's qualified name, `_BasePicture.get_or_add_ln`.
    pub qualname: &'static str,
    pub params: &'static [ParamSpec],
    pub ret: Option<&'static str>,
    /// the text signature of the native method, `($self, x)`.
    pub text: &'static str,
    /// The C function a bound method of this member is made of, none for a member a [`Renamed`]
    /// descriptor forwards (its own bound method is the descriptor's).
    pub bound: Option<Forward>,
    pub state: MethodState,
}

/// What a [`MethodSig`] learns once the class exists.
pub struct MethodState {
    /// A Python function of the row, made the first time a call needs the interpreter's wording of
    /// an argument error; its target does nothing.
    reference: PyOnceLock<Py<PyAny>>,
    /// The native method descriptor of the defining class, kept for the life of the process.
    owner: AtomicPtr<ffi::PyObject>,
    /// The class that defines it.
    class: AtomicPtr<ffi::PyObject>,
    /// The C function of the native bound method, once a call has found it.
    direct: AtomicPtr<std::ffi::c_void>,
    /// What a bound method is made of.
    def: AtomicPtr<ffi::PyMethodDef>,
}

impl MethodState {
    pub const fn new() -> MethodState {
        MethodState {
            reference: PyOnceLock::new(),
            owner: AtomicPtr::new(std::ptr::null_mut()),
            class: AtomicPtr::new(std::ptr::null_mut()),
            direct: AtomicPtr::new(std::ptr::null_mut()),
            def: AtomicPtr::new(std::ptr::null_mut()),
        }
    }
}

impl Default for MethodState {
    fn default() -> Self {
        MethodState::new()
    }
}

impl MethodSig {
    /// The error the interpreter raises binding `args` and `kwargs` to the Python function of the
    /// row, when that is a `TypeError`: the way upstream's function words a call it cannot take.
    /// `None` when the function takes the call.
    fn interpreter_error(
        &self,
        py: Python<'_>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> Option<PyErr> {
        let made = match self.state.reference.get(py) {
            Some(made) => made,
            None => {
                let built = (|| -> PyResult<Py<PyAny>> {
                    let receiver = ParamSpec {
                        name: "self",
                        kind: 1,
                        default: DefaultSpec::Required,
                        annotation: None,
                    };
                    let params: Vec<ParamSpec> = std::iter::once(receiver)
                        .chain(self.params.iter().copied())
                        .collect();
                    let module = self.module.replacen("pptx", "rusty_pptx", 1);
                    let target = PyCFunction::new_closure(
                        py,
                        None,
                        None,
                        super::recursion::guarded_closure(|_, _| -> PyResult<()> { Ok(()) }),
                    )?;
                    Ok(super::mixin::forwarder(
                        py,
                        self.qualname,
                        &module,
                        self.name,
                        &params,
                        self.ret,
                        None,
                        target.into_any(),
                    )?
                    .unbind())
                })()
                .ok()?;
                let _ = self.state.reference.set(py, built);
                self.state.reference.get(py)?
            }
        };
        let error = made.bind(py).call(args, kwargs).err()?;
        is_plain_type_error(py, &error).then_some(error)
    }

    /// Reads the C function of the native bound method of the defining class, when it is a plain
    /// native method taking an argument tuple and keywords.
    ///
    /// # Safety
    /// The GIL is held and `slf` is a live instance of the class.
    unsafe fn learn(&self, slf: *mut ffi::PyObject) {
        let owner = self.state.owner.load(Ordering::Acquire);
        if owner.is_null() {
            return;
        }
        // SAFETY: `owner` is a live descriptor kept for the life of the process; a null result
        // is an error that is cleared, and `bound` is released here.
        unsafe {
            let bound = ffi::PyObject_CallMethod(owner, c"__get__".as_ptr(), c"(O)".as_ptr(), slf);
            if bound.is_null() {
                ffi::PyErr_Clear();
                return;
            }
            let found = (ffi::PyCFunction_Check(bound) != 0
                && ffi::PyCFunction_GetSelf(bound) == slf
                && ffi::PyCFunction_GetFlags(bound) == ffi::METH_VARARGS | ffi::METH_KEYWORDS)
                .then(|| ffi::PyCFunction_GetFunction(bound))
                .flatten();
            ffi::Py_DECREF(bound);
            let stored = match found {
                Some(function) => function as *mut std::ffi::c_void,
                None => INDIRECT,
            };
            self.state.direct.store(stored, Ordering::Release);
        }
    }
}

fn is_plain_type_error(py: Python<'_>, error: &PyErr) -> bool {
    error
        .get_type(py)
        .is(py.get_type::<pyo3::exceptions::PyTypeError>())
}

/// Replaces the `TypeError` that is set by the one the interpreter raises for the same call made
/// to the Python function of the row, when the call does not bind to it. Returns whether it did.
///
/// # Safety
/// The GIL is held, an error is set, and `slf`, `args` and `kwargs` are live (`kwargs` may be null).
unsafe fn replay_error(
    sig: &'static MethodSig,
    slf: *mut ffi::PyObject,
    args: *mut ffi::PyObject,
    kwargs: *mut ffi::PyObject,
) -> bool {
    // SAFETY: the caller holds the GIL; the references taken here are owned `Bound`s.
    let py = unsafe { Python::assume_attached() };
    let error = PyErr::fetch(py);
    if is_plain_type_error(py, &error) {
        // SAFETY: the interpreter passes live objects.
        let (receiver, args, kwargs) = unsafe {
            (
                Bound::from_borrowed_ptr(py, slf),
                Bound::from_borrowed_ptr(py, args),
                (!kwargs.is_null()).then(|| Bound::from_borrowed_ptr(py, kwargs)),
            )
        };
        let full = args.cast::<PyTuple>().ok().and_then(|tuple| {
            let items: Vec<Bound<'_, PyAny>> =
                std::iter::once(receiver).chain(tuple.iter()).collect();
            PyTuple::new(py, items).ok()
        });
        let kwargs = kwargs.as_ref().and_then(|k| k.cast::<PyDict>().ok());
        if let Some(full) = full
            && let Some(better) = sig.interpreter_error(py, &full, kwargs)
        {
            better.restore(py);
            return true;
        }
    }
    error.restore(py);
    false
}

/// The body of the C function a bound method of a member is made of: calls the native method of
/// the defining class on the same instance with the same arguments, and words an argument error
/// the way the interpreter does for upstream's function.
///
/// # Safety
/// Called by the interpreter as a `METH_VARARGS | METH_KEYWORDS` method with its borrowed arguments.
pub unsafe fn bound_call(
    slf: *mut ffi::PyObject,
    args: *mut ffi::PyObject,
    kwargs: *mut ffi::PyObject,
    sig: &'static MethodSig,
) -> *mut ffi::PyObject {
    // SAFETY: the interpreter passes live objects and the GIL is held; every reference taken here
    // is released here, and a null return carries the error the callee set.
    unsafe {
        let mut known = sig.state.direct.load(Ordering::Acquire);
        if known.is_null() {
            sig.learn(slf);
            known = sig.state.direct.load(Ordering::Acquire);
        }
        let out = if !known.is_null() && known != INDIRECT {
            let function: ffi::PyCFunctionWithKeywords = std::mem::transmute(known);
            function(slf, args, kwargs)
        } else {
            let owner = sig.state.owner.load(Ordering::Acquire);
            let bound = ffi::PyObject_CallMethod(owner, c"__get__".as_ptr(), c"(O)".as_ptr(), slf);
            if bound.is_null() {
                return std::ptr::null_mut();
            }
            let out = ffi::PyObject_Call(bound, args, kwargs);
            ffi::Py_DECREF(bound);
            out
        };
        if out.is_null() {
            replay_error(sig, slf, args, kwargs);
        }
        out
    }
}

/// A native property: the hidden native getter and setter, and what the Python functions that
/// stand for them (the callables upstream's `fget` and `fset` are) take from the row.
pub struct Property {
    pub name: &'static str,
    pub get: &'static str,
    pub set: Option<&'static str>,
    pub module: &'static str,
    pub qualname: &'static str,
    /// `self` first, then the getter's parameters.
    pub get_params: &'static [ParamSpec],
    pub get_ret: Option<&'static str>,
    pub set_params: &'static [ParamSpec],
}

#[derive(Clone, Copy)]
pub enum DefaultSpec {
    Required,
    None,
    True,
    False,
    Int(i64),
    Float(f64),
    Str(&'static str),
    EmptyTuple,
    /// An instance of a class the ledger names, made from an int: `Emu(0)`, which python-pptx's
    /// `convert_to_shape` has as the default of `origin_x` and a text signature cannot write.
    Typed {
        module: &'static str,
        name: &'static str,
        int: i64,
    },
}

#[derive(Clone, Copy)]
pub struct ParamSpec {
    pub name: &'static str,
    pub kind: u8,
    pub default: DefaultSpec,
    /// upstream's annotation as text (what `from __future__ import annotations` leaves in
    /// `__annotations__`), shown by `inspect.signature`.
    pub annotation: Option<&'static str>,
}

/// PyO3 words an argument error with the name of the hidden method (`Part.__kit_init()`); the
/// caller called the upstream name.
fn rename_in_type_error(hidden: &CStr, visible: &CStr) {
    // SAFETY: only called on the failure path of a call made with the GIL held.
    let py = unsafe { Python::assume_attached() };
    let error = PyErr::fetch(py);
    // Only an exact `TypeError` carrying one exact `str`, which is what PyO3 raises: the message
    // of an exception user code raised is never read.
    if error
        .get_type(py)
        .is(py.get_type::<pyo3::exceptions::PyTypeError>())
        && let Ok(args) = error.value(py).getattr("args")
        && let Ok(args) = args.cast_into_exact::<pyo3::types::PyTuple>()
        && args.len() == 1
        && let Ok(first) = args.get_item(0)
        && let Ok(text) = first.cast_into_exact::<pyo3::types::PyString>()
        && let Ok(text) = text.to_cow()
        && let from = format!("{}()", hidden.to_string_lossy())
        && text.contains(&from)
    {
        let fixed = text.replacen(&from, &format!("{}()", visible.to_string_lossy()), 1);
        pyo3::exceptions::PyTypeError::new_err(fixed).restore(py);
        return;
    }
    error.restore(py);
}

/// Marks a hidden method whose function cannot be called directly.
const INDIRECT: *mut std::ffi::c_void = std::ptr::dangling_mut();

/// The name of the hidden method a descriptor forwards to, interned once, and the C function that
/// implements it once a call has found it.
///
/// The function is read from `owner`, the descriptor of the class that defines the hidden method
/// (stored by [`apply`]), and from nothing a call resolves by name: a subclass or an instance that
/// defines the hidden name cannot put its own function in the cache every other instance uses.
pub struct HiddenName {
    name: &'static CStr,
    interned: AtomicPtr<ffi::PyObject>,
    owner: AtomicPtr<ffi::PyObject>,
    direct: AtomicPtr<std::ffi::c_void>,
    sig: AtomicPtr<MethodSig>,
}

impl HiddenName {
    pub const fn new(name: &'static CStr) -> HiddenName {
        HiddenName {
            name,
            interned: AtomicPtr::new(std::ptr::null_mut()),
            owner: AtomicPtr::new(std::ptr::null_mut()),
            direct: AtomicPtr::new(std::ptr::null_mut()),
            sig: AtomicPtr::new(std::ptr::null_mut()),
        }
    }

    /// Records the row of the method this one forwards for, whose Python function words an
    /// argument error.
    fn set_sig(&self, sig: &'static MethodSig) {
        self.sig
            .store(std::ptr::from_ref(sig).cast_mut(), Ordering::Release);
    }

    /// Records the descriptor of the hidden method of the defining class; the reference is kept for
    /// the life of the process.
    fn set_owner(&self, descriptor: Bound<'_, PyAny>) {
        self.owner.store(descriptor.into_ptr(), Ordering::Release);
    }

    /// Reads the function of the hidden method of the defining class, bound to `slf`, when it is a
    /// plain native method taking an argument tuple and keywords (what PyO3 makes of an `abi3`
    /// method). `slf` that is no instance of the class leaves nothing learned.
    ///
    /// # Safety
    /// The GIL is held and `slf` is a live object.
    unsafe fn learn(&self, slf: *mut ffi::PyObject) {
        let owner = self.owner.load(Ordering::Acquire);
        if owner.is_null() {
            return;
        }
        // SAFETY: `owner` is a live descriptor kept for the life of the process; a null result
        // is an error that is cleared, and `bound` is released here.
        unsafe {
            let bound = ffi::PyObject_CallMethod(owner, c"__get__".as_ptr(), c"(O)".as_ptr(), slf);
            if bound.is_null() {
                ffi::PyErr_Clear();
                return;
            }
            let found = (ffi::PyCFunction_Check(bound) != 0
                && ffi::PyCFunction_GetSelf(bound) == slf
                && ffi::PyCFunction_GetFlags(bound) == ffi::METH_VARARGS | ffi::METH_KEYWORDS)
                .then(|| ffi::PyCFunction_GetFunction(bound))
                .flatten();
            ffi::Py_DECREF(bound);
            let stored = match found {
                Some(function) => function as *mut std::ffi::c_void,
                None => INDIRECT,
            };
            self.direct.store(stored, Ordering::Release);
        }
    }

    /// # Safety
    /// The GIL is held.
    unsafe fn object(&self) -> *mut ffi::PyObject {
        let known = self.interned.load(Ordering::Acquire);
        if !known.is_null() {
            return known;
        }
        // SAFETY: the GIL is held; the interned string is kept for the life of the process.
        let made = unsafe { ffi::PyUnicode_InternFromString(self.name.as_ptr()) };
        self.interned.store(made, Ordering::Release);
        made
    }
}

/// The body of a descriptor generated for a magic method: calls the hidden method of the same
/// instance with the same arguments.
///
/// # Safety
/// Called by the interpreter as a `METH_VARARGS | METH_KEYWORDS` method with its borrowed
/// arguments.
pub unsafe fn forward(
    slf: *mut ffi::PyObject,
    args: *mut ffi::PyObject,
    kwargs: *mut ffi::PyObject,
    hidden: &HiddenName,
    visible: &CStr,
) -> *mut ffi::PyObject {
    // SAFETY: the interpreter passes live objects and the GIL is held; every reference taken here
    // is released here, and a null return carries the error the callee set.
    unsafe {
        let name = hidden.object();
        let given = ffi::PyTuple_Size(args);
        let nil = std::ptr::null_mut::<ffi::PyObject>();
        let known = hidden.direct.load(Ordering::Acquire);
        let out = if !known.is_null() && known != INDIRECT {
            // The function of the hidden method, called as the interpreter would call it: no
            // lookup, no bound method, and no second argument tuple.
            let function: ffi::PyCFunctionWithKeywords = std::mem::transmute(known);
            function(slf, args, kwargs)
        } else if known.is_null() && {
            hidden.learn(slf);
            let learned = hidden.direct.load(Ordering::Acquire);
            !learned.is_null() && learned != INDIRECT
        } {
            let function: ffi::PyCFunctionWithKeywords =
                std::mem::transmute(hidden.direct.load(Ordering::Acquire));
            function(slf, args, kwargs)
        } else if kwargs.is_null() && (0..=2).contains(&given) {
            let arg = |at| ffi::PyTuple_GetItem(args, at);
            match given {
                0 => ffi::PyObject_CallMethodObjArgs(slf, name, nil),
                1 => ffi::PyObject_CallMethodObjArgs(slf, name, arg(0), nil),
                _ => ffi::PyObject_CallMethodObjArgs(slf, name, arg(0), arg(1), nil),
            }
        } else {
            let bound = ffi::PyObject_GetAttr(slf, name);
            if bound.is_null() {
                return std::ptr::null_mut();
            }
            let out = ffi::PyObject_Call(bound, args, kwargs);
            ffi::Py_DECREF(bound);
            out
        };
        if out.is_null() {
            let sig = hidden.sig.load(Ordering::Acquire);
            // SAFETY: the pointer is a `&'static MethodSig` stored by `set_sig`.
            let replaced = !sig.is_null() && replay_error(&*sig, slf, args, kwargs);
            if !replaced {
                rename_in_type_error(hidden.name, visible);
            }
        }
        out
    }
}

// An instance method of a kit class, as the class dictionary holds it: the native method
// descriptor, with the signature and the docstring python-pptx's function has. (No doc comment:
// a class `__doc__` would hide the `__doc__` getter of its instances.)
#[pyclass(name = "method_descriptor", module = "builtins", frozen)]
pub struct KitMethod {
    inner: Py<PyAny>,
    signature: Py<PyAny>,
    doc: Option<&'static str>,
    method: &'static MethodSig,
}

#[guard_macros::guarded_methods]
#[pymethods]
impl KitMethod {
    fn __get__(
        slf: &Bound<'_, Self>,
        instance: Option<&Bound<'_, PyAny>>,
        owner: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let Some(instance) = instance.filter(|i| !i.is_none()) else {
            return Ok(slf.clone().into_any().unbind());
        };
        let inner = slf.get().inner.bind(py);
        let state = &slf.get().method.state;
        let def = state.def.load(Ordering::Acquire);
        let class = state.class.load(Ordering::Acquire);
        // SAFETY: `def` and `class` are kept for the life of the process, `instance` is live; a
        // null result is an error that is read.
        if !def.is_null()
            && unsafe { ffi::PyType_IsSubtype(ffi::Py_TYPE(instance.as_ptr()), class.cast()) } != 0
        {
            // The bound method is made of the C function that calls the native method with the
            // interpreter's words for an argument error, and is a builtin method like the native one.
            return Ok(unsafe {
                Bound::from_owned_ptr_or_err(
                    py,
                    ffi::PyCFunction_NewEx(def, instance.as_ptr(), std::ptr::null_mut()),
                )?
            }
            .unbind());
        }
        // SAFETY: the GIL is held, `inner` is a live method descriptor (its type has a
        // `tp_descr_get`) and the arguments are live objects; the call returns a new reference or
        // null with an error set.
        unsafe {
            let slot = ffi::PyType_GetSlot(ffi::Py_TYPE(inner.as_ptr()), ffi::Py_tp_descr_get);
            if slot.is_null() {
                // CPython before 3.10 answers `PyType_GetSlot` for heap types only (a method
                // descriptor's type is static) and leaves a `SystemError` set.
                drop(PyErr::take(py));
                let owner = owner.map_or_else(|| py.None().into_bound(py), Clone::clone);
                return Ok(inner.call_method1("__get__", (instance, owner))?.unbind());
            }
            let get: ffi::descrgetfunc = std::mem::transmute(slot);
            let owner = owner.map_or(std::ptr::null_mut(), Bound::as_ptr);
            Ok(
                Bound::from_owned_ptr_or_err(py, get(inner.as_ptr(), instance.as_ptr(), owner))?
                    .unbind(),
            )
        }
    }

    /// The stack check only, and the entry the interpreter took to call this shim given back: the
    /// native method behind it takes its own guard, and a class-qualified call costs what a bound
    /// one does. A Python function takes its receiver by keyword (`Class.method(self=obj)`) and
    /// words a missing or doubled one itself, so the receiver given by keyword is moved to the
    /// front and any other receiver mistake is made to the function of the row, which is the
    /// interpreter's to word.
    #[frameless]
    #[units(0)]
    #[pyo3(signature = (*args, **kwargs))]
    fn __call__(
        &self,
        py: Python<'_>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let _credit = super::recursion::Credit::take();
        let inner = self.inner.bind(py);
        if self.method.module == "pptx.opc.package"
            && self.method.qualname == "_RelatableMixin.related_part"
            && let Ok(bound) = self.signature.bind(py).call_method("bind", args, kwargs)
        {
            let arguments = bound.getattr("arguments")?;
            let receiver = arguments.get_item("self")?;
            let rid = arguments.get_item("rId")?;
            return Ok(receiver
                .getattr("_rels")?
                .get_item(rid)?
                .getattr("target_part")?
                .unbind());
        }
        let by_keyword = match kwargs {
            Some(kwargs) => kwargs.get_item(intern!(py, "self"))?,
            None => None,
        };
        let called = match (args.is_empty(), by_keyword) {
            (true, Some(receiver)) => {
                let rest = match kwargs {
                    Some(kwargs) if kwargs.len() > 1 => {
                        let rest = kwargs.copy()?;
                        rest.del_item(intern!(py, "self"))?;
                        Some(rest)
                    }
                    _ => None,
                };
                inner.call(PyTuple::new(py, [receiver])?, rest.as_ref())
            }
            _ => inner.call(args, kwargs),
        };
        match called {
            Ok(value) => Ok(value.unbind()),
            Err(error) if is_plain_type_error(py, &error) => Err(self
                .method
                .interpreter_error(py, args, kwargs)
                .unwrap_or(error)),
            Err(error) => Err(error),
        }
    }

    /// The class and the name of the method, which is how the descriptor it wraps pickles. The
    /// class is the one a user imports: when the module of the defining class holds a subclass
    /// under its name (python-pptx's `CategoryChartData` is one, over the native one) and that
    /// subclass finds this very method, pickle needs that class, the other is not importable.
    fn __reduce__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyTuple>> {
        let py = slf.py();
        let inner = slf.get().inner.bind(py);
        let name = inner.getattr("__name__")?;
        let mut owner = inner.getattr("__objclass__")?;
        if let Some(public) = public_class(&owner)
            && public.is_subclass(&owner)?
            && public
                .getattr(name.cast::<pyo3::types::PyString>()?)
                .is_ok_and(|found| found.is(slf))
        {
            owner = public.into_any();
        }
        let getattr = py.import("builtins")?.getattr("getattr")?;
        let target = PyTuple::new(py, [owner, name])?;
        PyTuple::new(py, [getattr, target.into_any()])
    }

    #[getter]
    fn __signature__(&self, py: Python<'_>) -> Py<PyAny> {
        self.signature.clone_ref(py)
    }

    #[getter]
    fn __qualname__(&self) -> &'static str {
        self.method.qualname
    }

    #[getter]
    fn __doc__(&self) -> Option<&'static str> {
        self.doc
    }

    fn __getattr__(
        &self,
        py: Python<'_>,
        name: &Bound<'_, pyo3::types::PyString>,
    ) -> PyResult<Py<PyAny>> {
        Ok(self.inner.bind(py).getattr(name)?.unbind())
    }

    fn __repr__(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self.inner.bind(py).repr()?.into_any().unbind())
    }
}

/// What the module of `class` holds under its qualified name, when that is a class.
fn public_class<'py>(class: &Bound<'py, PyAny>) -> Option<Bound<'py, PyType>> {
    let py = class.py();
    let module = class.getattr("__module__").ok()?;
    let qualname: String = class.getattr("__qualname__").ok()?.extract().ok()?;
    let mut found = py
        .import(module.cast::<pyo3::types::PyString>().ok()?)
        .ok()?
        .into_any();
    for part in qualname.split('.') {
        found = found.getattr(part).ok()?;
    }
    found.cast_into::<PyType>().ok()
}

// `__signature__` of a native class whose `__init__` is a method descriptor.
#[pyclass(name = "_ClassSignature", module = "rusty_pptx._native", frozen)]
pub struct ClassSignature {
    signature: Py<PyAny>,
    init: Py<PyAny>,
    new: Py<PyAny>,
}

#[pymethods]
impl ClassSignature {
    fn __get__(
        &self,
        py: Python<'_>,
        instance: Option<&Bound<'_, PyAny>>,
        owner: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let owner = match (instance, owner) {
            (None, Some(owner)) => Some(owner.clone()),
            _ => None,
        };
        if let Some(owner) = owner
            && let Ok(init) = owner.getattr("__init__")
            && init.is(self.init.bind(py))
        {
            let new = owner.getattr("__new__")?;
            if new.is(self.new.bind(py))
                || new.is_none()
                || new.is_instance_of::<pyo3::types::PyCFunction>()
            {
                return Ok(self.signature.clone_ref(py));
            }
            // inspect cannot bind our native __init__ descriptor to the class while
            // discovering its constructors. Bind the user allocator as a method so
            // inspect sees the arguments after cls.
            let bound = py
                .import("types")?
                .getattr("MethodType")?
                .call1((new, owner))?;
            return Ok(py
                .import("inspect")?
                .call_method1("signature", (bound,))?
                .unbind());
        }
        Err(PyAttributeError::new_err("__signature__"))
    }
}

pub(crate) fn default_of<'py>(
    py: Python<'py>,
    spec: DefaultSpec,
    empty: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    Ok(match spec {
        DefaultSpec::Required => empty.clone(),
        DefaultSpec::None => py.None().into_bound(py),
        DefaultSpec::True => true.into_pyobject(py)?.to_owned().into_any(),
        DefaultSpec::False => false.into_pyobject(py)?.to_owned().into_any(),
        DefaultSpec::Int(n) => n.into_pyobject(py)?.into_any(),
        DefaultSpec::Float(f) => f.into_pyobject(py)?.into_any(),
        DefaultSpec::Str(s) => s.into_pyobject(py)?.into_any(),
        DefaultSpec::EmptyTuple => PyTuple::empty(py).into_any(),
        DefaultSpec::Typed { module, name, int } => py
            .import(module.replacen("pptx", "rusty_pptx", 1))?
            .getattr(name)?
            .call1((int,))?,
    })
}

/// The signature of an instance method: `self` first, then `params`.
fn method_signature<'py>(
    py: Python<'py>,
    params: &[ParamSpec],
    ret: Option<&str>,
) -> PyResult<Bound<'py, PyAny>> {
    signature_of(py, params, true, ret)
}

pub(crate) fn signature_of<'py>(
    py: Python<'py>,
    params: &[ParamSpec],
    with_self: bool,
    ret: Option<&str>,
) -> PyResult<Bound<'py, PyAny>> {
    let inspect = py.import("inspect")?;
    let parameter = inspect.getattr("Parameter")?;
    let empty = parameter.getattr("empty")?;
    let kinds = [
        "POSITIONAL_ONLY",
        "POSITIONAL_OR_KEYWORD",
        "VAR_POSITIONAL",
        "KEYWORD_ONLY",
        "VAR_KEYWORD",
    ];
    let mut built = Vec::with_capacity(params.len() + 1);
    if with_self {
        let kwargs = PyDict::new(py);
        kwargs.set_item("kind", parameter.getattr(kinds[1])?)?;
        built.push(parameter.call(("self",), Some(&kwargs))?);
    }
    for p in params {
        let kwargs = PyDict::new(py);
        kwargs.set_item("kind", parameter.getattr(kinds[usize::from(p.kind)])?)?;
        kwargs.set_item("default", default_of(py, p.default, &empty)?)?;
        if let Some(text) = p.annotation {
            kwargs.set_item("annotation", text)?;
        }
        built.push(parameter.call((p.name,), Some(&kwargs))?);
    }
    let kwargs = PyDict::new(py);
    if let Some(text) = ret {
        kwargs.set_item("return_annotation", text)?;
    }
    inspect.getattr("Signature")?.call((built,), Some(&kwargs))
}

/// `class.name` wrapped in a [`KitMethod`] that carries `method`'s signature.
fn wrap_method<'py>(
    class: &Bound<'py, PyType>,
    descriptor: Bound<'py, PyAny>,
    method: &'static MethodSig,
) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let doc = docs::of_member(py, method.module, method.qualname);
    if let Some(trampoline) = method.bound {
        let text = format!(
            "{}{}\n--\n\n{}",
            method.name,
            method.text,
            doc.unwrap_or_default()
        );
        let name = CString::new(method.name).map_err(PyValueError::new_err)?;
        let text = CString::new(text).map_err(PyValueError::new_err)?;
        let def = Box::leak(Box::new(ffi::PyMethodDef {
            ml_name: Box::leak(name.into_boxed_c_str()).as_ptr(),
            ml_meth: ffi::PyMethodDefPointer {
                PyCFunctionWithKeywords: trampoline,
            },
            ml_flags: ffi::METH_VARARGS | ffi::METH_KEYWORDS,
            ml_doc: Box::leak(text.into_boxed_c_str()).as_ptr(),
        }));
        let objclass = descriptor.getattr("__objclass__")?;
        method
            .state
            .class
            .store(objclass.into_ptr(), Ordering::Release);
        method
            .state
            .owner
            .store(descriptor.clone().into_ptr(), Ordering::Release);
        method
            .state
            .def
            .store(std::ptr::from_mut(def), Ordering::Release);
    }
    let wrapper = Bound::new(
        py,
        KitMethod {
            inner: descriptor.unbind(),
            signature: method_signature(py, method.params, method.ret)?.unbind(),
            doc,
            method,
        },
    )?
    .into_any();
    class.setattr(method.name, &wrapper)?;
    Ok(wrapper)
}

/// The dictionaries along one class's MRO, as the live views `__dict__` answers, and the MRO they
/// were taken from.
struct Lineage {
    mro: Py<PyTuple>,
    own: Vec<Py<PyAny>>,
}

/// A kept lineage keeps its class alive: past this many classes, one is walked afresh each time.
/// [`record`] walks afresh, so registering the module's classes does not use up the places.
const LINEAGES_KEPT: usize = 64;

/// By the address of the class.
static LINEAGES: Mutex<Option<FxHashMap<usize, Arc<Lineage>>>> = Mutex::new(None);

fn walk_mro(mro: Bound<'_, PyTuple>) -> PyResult<Lineage> {
    let py = mro.py();
    let own = mro
        .iter()
        .map(|base| base.getattr(intern!(py, "__dict__")).map(Bound::unbind))
        .collect::<PyResult<_>>()?;
    Ok(Lineage {
        mro: mro.unbind(),
        own,
    })
}

/// The lineage of `class` as its MRO is now. A kept one holds its MRO tuple, so a tuple that is
/// the same object is the same MRO.
fn lineage(class: &Bound<'_, PyType>) -> PyResult<Arc<Lineage>> {
    let py = class.py();
    let mro = class
        .getattr(intern!(py, "__mro__"))?
        .cast_into::<PyTuple>()?;
    let key = class.as_ptr() as usize;
    let kept = LINEAGES.lock().as_ref().and_then(|m| m.get(&key).cloned());
    if let Some(kept) = kept
        && kept.mro.is(&mro)
    {
        return Ok(kept);
    }
    let made = Arc::new(walk_mro(mro)?);
    let displaced = {
        let mut lineages = LINEAGES.lock();
        let map = lineages.get_or_insert_with(FxHashMap::default);
        (map.len() < LINEAGES_KEPT || map.contains_key(&key))
            .then(|| map.insert(key, Arc::clone(&made)))
    };
    // A lineage that was replaced drops its references here, outside the lock.
    drop(displaced);
    Ok(made)
}

/// What each of `names` resolves to along the MRO of `class`, as the class dictionaries hold it.
/// `getattr` on the class would run the `__get__` of a descriptor a program put there, which may
/// answer the entry it replaced; this runs nothing of the program's. `class` is one whose
/// metaclass is `type`, so `__mro__` and `__dict__` are the interpreter's own.
pub fn class_entries<'py, const N: usize>(
    class: &Bound<'py, PyType>,
    names: [&Bound<'py, PyString>; N],
) -> PyResult<[Option<Bound<'py, PyAny>>; N]> {
    let lineage = lineage(class)?;
    entries_of(class.py(), &lineage, names)
}

fn entries_of<'py, const N: usize>(
    py: Python<'py>,
    lineage: &Lineage,
    names: [&Bound<'py, PyString>; N],
) -> PyResult<[Option<Bound<'py, PyAny>>; N]> {
    let mut found = [(); N].map(|()| None);
    for own in &lineage.own {
        let own = own.bind(py);
        for (entry, name) in found.iter_mut().zip(names) {
            if entry.is_none() && own.contains(name)? {
                *entry = Some(own.get_item(name)?);
            }
        }
        if found.iter().all(Option::is_some) {
            break;
        }
    }
    Ok(found)
}

/// The names a call of a class resolves.
fn constructor_names(py: Python<'_>) -> [&Bound<'_, PyString>; 2] {
    [intern!(py, "__init__"), intern!(py, "__new__")]
}

/// What a call of a kit class ran when its surface was installed, before a program could change
/// it.
struct Installed {
    init: Py<PyAny>,
    new: Py<PyAny>,
    /// The `tp_new` slot the class had, which allocates an instance of it or of a subclass.
    allocate: ffi::newfunc,
}

/// By the address of the class; kit classes live as long as the process.
static INSTALLED: Mutex<Option<FxHashMap<usize, &'static Installed>>> = Mutex::new(None);

fn record(class: &Bound<'_, PyType>) -> PyResult<()> {
    let py = class.py();
    let mro = class
        .getattr(intern!(py, "__mro__"))?
        .cast_into::<PyTuple>()?;
    // `object` ends every MRO and has both.
    let [Some(init), Some(new)] = entries_of(py, &walk_mro(mro)?, constructor_names(py))? else {
        return Err(PyRuntimeError::new_err(
            "a class without __init__ or __new__",
        ));
    };
    // SAFETY: `class` is a heap type, which every interpreter `abi3-py39` covers answers
    // `PyType_GetSlot` for; a slot that is set is a `newfunc`.
    let allocate = unsafe {
        let slot = ffi::PyType_GetSlot(class.as_type_ptr(), ffi::Py_tp_new);
        if slot.is_null() {
            return Err(PyRuntimeError::new_err("a class without a constructor"));
        }
        std::mem::transmute::<*mut std::ffi::c_void, ffi::newfunc>(slot)
    };
    let installed = Box::leak(Box::new(Installed {
        init: init.unbind(),
        new: new.unbind(),
        allocate,
    }));
    INSTALLED
        .lock()
        .get_or_insert_with(FxHashMap::default)
        .insert(class.as_ptr() as usize, installed);
    Ok(())
}

fn installed<T: PyTypeInfo>(py: Python<'_>) -> Option<&'static Installed> {
    let key = T::type_object(py).as_ptr() as usize;
    INSTALLED.lock().as_ref()?.get(&key).copied()
}

/// The `__init__` the kit left `T` with: what a call of an unchanged `T` runs.
pub fn init_descriptor<T: PyTypeInfo>(py: Python<'_>) -> Option<Bound<'_, PyAny>> {
    installed::<T>(py).map(|i| i.init.bind(py).clone())
}

/// Allocate through `super(T, class).__new__`. Substitute the native allocator for
/// `object.__new__`, which cannot allocate the native layout of `T`.
pub fn allocate<'py, T: PyTypeInfo>(class: &Bound<'py, PyType>) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let Some(stock) = installed::<T>(py) else {
        return Err(PyRuntimeError::new_err("the class is not registered"));
    };
    let base = T::type_object(py);
    let allocator = PySuper::new(&base, class)?.getattr("__new__")?;
    // super may use __class__ for lookup. Only concrete subtypes have T's layout.
    // SAFETY: both pointers are live type objects.
    let native_subtype =
        unsafe { ffi::PyType_IsSubtype(class.as_type_ptr(), base.as_type_ptr()) != 0 };
    if !native_subtype || !allocator.is(py.get_type::<PyAny>().getattr("__new__")?) {
        return allocator.call1((class,));
    }
    let args = PyTuple::empty(py);
    // SAFETY: `class` is a subclass of `T`, which `T`'s `tp_new` allocates; it returns a new
    // reference or null with an error set.
    unsafe {
        Bound::from_owned_ptr_or_err(
            py,
            (stock.allocate)(class.as_type_ptr(), args.as_ptr(), std::ptr::null_mut()),
        )
    }
}

/// `class(..)` for a class whose call still runs only what the kit installed on `T`: the
/// instance `T`'s `__new__` makes, then `init_writer`, the body of `T`'s `__init__`, at the
/// recursion charge of the call it stands for. `None`, with nothing run, when the class is to be
/// called instead: its metaclass is not `type`, it is no subclass of `T`, or its `__init__` or
/// `__new__` is not `T`'s.
pub fn construct<'py, T: PyTypeInfo>(
    class: &Bound<'py, PyAny>,
    init_writer: impl FnOnce(&Bound<'py, PyAny>) -> PyResult<()>,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let py = class.py();
    let Ok(class) = class.cast_exact::<PyType>() else {
        return Ok(None);
    };
    let Some(stock) = installed::<T>(py) else {
        return Ok(None);
    };
    if !class.is_subclass(&T::type_object(py))? {
        return Ok(None);
    }
    let [Some(init), Some(new)] = class_entries(class, constructor_names(py))? else {
        return Ok(None);
    };
    if !init.is(&stock.init) || !new.is(&stock.new) {
        return Ok(None);
    }
    // The interpreter counts two calls here, which before 3.12 count against the recursion limit:
    // of the class, held from before `__new__`, and of the `__init__` descriptor, taken after it.
    let _class_call = CUnits::enter(py, 1)?;
    // SAFETY: `class` is a heap type (a subclass of a kit class), which every interpreter
    // `abi3-py39` covers answers `PyType_GetSlot` for; its `tp_new` is called as `type.__call__`
    // calls it, and returns a new reference or null with an error set.
    let made = unsafe {
        let slot = ffi::PyType_GetSlot(class.as_type_ptr(), ffi::Py_tp_new);
        if slot.is_null() {
            return Err(PyErr::fetch(py));
        }
        let new: ffi::newfunc = std::mem::transmute(slot);
        let args = PyTuple::empty(py);
        Bound::from_owned_ptr_or_err(
            py,
            new(class.as_type_ptr(), args.as_ptr(), std::ptr::null_mut()),
        )?
    };
    // `__new__` has taken and returned its own guard, as under `type.__call__`.
    let _init_call = CUnits::enter(py, 1)?;
    let _init = Reentry::enter(py)?;
    init_writer(&made)?;
    Ok(Some(made))
}

/// Installs the descriptors of `members` on `class`.
pub fn apply(class: &Bound<'_, PyType>, members: &'static Members) -> PyResult<()> {
    let py = class.py();
    for renamed in members.renamed {
        let name = renamed.name.to_string_lossy();
        let method = members.methods.iter().find(|m| m.name == name);
        let doc = match method {
            Some(method) => docs::of_member(py, method.module, method.qualname),
            None => docs::of(py, &format!("{}.{name}", members.class_id)),
        };
        let text = [
            renamed.signature.to_bytes(),
            doc.unwrap_or_default().as_bytes(),
        ]
        .concat();
        let text = CString::new(text).map_err(PyValueError::new_err)?;
        let def = Box::leak(Box::new(ffi::PyMethodDef {
            ml_name: renamed.name.as_ptr(),
            ml_meth: ffi::PyMethodDefPointer {
                PyCFunctionWithKeywords: renamed.forward,
            },
            ml_flags: ffi::METH_VARARGS | ffi::METH_KEYWORDS,
            ml_doc: Box::leak(text.into_boxed_c_str()).as_ptr(),
        }));
        // SAFETY: `def` is leaked, so it outlives the descriptor; the call returns a new
        // reference or null with an error set.
        let descriptor = unsafe {
            Bound::from_owned_ptr_or_err(py, ffi::PyDescr_NewMethod(class.as_type_ptr(), def))?
        };
        class.setattr(name.as_ref(), &descriptor)?;
        let descriptor = match method {
            Some(method) => {
                renamed.state.set_sig(method);
                wrap_method(class, descriptor, method)?
            }
            None => descriptor,
        };
        renamed
            .state
            .set_owner(class.getattr(renamed.hidden.to_string_lossy().as_ref())?);
        if renamed.name.to_bytes() == b"__init__"
            && let Some(params) = members.init_signature
        {
            let ret = members.class_signature.and_then(|(_, ret)| ret);
            let holder = Bound::new(
                py,
                ClassSignature {
                    signature: signature_of(py, params, false, ret)?.unbind(),
                    init: descriptor.unbind(),
                    new: class.getattr("__new__")?.unbind(),
                },
            )?;
            class.setattr("__signature__", holder)?;
        }
    }
    for method in members.methods {
        if members
            .renamed
            .iter()
            .any(|r| r.name.to_bytes() == method.name.as_bytes())
        {
            continue;
        }
        let descriptor = class.getattr("__dict__")?.get_item(method.name)?;
        wrap_method(class, descriptor, method)?;
    }
    let property = py.import("builtins")?.getattr("property")?;
    let dict = class.getattr("__dict__")?;
    for p in members.properties {
        let module = p.module.replacen("pptx", "rusty_pptx", 1);
        let get = mixin::forwarder(
            py,
            p.qualname,
            &module,
            p.name,
            p.get_params,
            p.get_ret,
            docs::of_member(py, p.module, p.qualname),
            dict.get_item(p.get)?,
        )?;
        let set = match p.set {
            Some(s) => mixin::forwarder(
                py,
                p.qualname,
                &module,
                p.name,
                p.set_params,
                None,
                None,
                dict.get_item(s)?,
            )?,
            None => py.None().into_bound(py),
        };
        let made = property.call1((get, set))?;
        if let Ok(set_name) = made.getattr("__set_name__") {
            set_name.call1((class, p.name))?;
        }
        class.setattr(p.name, made)?;
        if let Some(s) = p.set {
            class.delattr(s)?;
        }
    }
    let builtins = py.import("builtins")?;
    let classmethod = builtins.getattr("classmethod")?;
    let staticmethod = builtins.getattr("staticmethod")?;
    for c in members.callables {
        let (module, qualname) = if c.module.is_empty() {
            let module: String = class.getattr("__module__")?.extract()?;
            let class_name: String = class.getattr("__qualname__")?.extract()?;
            (module, format!("{class_name}.{}", c.name))
        } else {
            (
                c.module
                    .strip_prefix("pptx")
                    .map_or_else(|| c.module.to_owned(), |tail| format!("rusty_pptx{tail}")),
                c.qualname.to_owned(),
            )
        };
        let target = class.getattr(c.hidden)?;
        let doc = if c.has_doc {
            docs::of_member(py, c.module, c.qualname)
        } else {
            None
        };
        let func = mixin::forwarder(py, &qualname, &module, c.name, c.params, c.ret, doc, target)?;
        let wrapped = if c.is_classmethod {
            classmethod.call1((func,))?
        } else {
            staticmethod.call1((func,))?
        };
        class.setattr(c.name, wrapped)?;
        class.delattr(c.hidden)?;
    }
    if let (None, Some((params, ret))) = (members.init_signature, members.class_signature) {
        let holder = Bound::new(
            py,
            ClassSignature {
                signature: signature_of(py, params, false, ret)?.unbind(),
                init: class.getattr("__init__")?.unbind(),
                new: class.getattr("__new__")?.unbind(),
            },
        )?;
        class.setattr("__signature__", holder)?;
    }
    record(class)
}
