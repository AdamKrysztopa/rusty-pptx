//! A raw #[pyclass] handed to kit::register: must not compile (the class is not a KitClass).
#![allow(dead_code)]
use pyo3::prelude::*;

use crate::kit;

#[::pyo3::pyclass(frozen)]
pub struct Raw;

pub fn expose(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register::<Raw>(m)
}
