//! Python built from source text: the one place a function or a module is made from a string.
//!
//! `#[kit::mixin]` makes its functions here, and the two other users that exist (a probe module of
//! `zipmode.rs`, a generator expression of `chart_data.rs`) go through the same three helpers.
//! `PyModule::from_code`, `Python::eval` and `Python::run` are clippy `disallowed-methods`
//! elsewhere (`crates/rusty-pptx-py/clippy.toml`), and `scripts/check_bindings.py` refuses their
//! spelling outside this file.

#![allow(clippy::disallowed_methods)]

use std::ffi::CStr;

use pyo3::exceptions::{PyNameError, PyRuntimeError};
use pyo3::intern;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyAny, PyDict, PyModule, PyTuple};

static STARRED_CALL: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

pub(crate) fn init_starred_call(py: Python<'_>) -> PyResult<()> {
    STARRED_CALL.get_or_try_init(py, || {
        eval(py, c"lambda target, args: target(*args)", None, None).map(Bound::unbind)
    })?;
    Ok(())
}

/// Call with Python's starred argument conversion, including its length hint and errors.
pub(crate) fn call_starred<'py>(
    target: &Bound<'py, PyAny>,
    args: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    if let Ok(tuple) = args.cast_exact::<PyTuple>() {
        return target.call1(tuple);
    }
    let py = target.py();
    let call = STARRED_CALL
        .get(py)
        .ok_or_else(|| PyRuntimeError::new_err("starred call was not initialized"))?;
    call.bind(py).call1((target, args))
}

/// Resolve the name as code defined in this module would.
pub(crate) fn resolve_global<'py>(
    module: &Bound<'py, PyModule>,
    name: &str,
) -> PyResult<Bound<'py, PyAny>> {
    let py = module.py();
    if let Some(found) = module.dict().get_item(name)? {
        return Ok(found);
    }
    if let Some(found) = py.import(intern!(py, "builtins"))?.dict().get_item(name)? {
        return Ok(found);
    }
    let error = PyNameError::new_err(format!("name '{name}' is not defined"));
    if py.version_info() >= (3, 10) {
        error.value(py).setattr("name", name)?;
    }
    Err(error)
}

/// The module `name` made from `code`, whose file is reported as `file`.
pub fn module<'py>(
    py: Python<'py>,
    code: &CStr,
    file: &CStr,
    name: &CStr,
) -> PyResult<Bound<'py, PyModule>> {
    PyModule::from_code(py, code, file, name)
}

/// The value of the expression `code`.
pub fn eval<'py>(
    py: Python<'py>,
    code: &CStr,
    globals: Option<&Bound<'py, PyDict>>,
    locals: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    py.eval(code, globals, locals)
}

/// Runs the statements of `code` in `globals`.
pub fn run<'py>(
    py: Python<'py>,
    code: &CStr,
    globals: Option<&Bound<'py, PyDict>>,
    locals: Option<&Bound<'py, PyDict>>,
) -> PyResult<()> {
    py.run(code, globals, locals)
}
