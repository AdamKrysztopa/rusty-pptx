//! A raw #[pyfunction] put on the module: clippy's disallowed-methods refuses add_function and
//! wrap_pyfunction.
#![allow(dead_code)]
use pyo3::prelude::*;
use pyo3::wrap_pyfunction;

#[::pyo3::pyfunction]
fn raw() {}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(raw, m)?)
}
