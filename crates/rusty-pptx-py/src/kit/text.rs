//! Integers and their decimal text.
//!
//! CPython refuses to turn an `int` of more than `sys.get_int_max_str_digits()` digits into text
//! and to parse so many digits (`ValueError: Exceeds the limit (4300 digits) for integer string
//! conversion`), and python-pptx's messages inherit that refusal wherever they interpolate an int.
//! A binding that formats a big integer itself (`Display` of the core's `PyInt::Big`, `to_string`
//! of a digit string) skips it. Every int-to-text path of the bindings therefore comes through
//! this module, and every conversion between a Python `int` and the core's `PyInt` too:
//! `scripts/check_bindings.py` fails on `PyInt::` anywhere else.

#![allow(clippy::disallowed_types)]

use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::types::PyInt as PyLong;
use rusty_pptx_core::py::PyInt;

crate::answer::no_nodes!(PyInt);

/// `int.__repr__(value)`, the text CPython itself makes of an `int`: no method of a subclass
/// runs, and a value over the interpreter's limit raises CPython's own `ValueError`.
pub fn int_text(value: &Bound<'_, PyAny>) -> PyResult<String> {
    let py = value.py();
    if !value.is_instance_of::<PyLong>() {
        return Err(PyTypeError::new_err(format!(
            "an int is required, not '{}'",
            super::typename::type_name(value)
        )));
    }
    py.get_type::<PyLong>()
        .getattr("__repr__")?
        .call1((value,))?
        .extract()
}

/// The text of a core integer in a message. A machine-sized one is at most 39 digits, below the
/// smallest limit CPython allows (640); a big one is made a Python `int` and read back, so the
/// parse and the print both meet the limit.
pub fn core_int_text(py: Python<'_>, value: &PyInt) -> PyResult<String> {
    match value {
        PyInt::Small(i) => Ok(i.to_string()),
        big => int_text(&int_to_py(py, big.clone())?),
    }
}

/// A Python `int` holding `v`.
pub fn int_to_py<'py>(py: Python<'py>, v: PyInt) -> PyResult<Bound<'py, PyAny>> {
    Ok(match v {
        PyInt::Small(i) => i.into_pyobject(py)?.into_any(),
        PyInt::Big(digits) => py.get_type::<PyLong>().call1((digits,))?,
        PyInt::Huge { neg, hex } => {
            let signed = if neg { format!("-{hex}") } else { hex };
            py.get_type::<PyLong>().call1((signed, 16))?
        }
    })
}

/// The core integer a Python `int` holds.
pub fn core_int(value: &Bound<'_, PyAny>) -> PyResult<PyInt> {
    if let Ok(i) = value.extract::<i128>() {
        return Ok(PyInt::Small(i));
    }
    let text = int_text(&value.call_method0("__index__")?)?;
    let (neg, digits) = match text.strip_prefix('-') {
        Some(d) => (true, d.to_owned()),
        None => (false, text),
    };
    Ok(PyInt::from_decimal(neg, &digits))
}

/// The core integer a Python `int` holds, kept exactly even past the interpreter's digit limit,
/// where it is the sign and the hexadecimal magnitude (no decimal text of it exists).
pub fn core_int_exact(value: &Bound<'_, PyAny>) -> PyResult<PyInt> {
    if let Ok(i) = value.extract::<i128>() {
        return Ok(PyInt::Small(i));
    }
    let py = value.py();
    crate::convert::sync_int_digit_limit(py)?;
    let int = py.get_type::<PyLong>();
    match int_text(value) {
        Ok(text) => Ok(match text.strip_prefix('-') {
            Some(digits) => PyInt::from_decimal(true, digits),
            None => PyInt::from_decimal(false, &text),
        }),
        Err(e) if e.is_instance_of::<pyo3::exceptions::PyValueError>(py) => {
            let neg = int.call_method1("__lt__", (value, 0))?.is_truthy()?;
            let magnitude = int.call_method1("__abs__", (value,))?;
            let hex: String = int
                .call_method1("__format__", (magnitude, "x"))?
                .extract()?;
            Ok(PyInt::Huge { neg, hex })
        }
        Err(e) => Err(e),
    }
}

/// The core integer written as the decimal `digits` (no sign).
#[cfg(feature = "test-hooks")]
pub fn core_int_from_decimal(digits: &str) -> PyInt {
    PyInt::from_decimal(false, digits)
}

/// The value as an `i64` when it fits.
pub fn small_int(value: &PyInt) -> Option<i64> {
    match value {
        PyInt::Small(i) => i64::try_from(*i).ok(),
        PyInt::Big(_) | PyInt::Huge { .. } => None,
    }
}
