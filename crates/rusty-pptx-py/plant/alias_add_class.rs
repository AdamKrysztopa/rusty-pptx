//! Sol's alias, exposed with add_class: clippy's disallowed-methods refuses it.
#![allow(dead_code)]
use pyo3 as toolkit;
use pyo3::prelude::*;

#[toolkit::pyclass(frozen)]
pub struct Unguarded {
    held: Py<PyAny>,
}

#[toolkit::pymethods]
impl Unguarded {}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Unguarded>()
}
