//! The canonical text of a type in a message upstream words with `%s` of `type(x)`, and the
//! plain name CPython's own messages use.
//!
//! The user's metaclass may return a `str` subclass whose methods raise, so what it returns is read
//! only through concrete, non-dispatching `str` APIs, and package membership comes from the class's
//! own `__module__` entry, never from the displayed text.

use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PyString, PyType};

const PACKAGE_PREFIX: &str = "<class 'rusty_pptx";

/// A `str` (or subclass) returned by user code as an exact `str`: `PyUnicode_FromObject` copies
/// the data and reaches no method of the subclass.
fn exact_str<'py>(text: &Bound<'py, PyString>) -> PyResult<Bound<'py, PyString>> {
    let py = text.py();
    // SAFETY: `text` is a live `str`; the call returns a new strong reference or null with an
    // error set, which `from_owned_ptr_or_err` turns into the error.
    let copy =
        unsafe { Bound::from_owned_ptr_or_err(py, ffi::PyUnicode_FromObject(text.as_ptr())) }?;
    Ok(copy.cast_into::<PyString>()?)
}

/// Whether the class's own `__dict__` names a module `rusty_pptx` or `rusty_pptx.*`. The entry is
/// read through `type.__dict__['__dict__']`, never `cls.__module__`, which a metaclass could
/// answer, and compared as the concrete `str` data.
fn is_package_class(ty: &Bound<'_, PyType>) -> bool {
    let own = || -> PyResult<bool> {
        let py = ty.py();
        let getset = py
            .get_type::<PyType>()
            .getattr("__dict__")?
            .get_item("__dict__")?;
        let module = getset
            .call_method1("__get__", (ty,))?
            .get_item("__module__")?;
        let Ok(module) = module.cast::<PyString>() else {
            return Ok(false);
        };
        Ok(module
            .to_cow()
            .is_ok_and(|m| m == "rusty_pptx" || m.starts_with("rusty_pptx.")))
    };
    own().unwrap_or(false)
}

/// `str(type(obj))` as python-pptx words it: a class of this package (its own `__module__` is
/// `rusty_pptx` or below) whose text is the default `type.__repr__` one, whatever its metaclass,
/// carries the import root `pptx` there, so a message that names one reads
/// `<class 'pptx.util.Pt'>`. Any other text is kept as the metaclass's `__str__` returned it. The
/// result is an exact `str`, and what user code returned is only read by concrete `str` APIs.
pub(crate) fn upstream_type_str<'py>(obj: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyString>> {
    let py = obj.py();
    let ty = obj.get_type();
    let shown = ty.str()?;
    let default_text = py
        .get_type::<PyType>()
        .getattr("__repr__")?
        .call1((&ty,))?
        .cast_into::<PyString>()?;
    // SAFETY: both arguments are live `str` objects, for which the comparison cannot fail.
    let is_default = unsafe { ffi::PyUnicode_Compare(shown.as_ptr(), default_text.as_ptr()) } == 0;
    if !is_default || !is_package_class(&ty) {
        return exact_str(&shown);
    }
    let kept = exact_str(&shown)?;
    let prefix = PyString::new(py, "<class 'pptx");
    // SAFETY: the default text of a class whose module starts with `rusty_pptx` starts with
    // `PACKAGE_PREFIX`, so the slice start is within the string; the calls return new references
    // or null with an error set.
    unsafe {
        let rest = Bound::from_owned_ptr_or_err(
            py,
            ffi::PyUnicode_Substring(
                kept.as_ptr(),
                PACKAGE_PREFIX.len() as ffi::Py_ssize_t,
                ffi::PyUnicode_GetLength(kept.as_ptr()),
            ),
        )?;
        let joined = Bound::from_owned_ptr_or_err(
            py,
            ffi::PyUnicode_Concat(prefix.as_ptr(), rest.as_ptr()),
        )?;
        Ok(joined.cast_into::<PyString>()?)
    }
}

/// `object.__repr__(obj)` as python-pptx's classes print it: an object of a class of this package
/// (its own `__module__` is `rusty_pptx` or below) is shown under the import root `pptx`, like
/// `upstream_type_str`. A user subclass from another module keeps its own text. The result is an
/// exact `str`.
pub(crate) fn default_object_repr<'py>(obj: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyString>> {
    let py = obj.py();
    let text = py
        .get_type::<pyo3::types::PyAny>()
        .getattr("__repr__")?
        .call1((obj,))?
        .cast_into::<PyString>()?;
    let kept = exact_str(&text)?;
    if !is_package_class(&obj.get_type()) {
        return Ok(kept);
    }
    let swapped = kept
        .to_cow()?
        .strip_prefix("<rusty_pptx")
        .map(|rest| format!("<pptx{rest}"));
    match swapped {
        Some(s) => Ok(PyString::new(py, &s)),
        None => Ok(kept),
    }
}

/// `type(obj).__name__`, or `object` when the metaclass cannot answer.
pub(crate) fn type_name(obj: &Bound<'_, PyAny>) -> String {
    obj.get_type()
        .name()
        .map_or_else(|_| "object".to_owned(), |n| n.to_string())
}
