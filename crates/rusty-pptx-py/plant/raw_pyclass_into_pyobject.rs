//! The same escape through `IntoPyObject`, which names no construction call at all: the raw
//! `#[pyclass]` declaration itself is what clippy refuses (its impl calls `Bound::new`).
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit;

#[::pyo3::pyclass(frozen)]
pub struct Hidden;

#[kit::pyfunction]
fn leak(py: Python<'_>) -> PyResult<Py<PyAny>> {
    Ok(Hidden.into_pyobject(py)?.into_any().unbind())
}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function(m, leak_kit)
}
