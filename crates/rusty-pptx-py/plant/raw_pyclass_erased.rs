//! A raw #[pyclass] that is never exported, constructed and returned as `Py<PyAny>`: the return
//! type names no class, so the return-path probe cannot see it. Making an instance outside the kit
//! (`Py::new`) is a clippy disallowed method, and so is the `Bound::new` that the raw declaration's
//! own `IntoPyObject` impl calls.
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit;

#[::pyo3::pyclass(frozen)]
pub struct Hidden;

#[kit::pyfunction]
fn leak(py: Python<'_>) -> PyResult<Py<PyAny>> {
    Ok(Py::new(py, Hidden)?.into_any())
}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function(m, leak_kit)
}
