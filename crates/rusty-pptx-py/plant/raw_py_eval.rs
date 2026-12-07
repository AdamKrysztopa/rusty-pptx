//! An expression evaluated with Python::eval outside kit::source: clippy refuses it.
#![allow(dead_code)]
use pyo3::prelude::*;

pub fn build(py: Python<'_>) -> PyResult<Bound<'_, PyAny>> {
    py.eval(c"(1 for _ in ())", None, None)
}
