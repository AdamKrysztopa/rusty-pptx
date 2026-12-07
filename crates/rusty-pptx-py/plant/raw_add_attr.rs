//! A class put on the module with add(): clippy's disallowed-methods refuses it.
#![allow(dead_code)]
use pyo3::prelude::*;

#[::pyo3::pyclass(frozen)]
pub struct Raw;

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("Raw", m.py().get_type::<Raw>())
}
