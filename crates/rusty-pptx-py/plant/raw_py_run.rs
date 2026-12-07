//! A function built from source with Python::run outside kit::mixin: clippy's disallowed-methods
//! refuses it.
#![allow(dead_code)]
use pyo3::prelude::*;

pub fn build(py: Python<'_>) -> PyResult<()> {
    py.run(c"def f():\n    return 1\n", None, None)
}
