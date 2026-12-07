//! Sol's alias: a raw class declared through `use pyo3 as toolkit` and handed to kit::register:
//! must not compile.
#![allow(dead_code)]
use pyo3 as toolkit;
use pyo3::prelude::*;

use crate::kit;

#[toolkit::pyclass(frozen)]
pub struct Unguarded {
    held: Py<PyAny>,
}

#[toolkit::pymethods]
impl Unguarded {}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Unguarded>(m)
}
