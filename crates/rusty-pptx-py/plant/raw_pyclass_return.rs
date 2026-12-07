//! A raw #[pyclass] that is never exported, whose instances a function returns: its type object
//! would appear at the first call without ever having gone through kit::register. clippy refuses the
//! raw #[pyclass] itself, and the kit's macros check what a function returns.
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit;

#[::pyo3::pyclass(frozen)]
pub struct Hidden;

#[kit::pyfunction]
fn plant_hidden() -> Hidden {
    Hidden
}

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function(m, plant_hidden_kit)
}
