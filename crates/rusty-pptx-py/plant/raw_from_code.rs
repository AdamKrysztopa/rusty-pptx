//! A module built from source with PyModule::from_code outside kit::source: clippy refuses it.
#![allow(dead_code)]
use pyo3::prelude::*;
use pyo3::types::PyModule;

pub fn build(py: Python<'_>) -> PyResult<Bound<'_, PyModule>> {
    PyModule::from_code(py, c"x = 1", c"probe.py", c"probe")
}
