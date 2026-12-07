//! A raw #[pyfunction] handed to kit::register_function: must not compile (it has no kit marker).
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit;

#[::pyo3::pyfunction]
fn raw() {}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function(m, raw_kit)
}
