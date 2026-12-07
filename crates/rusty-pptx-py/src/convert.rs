//! Argument coercion with python-pptx's simple-type semantics (`pptx/oxml/simpletypes.py`).
//!
//! Exact `int`, `float`, `str` and `bool` arguments are checked in Rust. Everything else (int and
//! float subclasses such as `Length` and enum members, ints beyond 64 bits, `numbers.Integral`
//! registrants) takes upstream's path through Python operations, and every failure message is
//! formatted by Python's `%` from upstream's format string, so it matches upstream exactly.

use std::io;

use pyo3::exceptions::{PyImportError, PyTypeError, PyValueError};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;

pub(crate) use crate::kit::typename::{default_object_repr, upstream_type_str};
use pyo3::types::{
    PyByteArray, PyBytes, PyFloat, PyInt, PyList, PyModule, PyString, PyTuple, PyType,
};

static INTEGRAL: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static LIMIT_GETTER: PyOnceLock<Option<Py<PyAny>>> = PyOnceLock::new();

/// The interpreter's own `sys` module, proved without trusting `sys.modules`. A sentinel set with
/// `PySys_SetObject` lands in the interpreter's real sys dict and only that module's dict may hold
/// it; the module must also carry a C module definition named `sys`, which no pure-Python object
/// can. Anything else raises `ImportError` rather than binding its functions or reading the limit
/// as 0.
pub(crate) fn interpreter_sys<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyModule>> {
    let refused = || {
        PyImportError::new_err(
            "rusty_pptx cannot be imported: sys.modules['sys'] is not the interpreter's own sys module",
        )
    };
    let sys = py.import("sys")?;
    if !sys.is_instance_of::<PyModule>() {
        return Err(refused());
    }
    let sentinel = PyList::empty(py);
    let name = c"_rusty_pptx_sys_check";
    // SAFETY: `name` is a C string; the sentinel is a live object; `PyModule_GetDict` of a module
    // returns its dict as a borrowed reference and `PyDict_GetItemString` a borrowed item. The
    // sentinel key is removed before returning.
    let genuine = unsafe {
        if ffi::PySys_SetObject(name.as_ptr(), sentinel.as_ptr()) != 0 {
            return Err(PyErr::fetch(py));
        }
        let dict = ffi::PyModule_GetDict(sys.as_ptr());
        let found =
            !dict.is_null() && ffi::PyDict_GetItemString(dict, name.as_ptr()) == sentinel.as_ptr();
        if ffi::PySys_SetObject(name.as_ptr(), std::ptr::null_mut()) != 0 {
            return Err(PyErr::fetch(py));
        }
        found
    };
    // SAFETY: `PyModule_GetDef` returns the module's static definition or null; `m_name` is a
    // C string or null.
    let is_sys_def = unsafe {
        let def = ffi::PyModule_GetDef(sys.as_ptr());
        !def.is_null()
            && !(*def).m_name.is_null()
            && std::ffi::CStr::from_ptr((*def).m_name) == c"sys"
    };
    if genuine && is_sys_def {
        Ok(sys.cast_into::<PyModule>()?)
    } else {
        Err(refused())
    }
}

/// A private callable for the `name` entry of the verified `sys` module's own method table,
/// built without looking the name up as an attribute: whatever `sys.<name>` is bound to, before
/// or after this runs, calling the result can only run CPython's C function. `None` when the
/// table has no such entry.
pub(crate) fn sys_c_function(
    py: Python<'_>,
    sys: &Bound<'_, PyModule>,
    name: &std::ffi::CStr,
) -> PyResult<Option<Py<PyAny>>> {
    // SAFETY: `sys` passed `interpreter_sys`, so its definition is non-null; its method table ends
    // with an entry whose name is null, and its entries live as long as the interpreter, which is
    // what `PyCFunction_NewEx` needs of the one it is given.
    let entry = unsafe {
        let def = ffi::PyModule_GetDef(sys.as_ptr());
        let mut entry = std::ptr::null_mut();
        if !def.is_null() && !(*def).m_methods.is_null() {
            let mut method = (*def).m_methods;
            while !(*method).ml_name.is_null() {
                if std::ffi::CStr::from_ptr((*method).ml_name) == name {
                    entry = method;
                    break;
                }
                method = method.add(1);
            }
        }
        entry
    };
    if entry.is_null() {
        return Ok(None);
    }
    // SAFETY: `entry` is a live method definition and `sys` a live module object.
    let function = unsafe {
        Bound::from_owned_ptr_or_err(
            py,
            ffi::PyCFunction_NewEx(entry, sys.as_ptr(), std::ptr::null_mut()),
        )
    }?;
    Ok(Some(function.unbind()))
}

/// Binds the `get_int_max_str_digits` entry of the verified `sys` module; an interpreter whose
/// table has no such entry has no limit.
pub(crate) fn capture_limit_getter(py: Python<'_>, sys: &Bound<'_, PyModule>) -> PyResult<()> {
    let getter = sys_c_function(py, sys, c"get_int_max_str_digits")?;
    let _ = LIMIT_GETTER.set(py, getter);
    Ok(())
}

/// Calls the `METH_NOARGS` C function `f` the way the interpreter's own bytecode reaches it, without
/// the recursion check that a call through `PyObject_Call` makes: before CPython 3.12 that check
/// counts against `sys.getrecursionlimit()`, so a read of the limit at the edge of it raised
/// `RecursionError` where upstream's `int(str)` reads the limit without a call.
fn call_without_recursion_charge<'py>(f: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = f.py();
    // SAFETY: `f` is the `PyCFunction` that `sys_c_function` made from an entry of `sys`'s method
    // table, so its flags and function are those of that entry; a `METH_NOARGS` function takes its
    // module and a null argument, and the GIL is held.
    unsafe {
        let object = f.as_ptr();
        if ffi::PyCFunction_Check(object) != 0
            && ffi::PyCFunction_GetFlags(object) == ffi::METH_NOARGS
            && let Some(function) = ffi::PyCFunction_GetFunction(object)
        {
            let result = function(ffi::PyCFunction_GetSelf(object), std::ptr::null_mut());
            return Bound::from_owned_ptr_or_err(py, result);
        }
    }
    f.call0()
}

/// The interpreter's integer-string limit (0 for none, and for an interpreter that has none),
/// handed to the core before it converts attribute text with `int()`. No Python code of the
/// user's runs.
pub(crate) fn sync_int_digit_limit(py: Python<'_>) -> PyResult<usize> {
    let limit = match LIMIT_GETTER.get(py) {
        Some(Some(f)) => call_without_recursion_charge(f.bind(py))?.extract()?,
        _ => 0,
    };
    rusty_pptx_core::py::set_int_digit_limit(limit);
    Ok(limit)
}

pub(crate) fn type_error(obj: &Bound<'_, PyAny>, what: &str) -> PyErr {
    let py = obj.py();
    let message = upstream_type_str(obj)
        .and_then(|ty| PyString::new(py, "value must be %s, got %s").rem((what, ty)));
    match message {
        Ok(message) => PyTypeError::new_err((message.unbind(),)),
        Err(e) => e,
    }
}

/// Whether `"%.2147483647e" % 1.0` is refused with "precision too big" (newer patch releases of
/// 3.10 to 3.14 and 3.15) or answered (older ones). The answer is five characters, so the probe is
/// cheap on both.
pub(crate) fn float_precision_is_capped(py: Python<'_>) -> bool {
    match percent_format(py, "%.2147483647e", (1.0f64,)) {
        Ok(_) => false,
        Err(e) => e.is_instance_of::<PyValueError>(py),
    }
}

pub(crate) fn percent_format<'py>(
    py: Python<'py>,
    format: &str,
    args: impl IntoPyObject<'py>,
) -> PyResult<Bound<'py, PyAny>> {
    PyString::new(py, format).rem(args)
}

/// `BaseSimpleType.validate_int`.
pub fn validate_int(obj: &Bound<'_, PyAny>) -> PyResult<()> {
    if obj.is_exact_instance_of::<PyInt>() {
        return Ok(());
    }
    let integral = INTEGRAL.import(obj.py(), "numbers", "Integral")?;
    if obj.is_instance(integral)? {
        Ok(())
    } else {
        Err(type_error(obj, "an integral type"))
    }
}

const SLIDE_SIZE: (i64, i64) = (914_400, 51_206_400);

/// `ST_SlideSizeCoordinate.validate` followed by `convert_to_xml`: the text is `str(value)`,
/// and no conversion of the value to an `int` takes place.
pub fn validate_slide_size(obj: &Bound<'_, PyAny>) -> PyResult<String> {
    let (min, max) = SLIDE_SIZE;
    if obj.is_exact_instance_of::<PyInt>()
        && let Ok(value) = obj.extract::<i64>()
        && (min..=max).contains(&value)
    {
        return Ok(value.to_string());
    }
    validate_int(obj)?;
    if obj.lt(min)? || obj.gt(max)? {
        let msg = percent_format(
            obj.py(),
            "value must be in range(914400, 51206400) (1-56 inches), got %d",
            obj,
        )?;
        return Err(PyValueError::new_err((msg.unbind(),)));
    }
    obj.str()?.extract()
}

/// `BaseFloatType.validate` (also `BaseSimpleType.validate_float`), then `float(value)` as
/// `convert_to_xml` takes it; an int too large for a float raises upstream's `OverflowError`.
pub fn validate_float(obj: &Bound<'_, PyAny>) -> PyResult<f64> {
    if obj.is_exact_instance_of::<PyFloat>() {
        return obj.extract();
    }
    let py = obj.py();
    let numbers = PyTuple::new(py, [py.get_type::<PyInt>(), py.get_type::<PyFloat>()])?;
    if !obj.is_instance(&numbers)? {
        return Err(type_error(obj, "a number"));
    }
    as_float(obj)
}

fn as_float(obj: &Bound<'_, PyAny>) -> PyResult<f64> {
    if obj.is_exact_instance_of::<PyFloat>() {
        return obj.extract();
    }
    obj.py().get_type::<PyFloat>().call1((obj,))?.extract()
}

/// `BaseSimpleType.validate_string`; `str` subclasses are accepted with their `str` data.
pub fn validate_string<'py>(obj: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyString>> {
    match obj.cast::<PyString>() {
        Ok(s) => Ok(s.clone()),
        Err(_) => Err(type_error(obj, "a string")),
    }
}

/// A Python file-like object as a Rust reader. `read()` may return `bytes` or `bytearray`, the
/// types python-pptx's `zipfile` reader accepts. Each call attaches to the interpreter; an
/// exception raised by the object's method travels inside the `io::Error` and is restored
/// unchanged by `errors::to_py_err`.
pub struct PyStream {
    obj: Py<PyAny>,
}

impl PyStream {
    pub fn new(obj: Bound<'_, PyAny>) -> Self {
        PyStream { obj: obj.unbind() }
    }
}

impl io::Read for PyStream {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        Python::attach(|py| {
            let chunk = self.obj.bind(py).call_method1("read", (buf.len(),))?;
            let owned;
            let data = if let Ok(b) = chunk.cast::<PyBytes>() {
                b.as_bytes()
            } else if let Ok(b) = chunk.cast::<PyByteArray>() {
                owned = b.to_vec();
                &owned
            } else {
                return Err(PyTypeError::new_err(format!(
                    "a bytes-like object is required, not '{}'",
                    chunk.get_type().name()?
                )));
            };
            if data.len() > buf.len() {
                return Err(PyValueError::new_err(format!(
                    "read() returned {} bytes, more than the {} requested",
                    data.len(),
                    buf.len()
                )));
            }
            buf[..data.len()].copy_from_slice(data);
            Ok(data.len())
        })
        .map_err(io::Error::other)
    }
}

#[cfg(feature = "test-hooks")]
pub(crate) mod hooks {
    use std::borrow::Cow;
    use std::io::Read;

    use pyo3::types::PyBytes;
    use rusty_pptx_core::error::Error;

    use super::*;
    use crate::errors::to_py_err;

    /// `(borrows, borrowed, copied)`: whether `str_text` borrows the interpreter's UTF-8 form, and
    /// what that path and the copying path each answer for `s`, an exception object for an error.
    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _str_text_for_test<'py>(
        py: Python<'py>,
        s: &Bound<'py, PyString>,
    ) -> PyResult<(bool, Bound<'py, PyAny>, Bound<'py, PyAny>)> {
        let show = |answer: PyResult<Cow<'_, str>>| -> Bound<'py, PyAny> {
            match answer {
                Ok(text) => PyString::new(py, &text).into_any(),
                Err(error) => error.into_value(py).into_bound(py).into_any(),
            }
        };
        #[cfg(unix)]
        let borrowed = crate::element::str_text_borrowed(s);
        #[cfg(not(unix))]
        let borrowed = None;
        let copied = s.to_cow();
        let borrowed = borrowed.map_or_else(|| show(s.to_cow()), &show);
        Ok((crate::element::str_text_borrows(py), borrowed, show(copied)))
    }

    /// Read `stream` to the end through `PyStream` with the interpreter detached.
    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _read_for_test<'py>(
        py: Python<'py>,
        stream: Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyBytes>> {
        let mut reader = PyStream::new(stream);
        let data = py
            .detach(|| {
                let mut out = Vec::new();
                reader.read_to_end(&mut out).map(|_| out)
            })
            .map_err(|e| to_py_err(py, Error::Io(e)))?;
        Ok(PyBytes::new(py, &data))
    }
}
